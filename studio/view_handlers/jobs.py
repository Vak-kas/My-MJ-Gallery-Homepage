"""지원처 · 필요한 것 · 공고 알림 (Profile › Resume › 지원처).

추천 목록(studio/job_catalog.py)에서 골라 담으면 지원처가 생기고, 그 곳에 지원하려면 갖춰야 할 것이 할 일로 들어간다.
학점·어학·학위처럼 Studio 에 이미 넣어 둔 내 정보로 알 수 있는 것은 저절로 체크된다.
담아 둔 곳은 새 공고와 다가오는 공채 시기(지난 공고 기준)를 알림으로 받는다.
"""

from django.contrib import messages
from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from studio import job_catalog, jobwatch
from studio.models import JobPosting, JobTarget, JobWatchRun, TargetTodo

from .common import get_next_order
from .resume import private_view

MAX_TARGETS = 120
MAX_TODOS = 60
GRADES = ("S", "A", "B", "C", "")
STATUSES = {key for key, _ in JobTarget.STATUS_CHOICES}
SOURCES = {key for key, _ in JobTarget.SOURCE_CHOICES}
CATEGORIES = {key for key, _ in TargetTodo.CATEGORY_CHOICES}


def _back(anchor=""):
    return redirect(f"/studio/profile/resume/jobs/{anchor}")


def _fields(post):
    url = (post.get("careers_url") or "").strip()[:500]
    grade = (post.get("grade") or "").strip().upper()[:1]
    return {
        "name": (post.get("name") or "").strip()[:120],
        "grade": grade if grade in GRADES else "",
        "role": (post.get("role") or "").strip()[:200],
        "hire_type": (post.get("hire_type") or "").strip()[:80],
        "careers_url": url if url.startswith(("http://", "https://")) else "",
        "memo": (post.get("memo") or "").strip()[:6000],
        "season_text": (post.get("season_text") or "").strip()[:300],
        "aliases": (post.get("aliases") or "").strip()[:300],
        "source": post.get("source") if post.get("source") in SOURCES else "saramin",
        "status": post.get("status") if post.get("status") in STATUSES else "none",
        "watch": post.get("watch") == "on",
    }


def _progress(todos, spec):
    """할 일마다 저절로 확인된 결과를 붙이고 (끝난 수, 전체) 를 돌려줌."""
    done = 0
    for todo in todos:
        todo.auto_ok, todo.hint = job_catalog.check(todo.rule, spec)
        todo.is_done = todo.done or todo.auto_ok is True
        done += todo.is_done
    return done, len(todos)


@private_view
def job_board(request):
    today = timezone.localdate()
    spec = job_catalog.my_spec()
    targets = list(JobTarget.objects.prefetch_related("windows", "postings", "todos"))
    upcoming = jobwatch.upcoming(today, days=370)
    next_window = {}
    for item in upcoming:
        next_window.setdefault(item["target"].id, item)
    for target in targets:
        target.todo_list = list(target.todos.all())
        target.todo_done, target.todo_total = _progress(target.todo_list, spec)
        target.percent = round(target.todo_done * 100 / target.todo_total) if target.todo_total else 0
        history = sorted(target.postings.all(), key=lambda p: (p.posted or p.deadline or p.first_seen.date(), p.id), reverse=True)
        target.open_postings = [p for p in history if not p.hidden and jobwatch.is_open(p, today)]
        target.history_more = max(0, len(history) - 8)
        target.history = history[:8]
        target.next = next_window.get(target.id)
        target.window_list = list(target.windows.all())
        target.catalog = job_catalog.BY_KEY.get(target.catalog_key)
    have = {t.catalog_key for t in targets if t.catalog_key}
    catalog = {}
    for item in job_catalog.CATALOG:
        catalog.setdefault(item["category"], []).append({**item, "added": item["key"] in have, "todo_count": len(item.get("todos") or [])})
    postings = [p for t in targets for p in t.open_postings]
    last = JobWatchRun.objects.exclude(source="start").first()
    return render(request, "studio/profile_jobs.html", {
        "targets": targets, "catalog": list(catalog.items()), "catalog_total": len(job_catalog.CATALOG), "catalog_left": len(job_catalog.CATALOG) - len(have),
        "postings": sorted(postings, key=lambda p: (p.deadline or today, -p.id))[:40], "new_count": sum(1 for p in postings if p.is_new),
        "upcoming": upcoming[:8], "spec": spec, "basis": job_catalog.BASIS, "last_run": last, "saramin": bool(settings.SARAMIN_API_KEY),
        "status_choices": JobTarget.STATUS_CHOICES, "source_choices": JobTarget.SOURCE_CHOICES, "grade_choices": [g for g in GRADES if g],
        "category_choices": TargetTodo.CATEGORY_CHOICES, "today": today,
    })


