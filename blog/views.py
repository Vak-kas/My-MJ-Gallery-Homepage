from functools import wraps
import ipaddress
import logging
import socket
from datetime import timedelta
from html.parser import HTMLParser
from io import BytesIO
from uuid import uuid4

import json as _json
import re as _re

import requests as _requests
from PIL import Image, ImageOps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.paginator import Paginator
from django.db import models
from django.db.models import Count, Max, Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET
from django.utils import timezone
from django.utils.text import slugify
from urllib.parse import urlencode, urljoin, urlparse

from . import categories
from .models import Comment, CommentLike, GuestbookEntry, Post, PostLike, Series, Tag
from security.utils import client_ip, user_agent
from main.seo import post_meta


UNLOCK_MAX_ATTEMPTS = 5
UNLOCK_WINDOW_SECONDS = 10 * 60
UNLOCK_BLOCK_SECONDS = 10 * 60
COVER_IMAGE_MAX_BYTES = 10 * 1024 * 1024
COVER_IMAGE_MAX_SIDE = 2400
MATH_OCR_MAX_BYTES = 8 * 1024 * 1024
GUESTBOOK_DAILY_LIMIT = 10
INLINE_IMAGE_MAX_BYTES = 20 * 1024 * 1024
INLINE_IMAGE_MAX_SIDE = 2000
INLINE_VIDEO_MAX_BYTES = 95 * 1024 * 1024   # nginx client_max_body_size 100M 보다 조금 작게
# ftyp 상자를 쓰지만 동영상이 아닌 것 (HEIC·AVIF 사진)
_NOT_VIDEO_BRANDS = {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"avif", b"avis", b"mif1", b"msf1"}


def _normalize_math_ocr_text_to_latex(text: str) -> str:
	if not text:
		return ""

	t = text.strip()
	t = t.replace("−", "-").replace("—", "-")
	t = t.replace("×", r"\times ").replace("÷", r"\div ")
	t = t.replace("·", r"\cdot ").replace("∙", r"\cdot ")
	t = t.replace("≤", r"\le ").replace("≥", r"\ge ")
	t = t.replace("≠", r"\neq ").replace("≈", r"\approx ")
	t = t.replace("∞", r"\infty ")
	t = t.replace("π", r"\pi ").replace("θ", r"\theta ").replace("λ", r"\lambda ")
	t = t.replace("α", r"\alpha ").replace("β", r"\beta ").replace("γ", r"\gamma ")
	t = t.replace("Σ", r"\sum ").replace("∑", r"\sum ")
	t = t.replace("∫", r"\int ")
	t = t.replace("√", r"\sqrt{}")
	t = t.replace("→", r"\to ")
	t = _re.sub(r"\s+", " ", t)

	# q_u, x^2 형태를 q_{u}, x^{2}로 보정
	t = _re.sub(r"([A-Za-z0-9])_([A-Za-z0-9])", r"\1_{\2}", t)
	t = _re.sub(r"([A-Za-z0-9])\^([A-Za-z0-9])", r"\1^{\2}", t)

	return t.strip()


def _run_math_ocr(uploaded_file):
	try:
		import pytesseract
	except Exception:
		return "", "서버에 OCR 엔진이 준비되지 않았습니다. pytesseract/tesseract 설치가 필요합니다."

	try:
		raw = uploaded_file.read()
		if not raw:
			return "", "빈 파일입니다."

		img = Image.open(BytesIO(raw)).convert("L")
		img = ImageOps.autocontrast(img)
		img = ImageOps.expand(img, border=16, fill=255)

		ocr_text = pytesseract.image_to_string(
			img,
			lang="eng",
			config="--oem 3 --psm 6",
		)
		latex = _normalize_math_ocr_text_to_latex(ocr_text)
		if not latex:
			return "", "수식 텍스트를 인식하지 못했습니다. 더 선명한 이미지를 사용해 주세요."
		return latex, ""
	except Exception:
		return "", "수식 OCR 처리 중 오류가 발생했습니다."


def _unlocked_post_ids(request):
	ids = request.session.get("blog_unlocked_post_ids", [])
	if not isinstance(ids, list):
		return set()
	return {int(v) for v in ids if isinstance(v, int) or (isinstance(v, str) and str(v).isdigit())}


def _is_unlocked_post(request, post: Post) -> bool:
	if request.user.is_superuser:
		return True
	if post.visibility != Post.VISIBILITY_PROTECTED:
		return True
	return post.id in _unlocked_post_ids(request)


def _unlock_post(request, post: Post):
	ids = _unlocked_post_ids(request)
	ids.add(post.id)
	request.session["blog_unlocked_post_ids"] = sorted(ids)


def _unlock_attempt_bucket(request):
	bucket = request.session.get("blog_unlock_attempts", {})
	if not isinstance(bucket, dict):
		return {}
	return bucket


def _unlock_attempt_key(post: Post) -> str:
	return str(post.id)


UNLOCK_POST_HOURLY_MAX = 60   # 글 하나에 모든 IP 합쳐 1시간 시도 상한 (여러 IP 로 나눠 대입하는 것 방지)


def _unlock_cache_keys(request, post: Post):
	return f"blog_unlock:ip:{post.id}:{client_ip(request)}", f"blog_unlock:post:{post.id}"


def _is_unlock_temporarily_blocked(request, post: Post):
	"""세션 + IP·글 단위 캐시 + 글 전체 상한 (세션만 보면 쿠키를 버리고 무한히 시도할 수 있었음)"""
	now_ts = int(timezone.now().timestamp())
	ip_key, post_key = _unlock_cache_keys(request, post)
	ip_entry = cache.get(ip_key) or {}
	ip_blocked = int(ip_entry.get("blocked_until", 0) or 0)
	if ip_blocked > now_ts:
		return True, ip_blocked - now_ts
	if (cache.get(post_key) or 0) >= UNLOCK_POST_HOURLY_MAX:
		return True, UNLOCK_BLOCK_SECONDS
	bucket = _unlock_attempt_bucket(request)
	entry = bucket.get(_unlock_attempt_key(post), {})
	blocked_until = int(entry.get("blocked_until", 0) or 0)
	if blocked_until <= now_ts:
		return False, 0
	return True, blocked_until - now_ts


