"""이력서·자기소개서 (Profile › Resume).

자주 나오는 문항(자기소개·지원동기·성격의 장단점 …)이 미리 목록에 있고, 문항마다 글을 써서 저장해 둔다.
내가 만든 문항도 더할 수 있고, PDF 같은 파일도 올려 둘 수 있다.
Studio 는 관리자만 들어오고, 응답은 no-store · noindex. 파일은 nginx 가 서빙하지 않는 private_media/ 에 둠.
"""

import os
from functools import wraps

from django.contrib import messages
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from studio.models import ResumeAnswer, ResumeFile

from .common import admin_view

MAX_FILE_BYTES = 20 * 1024 * 1024
ALLOWED_EXT = {".pdf", ".doc", ".docx", ".hwp", ".hwpx", ".txt", ".md", ".png", ".jpg", ".jpeg"}
MAX_TEXT = 20000
MAX_CUSTOM = 60

# (key, 묶음, 문항, 쓸 때 참고, 흔한 글자 수)
PRESETS = [
    ("intro-line", "resume", "한 줄 소개", "이력서 맨 위에 넣는 한두 문장. 무엇을 하는 사람이고 무엇을 하고 싶은지", 100),
    ("education", "resume", "학력 사항", "학교·전공·기간·학점, 주요 수강 과목, 졸업 논문 주제", None),
    ("research", "resume", "연구 경험", "연구실·과제 이름, 내가 맡은 부분, 쓴 방법과 결과(논문·특허), 기간", None),
    ("experience", "resume", "경력·인턴", "회사·부서·기간, 한 일과 성과를 숫자로", None),
    ("projects", "resume", "프로젝트", "무엇을 왜 만들었는지, 내 역할, 쓴 기술, 결과와 배운 점", None),
    ("skills", "resume", "보유 기술", "언어·도구·장비를 '어디에 써 봤는지'와 함께 (예: USRP — OFDM 송수신 실험)", None),
    ("certs", "resume", "자격·어학", "자격증, 어학 성적(점수·취득일·유효기간)", None),
    ("awards", "resume", "수상·대외활동", "대회·수상·학회 발표·봉사·동아리", None),
    ("military", "resume", "병역·기타", "병역 사항, 보훈·장애 여부 등 지원서에 적는 것", None),
    ("self-intro", "essay", "자기소개", "나는 어떤 사람인지. 강점 하나와 그걸 보여 주는 경험 하나로", 700),
    ("growth", "essay", "성장 과정", "지금의 나를 만든 계기나 환경. 사건 → 내 선택 → 달라진 점", 700),
    ("motivation", "essay", "지원 동기", "왜 이 회사·이 직무인지. 회사가 하는 일과 내 경험이 만나는 지점", 700),
    ("personality", "essay", "성격의 장단점", "장점은 경험으로, 단점은 고치려고 한 노력과 함께", 700),
    ("aspiration", "essay", "입사 후 포부", "1년 차·3년 차·10년 차에 하고 싶은 일을 구체적으로", 700),
    ("competency", "essay", "직무 역량 (전공·연구)", "이 직무에 필요한 역량과 그걸 쌓은 과정. 과목·연구·프로젝트", 1000),
    ("problem", "essay", "가장 어려웠던 문제와 해결", "상황 → 원인 분석 → 내가 한 일 → 결과 (숫자가 있으면 넣기)", 1000),
    ("teamwork", "essay", "협업·갈등 경험", "팀에서 생긴 갈등이나 어려움, 내 역할, 어떻게 풀었는지", 700),
    ("challenge", "essay", "도전·실패 경험", "목표를 높게 잡았던 일이나 실패한 일, 거기서 배운 것", 700),
    ("leadership", "essay", "리더십 경험", "사람들을 이끌거나 먼저 나서서 바꾼 일", 700),
    ("strength", "essay", "나만의 강점 (차별점)", "다른 지원자와 다른 점. 근거가 되는 결과물", 500),
    ("research-summary", "essay", "연구 내용 요약 (석사)", "연구 배경 → 문제 → 방법 → 결과 → 의의. 비전공자도 알아듣게", 1000),
    ("values", "essay", "가치관·직업관", "일할 때 중요하게 여기는 것과 그렇게 된 이유", 500),
    ("one-minute", "interview", "1분 자기소개 (면접)", "소리 내어 1분 — 300자쯤. 이름·강점·경험 하나·포부", 300),
    ("last-word", "interview", "마지막으로 하고 싶은 말", "짧게. 준비한 것 중 못 한 이야기나 의지", 200),
    ("questions", "interview", "회사에 하고 싶은 질문", "팀이 하는 일, 신입이 맡는 일, 성장 기회에 대한 질문 두세 개", None),
    ("weakness-qna", "interview", "예상 질문과 답 (약점·공백기 등)", "물어볼 것 같은 곤란한 질문과 내 답", None),
]
PRESET_BY_KEY = {p[0]: p for p in PRESETS}
GROUPS = [key for key, _ in ResumeAnswer.GROUP_CHOICES]
GROUP_LABELS = dict(ResumeAnswer.GROUP_CHOICES)


