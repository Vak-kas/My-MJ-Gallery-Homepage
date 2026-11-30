"""지원처·채용 공고 알림 (Profile › Resume › 지원처). 관리자만, 응답은 no-store · noindex."""

import os
import zipfile

from django.contrib import messages
from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from studio import jobwatch
from studio.models import JobPosting, JobTarget, JobWatchRun

from .common import get_next_order
from .resume import private_view

MAX_TARGETS = 120
MAX_XLSX_BYTES = 5 * 1024 * 1024
GRADES = ("S", "A", "B", "C", "")
STATUSES = {key for key, _ in JobTarget.STATUS_CHOICES}
SOURCES = {key for key, _ in JobTarget.SOURCE_CHOICES}


def _back(anchor=""):
    return redirect(f"/studio/profile/resume/jobs/{anchor}")


def _fields(post):
    url = (post.get("careers_url") or "").strip()[:500]
    grade = (post.get("grade") or "").strip().upper()[:1]
    return {
        "name": (post.get("name") or "").strip()[:120],
        "grade": grade if grade in GRADES else "",
        "role": (post.get("role") or "").strip()[:200],
        "keywords": (post.get("keywords") or "").strip()[:300],
        "hire_type": (post.get("hire_type") or "").strip()[:80],
        "careers_url": url if url.startswith(("http://", "https://")) else "",
        "check_note": (post.get("check_note") or "").strip()[:300],
        "memo": (post.get("memo") or "").strip()[:6000],
        "season_text": (post.get("season_text") or "").strip()[:300],
        "aliases": (post.get("aliases") or "").strip()[:300],
        "source": post.get("source") if post.get("source") in SOURCES else "manual",
        "status": post.get("status") if post.get("status") in STATUSES else "none",
        "watch": post.get("watch") == "on",
    }


@private_view
def job_board(request):
    today = timezone.localdate()
    targets = list(JobTarget.objects.prefetch_related("windows", "postings"))
    saramin = bool(settings.SARAMIN_API_KEY)
    counts = {key: 0 for key, _ in JobTarget.STATUS_CHOICES}
    for target in targets:
        counts[target.status] += 1
        target.history = sorted(target.postings.all(), key=lambda p: (p.posted or p.first_seen.date(), p.id), reverse=True)
        target.auto = target.watch and (target.source == "alio" or (target.source == "saramin" and saramin) or any(p.source == "etri" for p in target.history))
        target.window_list = list(target.windows.all())
        target.history_more = max(0, len(target.history) - 12)
        target.history = target.history[:12]
    postings = [p for p in JobPosting.objects.select_related("target").filter(hidden=False)[:600] if jobwatch.is_open(p, today)]
    for posting in postings:
        posting.days_left = (posting.deadline - today).days if posting.deadline else None
    upcoming = jobwatch.upcoming(today, days=370)
    groups = [(grade or "-", [t for t in targets if t.grade == grade]) for grade in GRADES]
    last = {}
    for row in JobWatchRun.objects.exclude(source="start")[:20]:
        last.setdefault(row.source, row)
    return render(request, "studio/profile_jobs.html", {
        "targets": targets, "groups": [(g, rows) for g, rows in groups if rows], "counts": counts,
        "postings": postings[:60], "new_count": sum(1 for p in postings if p.is_new),
        "upcoming": upcoming[:12], "upcoming_more": upcoming[12:40],
        "runs": last, "saramin": saramin, "today": today,
        "auto_count": sum(1 for t in targets if t.auto), "manual_count": sum(1 for t in targets if t.watch and not t.auto),
        "status_choices": JobTarget.STATUS_CHOICES, "source_choices": JobTarget.SOURCE_CHOICES, "grade_choices": [g for g in GRADES if g],
    })