def _register_unlock_failure(request, post: Post):
	now_ts = int(timezone.now().timestamp())
	bucket = _unlock_attempt_bucket(request)
	key = _unlock_attempt_key(post)
	entry = bucket.get(key, {})

	window_start = int(entry.get("window_start", 0) or 0)
	count = int(entry.get("count", 0) or 0)

	if not window_start or (now_ts - window_start) > UNLOCK_WINDOW_SECONDS:
		window_start = now_ts
		count = 0

	count += 1
	blocked_until = 0
	if count >= UNLOCK_MAX_ATTEMPTS:
		blocked_until = now_ts + UNLOCK_BLOCK_SECONDS

	bucket[key] = {
		"window_start": window_start,
		"count": count,
		"blocked_until": blocked_until,
	}
	request.session["blog_unlock_attempts"] = bucket

	ip_key, post_key = _unlock_cache_keys(request, post)
	ip_entry = cache.get(ip_key) or {}
	ip_count = int(ip_entry.get("count", 0) or 0) + 1
	ip_blocked = now_ts + UNLOCK_BLOCK_SECONDS if ip_count >= UNLOCK_MAX_ATTEMPTS else 0
	cache.set(ip_key, {"count": ip_count, "blocked_until": ip_blocked}, UNLOCK_WINDOW_SECONDS + UNLOCK_BLOCK_SECONDS)
	cache.set(post_key, (cache.get(post_key) or 0) + 1, 3600)
	return max(blocked_until, ip_blocked)


def _clear_unlock_failure(request, post: Post):
	cache.delete(_unlock_cache_keys(request, post)[0])
	bucket = _unlock_attempt_bucket(request)
	key = _unlock_attempt_key(post)
	if key in bucket:
		bucket.pop(key, None)
		request.session["blog_unlock_attempts"] = bucket


def _published_posts_qs():
	return Post.objects.filter(is_published=True).select_related("series").prefetch_related("tags")


def _accessible_posts_qs(request):
	qs = _published_posts_qs()
	if request.user.is_superuser:
		return qs
	return qs.filter(category__in=categories.public_slugs()).exclude(visibility=Post.VISIBILITY_PRIVATE)


def _single_post_qs(request):
	qs = Post.objects.select_related("author").prefetch_related("tags", "comments")
	if request.user.is_superuser:
		return qs
	return qs.filter(is_published=True, category__in=categories.public_slugs()).exclude(visibility=Post.VISIBILITY_PRIVATE)


def admin_only(view):
	"""블로그 글쓰기·수정과 에디터 API 는 관리자만 (회원 글쓰기는 막음). 그 밖의 사람에겐 없는 주소처럼 404"""
	@wraps(view)
	def wrapped(request, *args, **kwargs):
		if not request.user.is_superuser:
			raise Http404("Not found")
		return view(request, *args, **kwargs)
	return wrapped


def _can_manage_post(request, post: Post) -> bool:
	return request.user.is_authenticated and (
		request.user.is_superuser or post.author_id == request.user.id
	)


def _can_manage_comment(request, comment: Comment) -> bool:
	return request.user.is_authenticated and (
		request.user.is_superuser or comment.author_id == request.user.id
	)


def _serialize_post_form_data(post: Post):
	return {
		"draft_id": str(post.id),
		"title": post.title,
		"category": post.category,
		"summary": post.summary,
		"content": post.content,
		"cover_image": post.cover_image.url if post.cover_image else "",
		"tags": ", ".join(tag.name for tag in post.tags.all()),
		"is_published": "1" if post.is_published else "0",
		"series_name": post.series.name if post.series_id else "",
		"series_order": post.series_order or "",
	}


def _apply_post_tags(post: Post, tags_raw: str):
	"""쉼표로 나눈 태그를 붙임. 앞의 # 은 떼고(#3GPP → 3GPP), 같은 태그는 한 번만."""
	post.tags.clear()
	seen = set()
	for raw in (tags_raw or "").split(","):
		tag_name = Tag.clean_name(raw)
		if not tag_name:
			continue
		tag_slug = slugify(tag_name, allow_unicode=True) or tag_name[:60]
		if tag_slug in seen:
			continue
		seen.add(tag_slug)
		tag = Tag.objects.filter(slug=tag_slug).first() or Tag.objects.filter(name=tag_name).first()
		if not tag:
			tag = Tag.objects.create(slug=tag_slug, name=tag_name)
		post.tags.add(tag)


def _apply_series(post: Post, user, name: str, order_raw: str):
	"""글쓰기 화면의 시리즈 이름·순서를 반영. 이름을 비우면 시리즈에서 뺌."""
	name = " ".join((name or "").split())[:80]
	if not name:
		if post.series_id:
			post.series, post.series_order = None, None
			post.save(update_fields=["series", "series_order"])
		return
	series = Series.objects.filter(author=user, name=name).first()
	if not series:
		base = slugify(name, allow_unicode=True)[:90] or "series"
		slug, n = base, 2
		while Series.objects.filter(slug=slug).exists():
			slug, n = f"{base}-{n}", n + 1
		series = Series.objects.create(author=user, name=name, slug=slug)
	order = int(order_raw) if (order_raw or "").strip().isdigit() else None
	if order is None:
		if post.series_id == series.id and post.series_order:
			order = post.series_order
		else:
			last = series.posts.exclude(pk=post.pk).aggregate(m=models.Max("series_order"))["m"] or 0
			order = last + 1
	post.series, post.series_order = series, order
	post.save(update_fields=["series", "series_order"])


def _series_context(request, post: Post):
	"""글 상세의 시리즈 상자: 같은 시리즈 글 목록(보이는 것만)과 이전·다음 편."""
	if not post.series_id:
		return {}
	# 임시글은 작성자가 봐도 목차에 안 넣음 (발행해야 편으로 셈). 지금 보는 글이 임시글이면 자기만 덧붙임
	parts = list(_single_post_qs(request).filter(series_id=post.series_id, is_published=True).order_by("series_order", "published_at", "id"))
	if post not in parts:
		parts.append(post)
	index = parts.index(post)
	return {
		"series": post.series,
		"series_parts": parts,
		"series_index": index + 1,
		"series_prev": parts[index - 1] if index > 0 else None,
		"series_next": parts[index + 1] if index + 1 < len(parts) else None,
	}


def _series_cards(request, hub=False):
	"""시리즈 모음 카드: 이 사람이 볼 수 있는 발행 글이 한 편이라도 있는 시리즈만, Studio › Series 순서대로."""
	qs = Series.objects.filter(is_listed=True)
	if hub:
		qs = qs.filter(show_on_hub=True)
	series = list(qs)
	if not series:
		return []
	parts_qs = Post.objects.filter(series__in=series, is_published=True)
	if not request.user.is_superuser:
		parts_qs = parts_qs.filter(category__in=categories.public_slugs()).exclude(visibility=Post.VISIBILITY_PRIVATE)
	grouped = {}
	for post in parts_qs.order_by("series_order", "published_at", "id"):
		grouped.setdefault(post.series_id, []).append(post)
	cards = []
	for s in series:
		parts = grouped.get(s.id)
		if not parts:
			continue
		# 표지는 공개 글의 커버만 (보호글 커버는 잠금 화면에서도 안 보여줌)
		cover = next((p.cover_image.url for p in parts if p.cover_image and p.visibility == Post.VISIBILITY_PUBLIC), "")
		cards.append({
			"series": s,
			"url": reverse("blog:series", args=[s.slug]),
			"count": len(parts),
			"preview": parts[:3],
			"more": max(0, len(parts) - 3),
			"first": parts[0],
			"updated": max((p.published_at for p in parts if p.published_at), default=None),
			"category": parts[0].category_info,
			"cover": cover,
		})
	return cards


