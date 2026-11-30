"""이력서·목표 직무 (Profile › Resume).

모두 관리자(superuser)만. 공개 화면·API 어디에도 쓰지 않는다.
- 이력서 파일은 nginx 가 서빙하지 않는 private_media/ 에 두고 이 뷰가 권한을 확인한 뒤 내려 줌
- 응답은 no-store · noindex (브라우저·프록시에 남지 않게)
- 목표 직무마다 '필요한 것'을 할 일 목록으로 관리. AI 추천은 누를 때만 부르고 결과는 고른 것만 저장
"""

import json
import os
from functools import wraps

from django.contrib import messages
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from studio.models import (
    Activity, Award, BasicInfo, Certification, Education, Internship, Leadership, Project, Publication, Research,
    ResumeFile, ResumeNote, RoleTodo, Skill, TargetRole, Teaching,
)
from tools import ai

from .common import admin_view, get_next_order

MAX_FILE_BYTES = 20 * 1024 * 1024
ALLOWED_EXT = {".pdf", ".doc", ".docx", ".hwp", ".hwpx", ".txt", ".md", ".png", ".jpg", ".jpeg"}
MAX_ROLES = 40
MAX_TODOS_PER_ROLE = 60
CATEGORIES = {key for key, _ in RoleTodo.CATEGORY_CHOICES}
STATUSES = {key for key, _ in TargetRole.STATUS_CHOICES}