@require_POST
@private_view
def job_catalog_add(request, key):
    """추천 목록에서 담기: 지원처를 만들고 그 곳의 요건을 할 일로 넣음."""
    item = job_catalog.BY_KEY.get(key)
    if item is None:
        messages.error(request, "목록에 없는 곳이에요.")
        return _back()
    target = JobTarget.objects.filter(catalog_key=key).first()
    if target is None:
        if JobTarget.objects.count() >= MAX_TARGETS:
            messages.error(request, f"지원처는 {MAX_TARGETS}곳까지 담을 수 있어요.")
            return _back()
        target = JobTarget.objects.create(
            name=item["name"], role=item["role"], hire_type=item["hire_type"], careers_url=item["url"], aliases=item.get("aliases", ""),
            source=item.get("source", "saramin"), catalog_key=key, category=item["category"], memo=f"전형: {item['process']}", order=get_next_order(JobTarget))
        TargetTodo.objects.bulk_create([TargetTodo(target=target, category=c, text=t, rule=r, order=i) for i, (c, t, r) in enumerate(job_catalog.todos_for(item))])
        jobwatch.sync_windows(target)
        messages.success(request, f"'{target.name}' 을(를) 담았어요. 필요한 것 {target.todos.count()}개를 넣었어요.")
    return _back(f"#target-{target.id}")


@require_POST
@private_view
def job_target_create(request):
    fields = _fields(request.POST)
    if not fields["name"]:
        messages.error(request, "기관·기업 이름을 적어 주세요.")
        return _back()
    if JobTarget.objects.count() >= MAX_TARGETS:
        messages.error(request, f"지원처는 {MAX_TARGETS}곳까지 담을 수 있어요.")
        return _back()
    target = JobTarget.objects.create(order=get_next_order(JobTarget), **fields)
    TargetTodo.objects.bulk_create([TargetTodo(target=target, category=c, text=t, rule=r, order=i) for i, (c, t, r) in enumerate(job_catalog.todos_for({}))])
    jobwatch.sync_windows(target)
    messages.success(request, f"'{target.name}' 을(를) 담았어요.")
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
    messages.success(request, "지원처에서 뺐어요.")
    return _back()


@require_POST
@private_view
def job_todo_create(request, target_id):
    target = get_object_or_404(JobTarget, id=target_id)
    text = (request.POST.get("text") or "").strip()[:300]
    if not text:
        messages.error(request, "할 일을 적어 주세요.")
    elif target.todos.count() >= MAX_TODOS:
        messages.error(request, f"한 곳에 할 일은 {MAX_TODOS}개까지예요.")
    else:
        category = request.POST.get("category")
        due = parse_date((request.POST.get("due") or "").strip()) if (request.POST.get("due") or "").strip() else None
        TargetTodo.objects.create(target=target, text=text, category=category if category in CATEGORIES else "etc", due=due, order=target.todos.count())
    return _back(f"#target-{target.id}")


@require_POST
@private_view
def job_todo_toggle(request, todo_id):
    todo = get_object_or_404(TargetTodo, id=todo_id)
    todo.done = not todo.done
    todo.save(update_fields=["done"])
    todos = list(TargetTodo.objects.filter(target_id=todo.target_id))
    done, total = _progress(todos, job_catalog.my_spec())
    return JsonResponse({"ok": True, "done": todo.done, "target_done": done, "target_total": total})


@require_POST
@private_view
def job_todo_delete(request, todo_id):
    todo = get_object_or_404(TargetTodo, id=todo_id)
    target_id = todo.target_id
    todo.delete()
    return _back(f"#target-{target_id}")


@require_POST
@private_view
def job_check_now(request):
    if not JobTarget.objects.filter(watch=True).exists():
        messages.error(request, "먼저 지원처를 담아 주세요.")
        return _back()
    recent = JobWatchRun.objects.first()
    if recent and (timezone.now() - recent.ran_at).total_seconds() < 120:
        messages.error(request, "방금 확인했어요. 2분 뒤에 다시 눌러 주세요.")
        return _back()
    jobwatch.start_in_background()
    messages.success(request, "새 공고 확인을 시작했어요. 1분쯤 뒤 새로 고침하면 보여요.")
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