def series_list(request):
	"""/blog/series/ — 시리즈(재생목록) 모음"""
	cards = _series_cards(request)
	context = {"series_cards": cards, "total_parts": sum(c["count"] for c in cards)}
	context.update(_sidebar_context(request))
	return render(request, "blog/series_list.html", context)


def series_detail(request, slug: str):
	series = get_object_or_404(Series, slug=slug)
	parts = list(_single_post_qs(request).filter(series=series, is_published=True).order_by("series_order", "published_at", "id"))
	if not parts:
		raise Http404("Not found")
	from main import og_cards
	from main.seo import build

	context = {"series": series, "series_parts": parts,
			   "meta": build(f"📚 {series.name}", series.description or f"{len(parts)}편으로 이어지는 시리즈", og_cards.image_url("series", series.slug), path=request.path)}
	context.update(_sidebar_context(request))
	return render(request, "blog/series.html", context)


def _write_page_context(request, form_data=None, selected_draft=None, editing_post=None):
	draft_posts_qs = Post.objects.filter(author=request.user, is_published=False)
	if editing_post:
		draft_posts_qs = draft_posts_qs.exclude(id=editing_post.id)

	return {
		"my_series": [
			{
				"name": s["name"],
				"post_count": s["post_count"],
				"published_count": s["published_count"],
				"draft_count": s["post_count"] - s["published_count"],
				"next_order": (s["last_order"] or 0) + 1,
			}
			for s in Series.objects.filter(author=request.user)
			.annotate(
				post_count=Count("posts"),
				published_count=Count("posts", filter=Q(posts__is_published=True)),
				last_order=Max("posts__series_order"),
			)
			.order_by("name")
			.values("name", "post_count", "published_count", "last_order")[:100]
		],
		"categories": [(c.slug, c.name) for c in categories.all_categories() if c.slug in Post.allowed_categories(request.user)],
		"form_data": form_data or {},
		"draft_posts": list(draft_posts_qs.order_by("-updated_at", "-id")[:20]),
		"selected_draft": selected_draft,
		"editor_mode": "edit" if editing_post else "create",
		"form_action_url": reverse("blog:post_edit", args=[editing_post.slug]) if editing_post else reverse("blog:post_create"),
		"editor_heading": "글 수정" if editing_post else "새 글 작성",
		"editor_submit_label": "수정 완료" if editing_post else "완료",
		"editing_post": editing_post,
		# 이미 발행된 글을 고치는 중이면 '임시저장' 은 발행 취소가 되므로 화면에서 따로 안내
		"editing_published": bool(editing_post and editing_post.is_published),
	}


def _sidebar_context(request):
	post_comment_count = Count("comments", filter=Q(comments__is_visible=True), distinct=True)

	popular_posts = list(
		_accessible_posts_qs(request)
		.annotate(
			visible_comment_count=post_comment_count,
			like_count=Count("likes", distinct=True),
		)
		.order_by("-views", "-visible_comment_count", "-published_at", "-id")[:5]
	)

	tag_filter = Q(posts__is_published=True)
	if not request.user.is_superuser:
		tag_filter &= Q(posts__category__in=categories.public_slugs()) & ~Q(posts__visibility=Post.VISIBILITY_PRIVATE)   # 비공개 글 태그도 숨김

	tags = list(
		Tag.objects.annotate(
			published_post_count=Count("posts", filter=tag_filter, distinct=True)
		)
		.filter(published_post_count__gt=0)
		.order_by("-published_post_count", "name")[:24]
	)

	recent_comment_qs = Comment.objects.select_related("post").filter(
		is_visible=True,
		post__is_published=True,
	)
	if not request.user.is_superuser:
		recent_comment_qs = recent_comment_qs.filter(post__category__in=categories.public_slugs()).filter(
			post__visibility=Post.VISIBILITY_PUBLIC
		)

	recent_comments = list(
		recent_comment_qs.annotate(like_count=Count("likes", distinct=True)).order_by("-created_at", "-id")[:5]
	)

	guestbook_entries = list(
		GuestbookEntry.objects.filter(is_visible=True).order_by("-created_at", "-id")[:8]
	)

	return {
		"popular_posts": popular_posts,
		"tag_list": tags,
		"recent_comments": recent_comments,
		"guestbook_entries": guestbook_entries,
	}


CATEGORY_PAGE_SIZE = 30


def _category_page(request, category):
	"""카테고리 카드 목록(전체 = "all"). 30개씩 페이지. 표에 없는 카테고리는 404, 관리자 전용은 관리자에게만."""
	if category == "all":
		page_title, page_desc = "All", "모든 카테고리의 글을 한곳에서 봅니다."
	else:
		info = categories.get(category)
		if not categories.exists(category) or (info.is_private and not request.user.is_superuser):
			raise Http404("Not found")
		page_title, page_desc = info.name, info.description

	qs = _accessible_posts_qs(request)
	if category != "all":
		qs = qs.filter(category=category)
	qs = qs.annotate(visible_comment_count=Count("comments", filter=Q(comments__is_visible=True), distinct=True)).order_by("-published_at", "-id")
	page = Paginator(qs, CATEGORY_PAGE_SIZE).get_page(request.GET.get("page"))

	tabs = [{"key": "all", "url": reverse("blog:all"), "label": "전체", "secret": False}]
	for c in categories.visible_to(request.user):
		tabs.append({"key": c.slug, "url": reverse("blog:category", args=[c.slug]), "label": c.name, "secret": c.is_private, "color": c.color})

	context = {
		"active_tab": category,
		"category": None if category == "all" else categories.get(category),
		"posts": list(page.object_list),
		"page": page,
		"page_title": page_title,
		"page_desc": page_desc,
		"category_tabs": tabs,
		"total_posts": page.paginator.count,
	}
	context.update(_sidebar_context(request))
	return render(request, "blog/category.html", context)


def _guestbook_rate_limited(user):
	"""같은 계정의 연속 작성/도배 방지: 1분에 1개, 하루 10개."""
	now = timezone.now()
	recent = GuestbookEntry.objects.filter(author=user)
	if recent.filter(created_at__gte=now - timedelta(minutes=1)).exists():
		return "방명록은 1분에 한 번만 남길 수 있습니다."
	if recent.filter(created_at__gte=now - timedelta(days=1)).count() >= GUESTBOOK_DAILY_LIMIT:
		return "방명록은 하루에 최대 10개까지 남길 수 있습니다."
	return None