def private_view(view_func):
    """관리자만 + 어디에도 남지 않게(no-store) + 검색 로봇 금지."""

    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        response = view_func(request, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["X-Robots-Tag"] = "noindex, nofollow, noarchive"
        return response

    return admin_view(wrapped)


def _back(anchor=""):
    return redirect(f"/studio/profile/resume/{anchor}")


def sections():
    """[(묶음 이름, [문항…])] — 미리 있는 문항(쓴 글이 있으면 채워서) + 내가 만든 문항."""
    saved = {a.key: a for a in ResumeAnswer.objects.exclude(key="")}
    groups = {key: [] for key in GROUPS}
    for key, group, title, guide, limit in PRESETS:
        row = saved.get(key)
        groups[group].append({"id": row.id if row else None, "key": key, "title": title, "guide": guide, "limit": (row.limit if row else None) or limit,
                              "text": row.text if row else "", "updated_at": row.updated_at if row else None, "custom": False})
    for row in ResumeAnswer.objects.filter(key=""):
        groups["custom"].append({"id": row.id, "key": "", "title": row.title, "guide": "", "limit": row.limit, "text": row.text, "updated_at": row.updated_at, "custom": True})
    return [(key, GROUP_LABELS[key], rows) for key, rows in groups.items()]


@private_view
def profile_resume(request):
    if request.method == "POST":  # 파일 올리기
        upload = request.FILES.get("file")
        if upload is None:
            messages.error(request, "올릴 파일을 골라 주세요.")
            return _back("#files")
        ext = os.path.splitext(upload.name)[1].lower()
        if ext not in ALLOWED_EXT:
            messages.error(request, "PDF·워드·한글·글·그림 파일만 올릴 수 있어요.")
            return _back("#files")
        if upload.size > MAX_FILE_BYTES:
            messages.error(request, "파일은 20MB 까지 올릴 수 있어요.")
            return _back("#files")
        ResumeFile.objects.create(
            title=(request.POST.get("title") or "").strip()[:120], note=(request.POST.get("note") or "").strip()[:300],
            original_name=os.path.basename(upload.name)[:255], size=upload.size, file=upload,
        )
        messages.success(request, "파일을 올렸어요.")
        return _back("#files")
    groups = sections()
    rows = [row for _, _, items in groups for row in items]
    return render(request, "studio/profile_resume.html", {
        "groups": groups, "files": ResumeFile.objects.all(),
        "written": sum(1 for r in rows if r["text"].strip()), "total": len(rows),
    })


@require_POST
@private_view
def resume_answer_save(request):
    """문항 하나 저장. 미리 있는 문항은 key 로, 내가 만든 문항은 id 로. 처음 쓰는 미리 있는 문항은 이때 만들어짐."""
    text = (request.POST.get("text") or "")[:MAX_TEXT]
    key, answer_id = request.POST.get("key") or "", request.POST.get("id") or ""
    try:
        limit = int(request.POST.get("limit") or 0) or None
    except ValueError:
        limit = None
    if limit is not None and not 10 <= limit <= 10000:
        limit = None
    if key:
        if key not in PRESET_BY_KEY:
            return JsonResponse({"error": "없는 문항이에요."}, status=400)
        _, group, title, _, default_limit = PRESET_BY_KEY[key]
        answer = ResumeAnswer.objects.filter(key=key).first() or ResumeAnswer(key=key, group=group, title=title, order=list(PRESET_BY_KEY).index(key))
    else:
        answer = get_object_or_404(ResumeAnswer, id=answer_id, key="") if answer_id.isdigit() else None
        if answer is None:
            return JsonResponse({"error": "문항을 찾지 못했어요."}, status=400)
        title = (request.POST.get("title") or "").strip()[:200]
        if title:
            answer.title = title
    answer.text = text
    answer.limit = limit
    answer.save()
    return JsonResponse({"ok": True, "id": answer.id, "chars": len(text), "saved_at": answer.updated_at.astimezone().strftime("%m.%d %H:%M")})


@require_POST
@private_view
def resume_answer_create(request):
    title = (request.POST.get("title") or "").strip()[:200]
    if not title:
        messages.error(request, "문항을 적어 주세요.")
        return _back("#custom")
    if ResumeAnswer.objects.filter(key="").count() >= MAX_CUSTOM:
        messages.error(request, f"내가 만든 문항은 {MAX_CUSTOM}개까지예요.")
        return _back("#custom")
    try:
        limit = int(request.POST.get("limit") or 0) or None
    except ValueError:
        limit = None
    answer = ResumeAnswer.objects.create(group="custom", title=title, limit=limit if limit and 10 <= limit <= 10000 else None, order=1000 + ResumeAnswer.objects.count())
    return _back(f"#answer-{answer.id}")


@require_POST
@private_view
def resume_answer_delete(request, answer_id):
    """내가 만든 문항은 지우고, 미리 있는 문항은 쓴 글만 비움(문항은 목록에 남음)."""
    answer = get_object_or_404(ResumeAnswer, id=answer_id)
    answer.delete()
    messages.success(request, "지웠어요.")
    return _back()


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
    return _back("#files")