def private_view(view_func):
    """관리자만 + 어디에도 남지 않게(no-store) + 검색 로봇 금지."""

    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        response = view_func(request, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["X-Robots-Tag"] = "noindex, nofollow, noarchive"
        return response

    return admin_view(wrapped)


def _back():
    return redirect("studio:profile_resume")


def _date(value):
    return parse_date((value or "").strip()) if (value or "").strip() else None


def _role_fields(post):
    status = post.get("status", "interested")
    url = (post.get("url") or "").strip()[:500]
    return {
        "title": (post.get("title") or "").strip()[:120],
        "organization": (post.get("organization") or "").strip()[:160],
        "fit_note": (post.get("fit_note") or "").strip()[:3000],
        "status": status if status in STATUSES else "interested",
        "deadline": _date(post.get("deadline")),
        "url": url if url.startswith(("http://", "https://")) else "",
    }


@private_view
def profile_resume(request):
    if request.method == "POST":  # 이력서 파일 올리기
        upload = request.FILES.get("file")
        if upload is None:
            messages.error(request, "올릴 파일을 골라 주세요.")
            return _back()
        ext = os.path.splitext(upload.name)[1].lower()
        if ext not in ALLOWED_EXT:
            messages.error(request, "PDF·워드·한글·글·그림 파일만 올릴 수 있어요.")
            return _back()
        if upload.size > MAX_FILE_BYTES:
            messages.error(request, "파일은 20MB 까지 올릴 수 있어요.")
            return _back()
        ResumeFile.objects.create(
            title=(request.POST.get("title") or "").strip()[:120],
            note=(request.POST.get("note") or "").strip()[:300],
            original_name=os.path.basename(upload.name)[:255],
            size=upload.size,
            file=upload,
        )
        messages.success(request, "이력서 파일을 올렸어요. 관리자만 볼 수 있어요.")
        return _back()

    roles = list(TargetRole.objects.prefetch_related("todos"))
    today = timezone.localdate()
    total = done = 0
    for role in roles:
        todos = list(role.todos.all())
        role.todo_list = todos
        role.todo_total = len(todos)
        role.todo_done = sum(1 for t in todos if t.done)
        role.percent = round(role.todo_done * 100 / role.todo_total) if todos else 0
        role.days_left = (role.deadline - today).days if role.deadline else None
        total += role.todo_total
        done += role.todo_done
    upcoming = sorted(
        (t for role in roles if role.status != "closed" for t in role.todo_list if not t.done and t.due),
        key=lambda t: t.due,
    )[:8]
    for todo in upcoming:
        todo.days_left = (todo.due - today).days
    return render(request, "studio/profile_resume.html", {
        "files": ResumeFile.objects.all(),
        "note": ResumeNote.load(),
        "roles": roles,
        "todo_total": total,
        "todo_done": done,
        "todo_percent": round(done * 100 / total) if total else 0,
        "upcoming": upcoming,
        "status_choices": TargetRole.STATUS_CHOICES,
        "category_choices": RoleTodo.CATEGORY_CHOICES,
        "ai_ready": bool(ai.settings.ANTHROPIC_API_KEY),
    })


@private_view
def resume_file_download(request, file_id):
    item = get_object_or_404(ResumeFile, id=file_id)
    try:
        handle = item.file.open("rb")
    except (FileNotFoundError, ValueError) as exc:
        raise Http404("파일이 없습니다.") from exc
    return FileResponse(handle, as_attachment=True, filename=item.original_name or os.path.basename(item.file.name))


@require_POST
@private_view
def resume_file_delete(request, file_id):
    item = get_object_or_404(ResumeFile, id=file_id)
    item.file.delete(save=False)
    item.delete()
    messages.success(request, "파일을 지웠어요.")
    return _back()


@require_POST
@private_view
def resume_note_save(request):
    note = ResumeNote.load()
    note.text = (request.POST.get("text") or "")[:8000]
    note.save()
    messages.success(request, "메모를 저장했어요.")
    return _back()


# ── 목표 직무 ─────────────────────────────

def _add_todos(role, items):
    order = role.todos.count()
    rows = []
    for item in items[: MAX_TODOS_PER_ROLE - order]:
        text = str(item.get("text") or "").strip()[:300] if isinstance(item, dict) else ""
        if not text:
            continue
        category = item.get("category")
        rows.append(RoleTodo(role=role, text=text, category=category if category in CATEGORIES else "etc", order=order + len(rows)))
    RoleTodo.objects.bulk_create(rows)
    return len(rows)


@require_POST
@private_view
def role_create(request):
    fields = _role_fields(request.POST)
    if not fields["title"]:
        messages.error(request, "직무 이름을 적어 주세요.")
        return _back()
    if TargetRole.objects.count() >= MAX_ROLES:
        messages.error(request, f"목표 직무는 {MAX_ROLES}개까지 둘 수 있어요.")
        return _back()
    role = TargetRole.objects.create(order=get_next_order(TargetRole), from_ai=request.POST.get("from_ai") == "1", **fields)
    try:  # AI 추천에서 고른 직무는 필요한 것 목록이 같이 옴
        todos = json.loads(request.POST.get("todos") or "[]")
    except json.JSONDecodeError:
        todos = []
    added = _add_todos(role, todos if isinstance(todos, list) else [])
    messages.success(request, f"'{role.title}' 을(를) 추가했어요." + (f" 할 일 {added}개도 넣었어요." if added else ""))
    return redirect(f"{_back().url}#role-{role.id}")


@require_POST
@private_view
def role_update(request, role_id):
    role = get_object_or_404(TargetRole, id=role_id)
    fields = _role_fields(request.POST)
    if not fields["title"]:
        messages.error(request, "직무 이름을 적어 주세요.")
        return _back()
    for key, value in fields.items():
        setattr(role, key, value)
    role.save()
    messages.success(request, "저장했어요.")
    return redirect(f"{_back().url}#role-{role.id}")


@require_POST
@private_view
def role_delete(request, role_id):
    role = get_object_or_404(TargetRole, id=role_id)
    role.delete()
    messages.success(request, "직무와 그 할 일을 지웠어요.")
    return _back()


@require_POST
@private_view
def role_todo_create(request, role_id):
    role = get_object_or_404(TargetRole, id=role_id)
    text = (request.POST.get("text") or "").strip()[:300]
    if not text:
        messages.error(request, "할 일을 적어 주세요.")
    elif role.todos.count() >= MAX_TODOS_PER_ROLE:
        messages.error(request, f"직무 하나에 할 일은 {MAX_TODOS_PER_ROLE}개까지예요.")
    else:
        category = request.POST.get("category")
        RoleTodo.objects.create(role=role, text=text, category=category if category in CATEGORIES else "etc",
                                due=_date(request.POST.get("due")), order=role.todos.count())
    return redirect(f"{_back().url}#role-{role.id}")


@require_POST
@private_view
def role_todo_toggle(request, todo_id):
    todo = get_object_or_404(RoleTodo, id=todo_id)
    todo.done = not todo.done
    todo.done_at = timezone.now() if todo.done else None
    todo.save(update_fields=["done", "done_at"])
    todos = RoleTodo.objects.filter(role_id=todo.role_id)
    total, done = todos.count(), todos.filter(done=True).count()
    return JsonResponse({"ok": True, "done": todo.done, "role_done": done, "role_total": total,
                         "all_done": RoleTodo.objects.filter(done=True).count(), "all_total": RoleTodo.objects.count()})


@require_POST
@private_view
def role_todo_delete(request, todo_id):
    todo = get_object_or_404(RoleTodo, id=todo_id)
    role_id = todo.role_id
    todo.delete()
    return redirect(f"{_back().url}#role-{role_id}")


# ── AI: 내 이력으로 어울리는 직무와 필요한 것 ─────────────

ROLE_SYSTEM = (
    "너는 한국의 이공계 진로 상담가다. 아래 한 사람의 이력(학력·연구·경험·프로젝트·기술·수상·자격)과 본인 메모를 보고, "
    "이 사람과 실제로 잘 맞는 직무를 골라 준다. 이력에 근거가 있는 직무만 고르고, 근거가 약하면 솔직히 적는다. "
    "직무마다 지원하려면 더 갖춰야 할 것을 구체적인 할 일로 적는다 — '공부하기' 같은 막연한 말 대신 "
    "무엇을 어느 수준까지, 무엇을 만들어 보일지. 이미 갖춘 것은 할 일에 넣지 않는다. 이력에 없는 사실을 지어내지 않는다. 한국어 존댓말(해요체)."
)
ROLE_TOOL = {
    "name": "suggest_roles",
    "description": "이력과 잘 맞는 직무들과, 직무마다 지원 전에 갖춰야 할 것",
    "input_schema": {
        "type": "object",
        "properties": {
            "summary": {"type": "string", "description": "이 사람의 강점을 두세 문장으로"},
            "roles": {
                "type": "array",
                "description": "잘 맞는 순서로 4~6개",
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "직무 이름 (예: 무선통신 물리계층 연구원)"},
                        "organization": {"type": "string", "description": "어떤 곳에서 뽑는지 (회사 유형·기관 예시)"},
                        "fit": {"type": "string", "description": "이력의 어떤 점 때문에 어울리는지, 약한 점은 무엇인지"},
                        "todos": {
                            "type": "array",
                            "description": "지원 전에 갖춰야 할 것 4~8개",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "text": {"type": "string"},
                                    "category": {"type": "string", "enum": ["skill", "experience", "cert", "document", "etc"]},
                                },
                                "required": ["text", "category"],
                            },
                        },
                    },
                    "required": ["title", "fit", "todos"],
                },
            },
        },
        "required": ["roles"],
    },
}