def index(request):
	if request.method == "POST":
		# 방명록은 로그인한 사용자만 작성 (이름은 계정에서 가져옴)
		if not request.user.is_authenticated:
			messages.error(request, "방명록은 로그인 후 남길 수 있습니다.")
			return redirect(f"{reverse('accounts:login')}?{urlencode({'next': reverse('blog:index') + '#guestbook'})}")

		message = (request.POST.get("message") or "").strip()
		if not message:
			messages.error(request, "메시지를 입력해 주세요.")
		else:
			limited = _guestbook_rate_limited(request.user)
			if limited:
				messages.error(request, limited)
			else:
				GuestbookEntry.objects.create(
					author=request.user,
					author_name=request.user.get_username()[:60],
					message=message[:1000],
					author_ip=client_ip(request),
					author_agent=user_agent(request),
				)
				messages.success(request, "방명록이 등록되었습니다.")

		return redirect(f"{reverse('blog:index')}#guestbook")

	search_query = (request.GET.get("q") or "").strip()
	current_sort = (request.GET.get("sort") or "latest").strip()
	limit_raw = (request.GET.get("limit") or "5").strip()
	page_raw = (request.GET.get("page") or "1").strip()
	if current_sort not in {"latest", "oldest", "popular"}:
		current_sort = "latest"

	page_limit = int(limit_raw) if limit_raw.isdigit() else 5
	if page_limit not in {5, 10, 15, 30}:
		page_limit = 5
	current_page = int(page_raw) if page_raw.isdigit() else 1
	if current_page < 1:
		current_page = 1

	mine_only = request.user.is_authenticated and request.GET.get("mine") == "1"

	post_comment_count = Count("comments", filter=Q(comments__is_visible=True), distinct=True)
	feed_qs = _accessible_posts_qs(request).annotate(visible_comment_count=post_comment_count)

	if search_query:
		feed_qs = feed_qs.filter(
			Q(title__icontains=search_query)
			# 보호글은 요약·본문으로 찾지 않음 (검색 결과로 비밀번호 없이 본문을 한 글자씩 알아낼 수 있었음)
			| (Q(summary__icontains=search_query) & ~Q(visibility=Post.VISIBILITY_PROTECTED))
			| (Q(content__icontains=search_query) & ~Q(visibility=Post.VISIBILITY_PROTECTED))
			| Q(tags__name__icontains=search_query)
		).distinct()

	if mine_only:
		feed_qs = feed_qs.filter(author=request.user)

	if current_sort == "oldest":
		order_fields = ("published_at", "id")
	elif current_sort == "popular":
		order_fields = ("-views", "-visible_comment_count", "-published_at", "-id")
	else:
		order_fields = ("-published_at", "-id")

	all_posts = list(feed_qs.order_by(*order_fields))
	recent_badge_cutoff = timezone.now() - timedelta(days=3)

	def _preview_posts(category: str):
		posts = [post for post in all_posts if post.category == category][:3]
		for post in posts:
			published_at = post.published_at or post.created_at
			post.is_new_badge = bool(published_at and published_at >= recent_badge_cutoff)
		return posts

	def _query_link(**updates):
		params = {}
		if search_query:
			params["q"] = search_query
		params["sort"] = current_sort
		params["limit"] = str(page_limit)
		if current_page > 1:
			params["page"] = str(current_page)
		if mine_only:
			params["mine"] = "1"

		for key, value in updates.items():
			if value is None:
				params.pop(key, None)
			else:
				params[key] = value

		if params.get("sort") == "latest":
			params.pop("sort", None)
		if params.get("limit") == "5":
			params.pop("limit", None)
		if params.get("page") in {"1", 1}:
			params.pop("page", None)
		if params.get("mine") != "1":
			params.pop("mine", None)

		query = urlencode(params)
		return f"?{query}" if query else ""
	feed_paginator = Paginator(all_posts, page_limit)
	feed_page = feed_paginator.get_page(current_page)
	feed_posts = list(feed_page.object_list)
	feed_total_pages = feed_paginator.num_pages
	feed_start_page = max(1, feed_page.number - 2)
	feed_end_page = min(feed_total_pages, feed_page.number + 2)
	feed_page_numbers = list(range(feed_start_page, feed_end_page + 1))
	feed_page_links = [(num, _query_link(page=num)) for num in feed_page_numbers]

	from .weekly import weekly_stats
	from .knowledge_map import build_map

	context = {
		"weekly": weekly_stats(include_secret=request.user.is_superuser),
		"active_tab": "hub",
		"show_secret": request.user.is_superuser,
		"current_sort": current_sort,
		"mine_only": mine_only,
		"search_query": search_query,
		"page_limit": page_limit,
		"total_posts": len(all_posts),
		"sort_latest_qs": _query_link(sort="latest", page=None),
		"sort_oldest_qs": _query_link(sort="oldest", page=None),
		"sort_popular_qs": _query_link(sort="popular", page=None),
		"limit_5_qs": _query_link(limit="5", page=None),
		"limit_10_qs": _query_link(limit="10", page=None),
		"limit_15_qs": _query_link(limit="15", page=None),
		"limit_30_qs": _query_link(limit="30", page=None),
		"toggle_mine_qs": _query_link(mine=None if mine_only else "1", page=None),
		"feed_page": feed_page,
		"feed_page_numbers": feed_page_numbers,
		"feed_page_links": feed_page_links,
		"feed_has_left_gap": feed_start_page > 1,
		"feed_has_right_gap": feed_end_page < feed_total_pages,
		"feed_first_qs": _query_link(page=1) if feed_page.number > 1 else "",
		"feed_last_qs": _query_link(page=feed_total_pages) if feed_page.number < feed_total_pages else "",
		"feed_prev_qs": _query_link(page=feed_page.previous_page_number()) if feed_page.has_previous() else "",
		"feed_next_qs": _query_link(page=feed_page.next_page_number()) if feed_page.has_next() else "",
		"feed_posts": feed_posts,
		"all_posts": all_posts,
		# 허브 카테고리 카드: Studio › Categories 에서 "블로그 허브 카드" 를 켠 것만, 관리자 전용은 관리자에게만
		"hub_categories": [
			{"info": c, "posts": _preview_posts(c.slug), "count": sum(1 for post in all_posts if post.category == c.slug),
			 "url": reverse("blog:category", args=[c.slug])}
			for c in categories.visible_to(request.user) if c.show_on_hub
		],
		"knowledge_map": build_map(_accessible_posts_qs(request)),
		# 시리즈 칸: Studio › Series 에서 "블로그 허브에 보이기" 를 켠 것, 최대 6개
		"hub_series": _series_cards(request, hub=True)[:6],
	}
	context.update(_sidebar_context(request))
	return render(request, "blog/index.html", context)