@require_POST
@private_view
def job_import(request):
    upload = request.FILES.get("file")
    if upload is None or os.path.splitext(upload.name)[1].lower() != ".xlsx":
        messages.error(request, "엑셀(.xlsx) 파일을 골라 주세요.")
        return _back()
    if upload.size > MAX_XLSX_BYTES:
        messages.error(request, "엑셀 파일은 5MB 까지예요.")
        return _back()
    try:
        stats = jobwatch.import_strategy(jobwatch.read_xlsx(upload))
    except (zipfile.BadZipFile, KeyError, ValueError, IndexError):
        messages.error(request, "엑셀 파일을 읽지 못했어요. .xlsx 로 저장한 파일인지 확인해 주세요.")
        return _back()
    if not stats["targets"] and not stats["updated"]:
        messages.error(request, "지원처 표를 찾지 못했어요. '기관·기업'과 '목표 직무' 칸이 있는 시트가 필요해요.")
        return _back()
    messages.success(request, f"지원처 {stats['targets']}곳을 새로 넣고 {stats['updated']}곳을 고쳤어요. 예상 일정 {stats['windows']}개, 할 일 {stats['todos']}개를 더했어요. (엑셀 파일은 저장하지 않아요)")
    return _back()


@require_POST
@private_view
def job_target_create(request):
    fields = _fields(request.POST)
    if not fields["name"]:
        messages.error(request, "기관·기업 이름을 적어 주세요.")
        return _back()
    if JobTarget.objects.count() >= MAX_TARGETS:
        messages.error(request, f"지원처는 {MAX_TARGETS}곳까지 둘 수 있어요.")
        return _back()
    target = JobTarget.objects.create(order=get_next_order(JobTarget), **fields)
    jobwatch.sync_windows(target)
    messages.success(request, f"'{target.name}' 을(를) 추가했어요.")
    return _back(f"#target-{target.id}")


@require_POST
@private_view
def job_target_update(request, target_id):
    target = get_object_or_404(JobTarget, id=target_id)
    fields = _fields(request.POST)
    if not fields["name"]:
        messages.error(request, "기관·기업 이름을 적어 주세요.")
        return _back()
    for key, value in fields.items():
        setattr(target, key, value)
    target.save()
    jobwatch.sync_windows(target)
    messages.success(request, "저장했어요.")
    return _back(f"#target-{target.id}")


@require_POST
@private_view
def job_target_status(request, target_id):
    target = get_object_or_404(JobTarget, id=target_id)
    status = request.POST.get("status")
    if status not in STATUSES:
        return JsonResponse({"error": "상태가 올바르지 않아요."}, status=400)
    target.status = status
    target.save(update_fields=["status", "updated_at"])
    return JsonResponse({"ok": True, "status": status, "label": target.get_status_display()})


@require_POST
@private_view
def job_target_delete(request, target_id):
    target = get_object_or_404(JobTarget, id=target_id)
    target.delete()
    messages.success(request, "지원처와 그 공고 기록을 지웠어요.")
    return _back()


@require_POST
@private_view
def job_check_now(request):
    if not JobTarget.objects.filter(watch=True).exists():
        messages.error(request, "먼저 지원처를 넣어 주세요.")
        return _back()
    recent = JobWatchRun.objects.first()
    if recent and (timezone.now() - recent.ran_at).total_seconds() < 120:
        messages.error(request, "방금 확인했어요. 2분 뒤에 다시 눌러 주세요.")
        return _back()
    jobwatch.start_in_background()
    messages.success(request, "공고 확인을 시작했어요. 1분쯤 뒤 새로 고침하면 결과가 보여요.")
    return _back()


@require_POST
@private_view
def job_posting_hide(request, posting_id):
    posting = get_object_or_404(JobPosting, id=posting_id)
    posting.hidden = True
    posting.is_new = False
    posting.save(update_fields=["hidden", "is_new"])
    return _back("#postings")


@require_POST
@private_view
def job_postings_seen(request):
    JobPosting.objects.filter(is_new=True).update(is_new=False)
    return _back("#postings")