def _period(start, end, current=False):
    a = start.strftime("%Y.%m") if start else ""
    b = "현재" if current else (end.strftime("%Y.%m") if end else "")
    return f"{a}~{b}" if a or b else ""


def career_text():
    """AI 에 보낼 이력 요약. Studio 에 적어 둔 것(숨김 포함) — 연락처·사진·첨부 파일은 넣지 않음."""
    lines = []

    def section(title, rows):
        rows = [" · ".join(str(x).strip() for x in row if x and str(x).strip()) for row in rows]
        rows = [r for r in rows if r]
        if rows:
            lines.append(f"## {title}")
            lines.extend(f"- {r[:500]}" for r in rows[:25])

    info = BasicInfo.objects.first()
    if info:
        section("소개", [(info.affiliation, info.headline, info.bio), ("관심 분야", info.interests), ("키워드", info.keywords)])
    section("학력", [(e.school_name, e.major, e.get_degree_display(), e.get_status_display(), _period(e.start_date, e.end_date), e.gpa and f"학점 {e.gpa}", e.description) for e in Education.objects.all()])
    section("인턴·근무", [(i.company_name, i.department, i.position, _period(i.start_date, i.end_date, i.is_current), i.description) for i in Internship.objects.all()])
    section("연구", [(r.lab_name, r.project_name, r.role, _period(r.start_date, r.end_date, r.is_current), r.output, r.description) for r in Research.objects.all()])
    section("프로젝트", [(p.title, p.subtitle, _period(p.period_start, p.period_end, p.is_current), p.tech_stack and f"기술: {p.tech_stack}", p.role and f"역할: {p.role}", p.description, p.results and f"성과: {p.results}") for p in Project.objects.all()])
    section("논문·발표", [(p.title, p.venue, p.get_status_display(), p.date and p.date.strftime("%Y.%m")) for p in Publication.objects.all()])
    section("기술", [(s.name, s.get_category_display(), s.note) for s in Skill.objects.all()])
    section("자격·어학", [(c.name, c.issuer, c.score) for c in Certification.objects.all()])
    section("수상", [(a.title, a.organizer, a.award_name) for a in Award.objects.all()])
    section("활동", [(a.title, a.organization_name, a.role, a.description) for a in Activity.objects.all()])
    section("리더십", [(x.organization_name, x.position, x.description) for x in Leadership.objects.all()])
    section("조교·강의", [(t.course_name, t.institution, t.get_role_display()) for t in Teaching.objects.all()])
    return "\n".join(lines)