def _url_target_is_public(url):
	"""http(s) 이고 호스트가 공개 IP 로만 풀리면 True. 루프백·사설·링크로컬·예약 대역(IPv4/IPv6) 과 IP 직접 지정, 자격증명 포함 URL 은 거부."""
	p = urlparse(url)
	if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
		return False
	host = p.hostname.lower().rstrip(".")
	if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".arpa")):
		return False
	try:
		ipaddress.ip_address(host)
		return False  # IP 를 직접 적은 주소는 받지 않음
	except ValueError:
		pass
	try:
		infos = socket.getaddrinfo(host, p.port or (443 if p.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
	except (socket.gaierror, UnicodeError, OverflowError):
		return False
	if not infos:
		return False
	for info in infos:
		ip = ipaddress.ip_address(info[4][0])
		if getattr(ip, "ipv4_mapped", None):
			ip = ip.ipv4_mapped
		if not ip.is_global or ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
			return False
	return True


class _MetaParser(HTMLParser):
	"""<title> 과 <meta property|name … content> 만 뽑는 작은 파서 (정규식 대신 — ReDoS 없음)."""

	def __init__(self):
		super().__init__(convert_charrefs=True)
		self.meta, self.title, self._in_title, self.done = {}, "", False, False

	def handle_starttag(self, tag, attrs):
		if self.done:
			return
		if tag == "title":
			self._in_title = True
		elif tag == "meta":
			a = dict(attrs)
			key = (a.get("property") or a.get("name") or "").lower()
			if key and key not in self.meta and a.get("content"):
				self.meta[key] = a["content"].strip()
		elif tag == "body":
			self.done = True  # head 만 보면 충분

	def handle_endtag(self, tag):
		if tag == "title":
			self._in_title = False

	def handle_data(self, data):
		if self._in_title and len(self.title) < 300:
			self.title += data


PREVIEW_MAX_BYTES = 512 * 1024
PREVIEW_MAX_REDIRECTS = 3
PREVIEW_ERROR = {"error": "미리보기를 만들 수 없는 주소예요"}


@require_GET
@login_required
@admin_only
def url_preview(request):
	"""에디터 링크 카드용 OG 메타데이터. 로그인 회원만, 공개 주소만, 리다이렉트는 매 단계 재검사, 512KB 까지만 읽고, 오류 내용은 로그에만."""
	url = (request.GET.get("url") or "").strip()[:2000]
	if not url or not _url_target_is_public(url):
		return JsonResponse(PREVIEW_ERROR, status=400)
	key = f"url_preview:{request.user.id}"
	hits = cache.get(key) or 0
	if hits >= 60:
		return JsonResponse({"error": "잠시 뒤 다시 시도해 주세요"}, status=429)
	cache.set(key, hits + 1, 60)

	headers = {"User-Agent": "Mozilla/5.0 (compatible; MjGalleryBot/1.0)", "Accept": "text/html,application/xhtml+xml"}
	try:
		current = url
		for _ in range(PREVIEW_MAX_REDIRECTS + 1):
			resp = _requests.get(current, headers=headers, timeout=5, allow_redirects=False, stream=True)
			if resp.is_redirect or resp.is_permanent_redirect:
				nxt = urljoin(current, resp.headers.get("Location") or "")
				resp.close()
				if not _url_target_is_public(nxt):
					return JsonResponse(PREVIEW_ERROR, status=400)
				current = nxt
				continue
			break
		else:
			return JsonResponse(PREVIEW_ERROR, status=400)
		if resp.status_code >= 400 or "html" not in (resp.headers.get("Content-Type") or "").lower():
			resp.close()
			return JsonResponse(PREVIEW_ERROR, status=400)
		chunks, total = [], 0
		for chunk in resp.iter_content(16384):
			chunks.append(chunk)
			total += len(chunk)
			if total >= PREVIEW_MAX_BYTES:
				break
		resp.close()
		html = b"".join(chunks).decode(resp.encoding or "utf-8", "replace")
		parser = _MetaParser()
		parser.feed(html)
		m = parser.meta
		parsed = urlparse(current)
		title = m.get("og:title") or m.get("twitter:title") or parser.title.strip()
		image = m.get("og:image") or m.get("twitter:image") or ""
		if image and not image.startswith(("http://", "https://")):
			image = urljoin(current, image)
		return JsonResponse({
			"url": current,
			"title": title[:200],
			"description": (m.get("og:description") or m.get("twitter:description") or m.get("description") or "")[:400],
			"image": image[:1000] if image.startswith(("http://", "https://")) else "",
			"site_name": (m.get("og:site_name") or parsed.netloc)[:100],
			"favicon": f"{parsed.scheme}://{parsed.netloc}/favicon.ico",
		})
	except Exception:  # noqa: BLE001 — 자세한 건 로그에만
		logging.getLogger(__name__).info("url_preview 실패: %s", url, exc_info=True)
		return JsonResponse(PREVIEW_ERROR, status=400)


@login_required
@admin_only
def math_ocr(request):
	if request.method != "POST":
		return JsonResponse({"error": "method not allowed"}, status=405)

	image = request.FILES.get("image")
	if not image:
		return JsonResponse({"error": "image file is required"}, status=400)

	if getattr(image, "size", 0) > MATH_OCR_MAX_BYTES:
		return JsonResponse({"error": "image is too large (max 8MB)"}, status=400)

	content_type = (getattr(image, "content_type", "") or "").lower()
	if content_type and not content_type.startswith("image/"):
		return JsonResponse({"error": "only image files are allowed"}, status=400)

	latex, err = _run_math_ocr(image)
	if err:
		return JsonResponse({"error": err}, status=200)

	return JsonResponse({"latex": latex})


def _reencode_image(upload, max_side):
	"""올린 파일을 Pillow 로 열어 다시 그려 저장할 내용을 만듦 → (ContentFile, 확장자) 또는 None.
	이미지가 아니면(HTML·SVG·스크립트 등) None. 확장자·파일 이름은 사용자 값을 쓰지 않음 (저장형 XSS 방지)"""
	try:
		img = Image.open(upload)
		img.verify()
		upload.seek(0)
		img = Image.open(upload)
		if (img.format or "").upper() not in {"JPEG", "PNG", "GIF", "WEBP", "BMP", "MPO"}:
			return None
		if (img.format or "").upper() == "GIF" and getattr(img, "is_animated", False):
			# 움짤은 재인코딩하면 애니메이션이 깨지므로 원본 그대로 (확장자는 .gif 고정 — 이미지로만 서빙됨)
			upload.seek(0)
			return ContentFile(upload.read()), "gif"
		img = ImageOps.exif_transpose(img)
		img.thumbnail((max_side, max_side))
		has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
		buf = BytesIO()
		if has_alpha:
			img.convert("RGBA").save(buf, format="PNG", optimize=True)
			ext = "png"
		else:
			img.convert("RGB").save(buf, format="JPEG", quality=85, optimize=True)
			ext = "jpg"
		return ContentFile(buf.getvalue()), ext
	except Exception:
		return None


def _cover_file(upload):
	"""커버 이미지 → 다시 그린 파일(이름은 uuid). 이미지가 아니면 None"""
	result = _reencode_image(upload, COVER_IMAGE_MAX_SIDE)
	if not result:
		return None
	content, ext = result
	content.name = f"{uuid4().hex}.{ext}"
	return content


@login_required
@admin_only
def image_upload(request):
	"""본문 이미지를 파일로 저장하고 URL을 반환 (base64로 본문에 박히면 글 용량이 폭증함)"""
	if request.method != "POST":
		return JsonResponse({"error": "method not allowed"}, status=405)

	image = request.FILES.get("image")
	if not image:
		return JsonResponse({"error": "image file is required"}, status=400)

	if getattr(image, "size", 0) > INLINE_IMAGE_MAX_BYTES:
		return JsonResponse({"error": "이미지는 20MB 이하만 업로드할 수 있습니다."}, status=400)

	result = _reencode_image(image, INLINE_IMAGE_MAX_SIDE)
	if not result:
		return JsonResponse({"error": "이미지 파일을 읽을 수 없습니다."}, status=400)
	content, ext = result

	name = default_storage.save(
		f"blog/inline/{timezone.now():%Y/%m}/{uuid4().hex}.{ext}",
		content,
	)
	return JsonResponse({"url": default_storage.url(name)})


def _video_ext(upload):
	"""올린 파일의 앞부분을 보고 동영상 확장자를 정함 (mp4 · mov · webm). 동영상이 아니면 None.
	확장자·파일 이름은 사용자 값을 쓰지 않음 — /media/ 에서 HTML 등으로 서빙되는 일이 없게"""
	try:
		upload.seek(0)
		head = upload.read(12)
		upload.seek(0)
	except Exception:
		return None
	if head[:4] == b"\x1a\x45\xdf\xa3":
		return "webm"
	if len(head) >= 12 and head[4:8] == b"ftyp":
		brand = head[8:12]
		if brand in _NOT_VIDEO_BRANDS:
			return None
		return "mov" if brand == b"qt  " else "mp4"
	return None


@login_required
@admin_only
def video_upload(request):
	"""본문 동영상을 파일로 저장하고 URL 을 반환. 다시 인코딩하지 않고 그대로 저장 (서버에 ffmpeg 없음)"""
	if request.method != "POST":
		return JsonResponse({"error": "method not allowed"}, status=405)

	video = request.FILES.get("video")
	if not video:
		return JsonResponse({"error": "video file is required"}, status=400)

	if getattr(video, "size", 0) > INLINE_VIDEO_MAX_BYTES:
		return JsonResponse({"error": "동영상은 95MB 이하만 올릴 수 있습니다."}, status=400)

	ext = _video_ext(video)
	if not ext:
		return JsonResponse({"error": "MP4 · MOV · WebM 동영상만 올릴 수 있습니다."}, status=400)

	name = default_storage.save(f"blog/video/{timezone.now():%Y/%m}/{uuid4().hex}.{ext}", video)
	return JsonResponse({"url": default_storage.url(name)})


def all_posts(request):
	return _category_page(request, "all")


def category_page(request, slug):
	return _category_page(request, slug)


def board(request):
	"""옛 자유게시판 주소 — Life 로 합쳐져서 영구 이동"""
	return redirect("blog:category", "life", permanent=True)


def post_detail(request, slug: str):
	post = get_object_or_404(_single_post_qs(request), slug=slug)
	if not post.is_published and not request.user.is_superuser:
		raise Http404("Not found")

	is_locked_post = post.visibility == Post.VISIBILITY_PROTECTED and not _is_unlocked_post(request, post)

	if request.method == "POST":
		action = (request.POST.get("action") or "").strip()

		if action == "unlock_post":
			password = (request.POST.get("post_password") or "").strip()
			if post.visibility != Post.VISIBILITY_PROTECTED:
				messages.info(request, "이 글은 비밀번호가 필요하지 않습니다.")
				return redirect("blog:post_detail", slug=post.slug)

			is_blocked, remain_seconds = _is_unlock_temporarily_blocked(request, post)
			if is_blocked:
				remain_minutes = max(1, (remain_seconds + 59) // 60)
				messages.error(request, f"비밀번호 시도 횟수를 초과했습니다. {remain_minutes}분 후 다시 시도해 주세요.")
				return redirect("blog:post_detail", slug=post.slug)

			if post.check_access_password(password):
				_unlock_post(request, post)
				_clear_unlock_failure(request, post)
				messages.success(request, "보호글 비밀번호가 확인되었습니다.")
			else:
				blocked_until = _register_unlock_failure(request, post)
				if blocked_until:
					messages.error(request, "비밀번호 시도 횟수를 초과했습니다. 10분 후 다시 시도해 주세요.")
				else:
					messages.error(request, "비밀번호가 올바르지 않습니다.")
			return redirect("blog:post_detail", slug=post.slug)

		if is_locked_post:
			messages.error(request, "이 글은 비밀번호 확인 후 이용할 수 있습니다.")
			return redirect("blog:post_detail", slug=post.slug)

		if action == "comment":
			if not request.user.is_authenticated:
				messages.error(request, "댓글은 로그인 후 작성할 수 있습니다.")
				return redirect("accounts:login")

			author_name = request.user.get_username().strip()
			content = (request.POST.get("content") or "").strip()
			if author_name and content:
				Comment.objects.create(
					post=post,
					author=request.user,
					author_name=author_name[:60],
					content=content[:1200],
					author_ip=client_ip(request),
					author_agent=user_agent(request),
				)
				messages.success(request, "댓글이 등록되었습니다.")
			else:
				messages.error(request, "댓글 내용을 입력해 주세요.")
			return redirect(f"{reverse('blog:post_detail', args=[post.slug])}#comments")

		if action == "comment_edit":
			if not request.user.is_authenticated:
				messages.error(request, "댓글 수정은 로그인 후 사용할 수 있습니다.")
				return redirect("accounts:login")

			comment_id = (request.POST.get("comment_id") or "").strip()
			content = (request.POST.get("content") or "").strip()

			if not comment_id.isdigit():
				messages.error(request, "잘못된 댓글 요청입니다.")
				return redirect(f"{reverse('blog:post_detail', args=[post.slug])}#comments")

			comment = post.comments.filter(id=int(comment_id), is_visible=True).first()
			if not comment:
				messages.error(request, "댓글을 찾을 수 없습니다.")
				return redirect(f"{reverse('blog:post_detail', args=[post.slug])}#comments")

			if not _can_manage_comment(request, comment):
				messages.error(request, "본인 댓글만 수정할 수 있습니다.")
				return redirect(f"{reverse('blog:post_detail', args=[post.slug])}#comments")

			if not content:
				messages.error(request, "수정할 댓글 내용을 입력해 주세요.")
				return redirect(f"{reverse('blog:post_detail', args=[post.slug])}#comments")

			comment.content = content[:1200]
			comment.save(update_fields=["content", "updated_at"])
			messages.success(request, "댓글이 수정되었습니다.")
			return redirect(f"{reverse('blog:post_detail', args=[post.slug])}#comments")

		if action == "comment_delete":
			if not request.user.is_authenticated:
				messages.error(request, "댓글 삭제는 로그인 후 사용할 수 있습니다.")
				return redirect("accounts:login")

			comment_id = (request.POST.get("comment_id") or "").strip()
			if not comment_id.isdigit():
				messages.error(request, "잘못된 댓글 요청입니다.")
				return redirect(f"{reverse('blog:post_detail', args=[post.slug])}#comments")

			comment = post.comments.filter(id=int(comment_id), is_visible=True).first()
			if not comment:
				messages.error(request, "댓글을 찾을 수 없습니다.")
				return redirect(f"{reverse('blog:post_detail', args=[post.slug])}#comments")

			if not _can_manage_comment(request, comment):
				messages.error(request, "본인 댓글만 삭제할 수 있습니다.")
				return redirect(f"{reverse('blog:post_detail', args=[post.slug])}#comments")

			comment.is_visible = False
			comment.save(update_fields=["is_visible"])
			messages.success(request, "댓글이 삭제되었습니다.")
			return redirect(f"{reverse('blog:post_detail', args=[post.slug])}#comments")

		if action == "comment_like":
			if not request.user.is_authenticated:
				messages.error(request, "댓글 좋아요는 로그인 후 사용할 수 있습니다.")
				return redirect("accounts:login")

			comment_id = (request.POST.get("comment_id") or "").strip()
			if not comment_id.isdigit():
				messages.error(request, "잘못된 댓글 요청입니다.")
				return redirect(f"{reverse('blog:post_detail', args=[post.slug])}#comments")

			comment = post.comments.filter(id=int(comment_id), is_visible=True).first()
			if not comment:
				messages.error(request, "댓글을 찾을 수 없습니다.")
				return redirect(f"{reverse('blog:post_detail', args=[post.slug])}#comments")

			like, created = CommentLike.objects.get_or_create(comment=comment, user=request.user)
			if not created:
				like.delete()
				messages.success(request, "댓글 좋아요를 취소했습니다.")
			else:
				messages.success(request, "댓글 좋아요를 눌렀습니다.")
			return redirect(f"{reverse('blog:post_detail', args=[post.slug])}#comments")

		if action == "like":
			if not request.user.is_authenticated:
				messages.error(request, "좋아요는 로그인 후 사용할 수 있습니다.")
				return redirect("accounts:login")

			like, created = PostLike.objects.get_or_create(post=post, user=request.user)
			if not created:
				like.delete()
				messages.success(request, "좋아요를 취소했습니다.")
			else:
				messages.success(request, "좋아요를 눌렀습니다.")
			return redirect("blog:post_detail", slug=post.slug)

	if not is_locked_post:
		Post.objects.filter(id=post.id).update(views=post.views + 1)
		post.views += 1

	visible_comments = post.comments.filter(is_visible=True).annotate(like_count=Count("likes", distinct=True))
	likes_count = post.likes.count()
	user_liked = request.user.is_authenticated and post.likes.filter(user=request.user).exists()
	liked_comment_ids = set()
	if request.user.is_authenticated:
		liked_comment_ids = set(
			CommentLike.objects.filter(comment__post=post, comment__is_visible=True, user=request.user)
			.values_list("comment_id", flat=True)
		)

	for c in visible_comments:
		c.user_liked = c.id in liked_comment_ids
		c.can_manage = _can_manage_comment(request, c)

	context = {
		"meta": post_meta(post, locked=is_locked_post),
		**_series_context(request, post),
		"post": post,
		"is_locked_post": is_locked_post,
		"visible_comments": visible_comments,
		"comment_count": visible_comments.count(),
		"likes_count": likes_count,
		"user_liked": user_liked,
		"can_manage_post": _can_manage_post(request, post),
		"comment_form_author": request.user.get_username() if request.user.is_authenticated else "",
	}
	context.update(_sidebar_context(request))
	return render(request, "blog/post_detail.html", context)


def _build_unique_slug(title: str, exclude_post_id=None):
	base_slug = slugify(title, allow_unicode=True) or "post"
	slug = base_slug
	counter = 1
	qs = Post.objects.all()
	if exclude_post_id:
		qs = qs.exclude(id=exclude_post_id)
	while qs.filter(slug=slug).exists():
		slug = f"{base_slug}-{counter}"
		counter += 1
	return slug


@login_required
@admin_only
def post_create(request):
	draft_id_param = (request.GET.get("draft") or "").strip()
	selected_draft = None
	if draft_id_param.isdigit():
		selected_draft = Post.objects.filter(
			id=int(draft_id_param),
			author=request.user,
			is_published=False,
		).prefetch_related("tags").first()

	draft_posts = list(
		Post.objects.filter(author=request.user, is_published=False)
		.order_by("-updated_at", "-id")[:20]
	)

	if request.method == "POST":
		draft_id = (request.POST.get("draft_id") or "").strip()
		existing_draft = None
		if draft_id.isdigit():
			existing_draft = Post.objects.filter(
				id=int(draft_id),
				author=request.user,
				is_published=False,
			).first()

		title = (request.POST.get("title") or "").strip()
		category = (request.POST.get("category") or "").strip()
		summary = (request.POST.get("summary") or "").strip()
		content = (request.POST.get("content") or "").strip()
		cover_image = request.FILES.get("cover_image")
		tags_raw = (request.POST.get("tags") or "").strip()
		submit_action = (request.POST.get("submit_action") or "publish").strip()
		is_published = submit_action != "draft"

		if not title or not categories.exists(category):
			messages.error(request, "제목과 카테고리는 필수입니다.")
			form_data = dict(request.POST)
			form_data = {key: value[-1] if isinstance(value, list) else value for key, value in form_data.items()}
			return render(request, "blog/write.html", _write_page_context(request, form_data, selected_draft=selected_draft))

		if category not in Post.allowed_categories(request.user):
			messages.error(request, "이 카테고리에는 글을 쓸 수 없습니다.")
			form_data = dict(request.POST)
			form_data = {key: value[-1] if isinstance(value, list) else value for key, value in form_data.items()}
			return render(request, "blog/write.html", _write_page_context(request, form_data, selected_draft=selected_draft))

		if cover_image and getattr(cover_image, "size", 0) > COVER_IMAGE_MAX_BYTES:
			messages.error(request, "커버 이미지는 10MB 이하만 업로드할 수 있습니다.")
			form_data = dict(request.POST)
			form_data = {key: value[-1] if isinstance(value, list) else value for key, value in form_data.items()}
			return render(request, "blog/write.html", _write_page_context(request, form_data, selected_draft=selected_draft))
		if cover_image:
			cover_image = _cover_file(cover_image)
			if cover_image is None:
				messages.error(request, "커버 이미지는 JPG·PNG·GIF·WEBP 이미지만 올릴 수 있습니다.")
				form_data = dict(request.POST)
				form_data = {key: value[-1] if isinstance(value, list) else value for key, value in form_data.items()}
				return render(request, "blog/write.html", _write_page_context(request, form_data, selected_draft=selected_draft))

		if existing_draft:
			post = existing_draft
			post.title = title
			post.category = category
			if cover_image:
				post.cover_image = cover_image
			if post.slug:
				post.slug = _build_unique_slug(title, exclude_post_id=post.id)
			else:
				post.slug = _build_unique_slug(title, exclude_post_id=post.id)
			post.summary = summary[:240] if summary else ""
			post.content = content
			post.is_published = is_published
			if is_published and not post.published_at:
				post.published_at = timezone.now()
			if not is_published:
				post.published_at = None
			post.save()
		else:
			post = Post.objects.create(
				title=title,
				category=category,
				cover_image=cover_image,
				slug=_build_unique_slug(title),
				summary=summary[:240] if summary else "",
				content=content,
				author=request.user,
				is_published=is_published,
				published_at=timezone.now() if is_published else None,
				author_ip=client_ip(request),
				author_agent=user_agent(request),
			)

		_apply_post_tags(post, tags_raw)
		_apply_series(post, request.user, request.POST.get("series_name", ""), request.POST.get("series_order", ""))

		if submit_action == "draft" or not is_published:
			messages.success(request, f'"{post.title}" 글이 임시저장되었습니다.')
			return redirect(f"{reverse('blog:post_create')}?draft={post.id}")
		else:
			messages.success(request, f'"{post.title}" 글이 등록되었습니다.')
		return redirect("blog:index")

	# 초안을 다시 열 때 시리즈·순서까지 채움 (비우면 다음 저장에서 시리즈가 풀림)
	form_data = _serialize_post_form_data(selected_draft) if selected_draft else {}

	return render(request, "blog/write.html", _write_page_context(request, form_data, selected_draft=selected_draft))


@login_required
@admin_only
def post_edit(request, slug: str):
	post = get_object_or_404(Post.objects.prefetch_related("tags"), slug=slug)
	if not _can_manage_post(request, post):
		raise Http404("Not found")

	if request.method == "POST":
		title = (request.POST.get("title") or "").strip()
		category = (request.POST.get("category") or "").strip()
		summary = (request.POST.get("summary") or "").strip()
		content = (request.POST.get("content") or "").strip()
		cover_image = request.FILES.get("cover_image")
		tags_raw = (request.POST.get("tags") or "").strip()
		submit_action = (request.POST.get("submit_action") or "publish").strip()
		is_published = submit_action != "draft"

		form_data = dict(request.POST)
		form_data = {key: value[-1] if isinstance(value, list) else value for key, value in form_data.items()}
		form_data["cover_image"] = post.cover_image.url if post.cover_image else ""

		if not title or not categories.exists(category):
			messages.error(request, "제목과 카테고리는 필수입니다.")
			return render(request, "blog/write.html", _write_page_context(request, form_data, editing_post=post))

		if category not in Post.allowed_categories(request.user):
			messages.error(request, "이 카테고리에는 글을 쓸 수 없습니다.")
			return render(request, "blog/write.html", _write_page_context(request, form_data, editing_post=post))

		if cover_image and getattr(cover_image, "size", 0) > COVER_IMAGE_MAX_BYTES:
			messages.error(request, "커버 이미지는 10MB 이하만 업로드할 수 있습니다.")
			return render(request, "blog/write.html", _write_page_context(request, form_data, editing_post=post))
		if cover_image:
			cover_image = _cover_file(cover_image)
			if cover_image is None:
				messages.error(request, "커버 이미지는 JPG·PNG·GIF·WEBP 이미지만 올릴 수 있습니다.")
				return render(request, "blog/write.html", _write_page_context(request, form_data, editing_post=post))

		post.title = title
		post.category = category
		post.summary = summary[:240] if summary else ""
		post.content = content
		post.slug = _build_unique_slug(title, exclude_post_id=post.id)
		post.is_published = is_published
		if cover_image:
			post.cover_image = cover_image
		if is_published and not post.published_at:
			post.published_at = timezone.now()
		# 발행 취소해도 처음 발행일은 유지 (다시 발행하면 원래 날짜로 돌아옴)
		post.save()
		_apply_post_tags(post, tags_raw)
		_apply_series(post, request.user, request.POST.get("series_name", ""), request.POST.get("series_order", ""))

		if submit_action == "draft" or not is_published:
			messages.success(request, f'"{post.title}" 글이 임시저장되었습니다.')
			return redirect("blog:post_edit", slug=post.slug)

		messages.success(request, f'"{post.title}" 글이 수정되었습니다.')
		return redirect("blog:post_detail", slug=post.slug)

	return render(request, "blog/write.html", _write_page_context(request, _serialize_post_form_data(post), editing_post=post))


@login_required
def post_delete(request, slug: str):
	post = get_object_or_404(Post.objects.all(), slug=slug)
	if not _can_manage_post(request, post):
		raise Http404("Not found")
	if request.method != "POST":
		return redirect("blog:post_detail", slug=post.slug)

	title = post.title
	post.delete()
	messages.success(request, f'"{title}" 글이 삭제되었습니다.')
	return redirect("blog:index")


def post_og_image(request, slug: str):
	"""글 링크 미리보기 카드 이미지. 공개·발행된 글만 그리고, 나머지는 기본 이미지로."""
	from django.http import FileResponse
	from django.shortcuts import redirect
	from django.templatetags.static import static

	from .og_image import get_or_create

	post = Post.objects.select_related("author").filter(slug=slug).first()
	if (not post or not post.is_published or post.visibility != Post.VISIBILITY_PUBLIC
			or categories.is_private(post.category)):
		return redirect(static("images/og-default.png"))
	from django.core.files.storage import default_storage
	response = FileResponse(default_storage.open(get_or_create(post), "rb"), content_type="image/png")
	response["Cache-Control"] = "public, max-age=86400"
	return response