@require_POST
@private_view
def role_suggest(request):
    """내 이력 + 비공개 메모 → 어울리는 직무와 필요한 것. 결과는 저장하지 않고 화면에만 (고른 것만 role_create 로 저장)."""
    career = career_text()
    if len(career) < 80:
        return JsonResponse({"error": "이력이 거의 비어 있어요. Career·Projects·Skills 를 먼저 채워 주세요."}, status=400)
    note = ResumeNote.load().text.strip()
    existing = ", ".join(TargetRole.objects.values_list("title", flat=True))
    content = f"# 이력\n{career[:14000]}"
    if note:
        content += f"\n\n# 본인 메모 (희망·조건)\n{note[:3000]}"
    if existing:
        content += f"\n\n# 이미 적어 둔 목표 직무 (겹치지 않게, 다른 방향도 섞어서)\n{existing[:800]}"
    try:
        ai.check(request.user, len(content))
        raw = ai.call(request.user, "career", system=ROLE_SYSTEM, tool=ROLE_TOOL, content=content, max_tokens=3500)
    except ai.AIError as exc:
        return JsonResponse({"error": str(exc)}, status=getattr(exc, "status", 400) or 400)
    roles = []
    for item in (raw.get("roles") or [])[:8]:
        if not isinstance(item, dict) or not str(item.get("title") or "").strip():
            continue
        todos = [{"text": str(t.get("text") or "").strip()[:300], "category": t.get("category") if t.get("category") in CATEGORIES else "etc"}
                 for t in (item.get("todos") or [])[:10] if isinstance(t, dict) and str(t.get("text") or "").strip()]
        roles.append({"title": str(item["title"]).strip()[:120], "organization": str(item.get("organization") or "").strip()[:160],
                      "fit": str(item.get("fit") or "").strip()[:1200], "todos": todos})
    return JsonResponse({"summary": str(raw.get("summary") or "").strip()[:800], "roles": roles})
