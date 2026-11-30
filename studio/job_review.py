"""지원처 하나에 대한 AI 점검: 내 이력과 그 곳의 요건·전형을 견주어, 목록에 없는데 더 필요한 것을 찾는다.

AI 는 공고 원문이나 웹을 보지 못한다 — 화면에 있는 요건·전형과 내가 Studio 에 넣어 둔 이력만 보고 답한다.
그래서 항목마다 근거의 종류(요건 대비 · 전형 대비 · 일반 지식)를 밝히게 하고, 일반 지식은 '공고 확인'으로 표시한다.
연락처·사진·첨부 파일·자기소개서 글은 보내지 않는다. 결과는 그 지원처에 저장해 다음에도 보인다.
"""

import json

from .models import (Activity, Award, BasicInfo, Certification, Education, Internship, Leadership, Project, Publication, Research, Skill, TargetTodo, Teaching)

CATEGORIES = {key for key, _ in TargetTodo.CATEGORY_CHOICES}
SOURCES = {"requirement": "요건 대비", "process": "전형 대비", "general": "일반 지식 · 공고 확인"}
PRIORITIES = {"high": "먼저", "mid": "다음", "low": "여유 될 때"}
MAX_ITEMS = 10

SYSTEM = """너는 채용 준비 상태를 점검하는 심사자다. 지원자 한 사람의 이력과 지원처 한 곳의 요건·전형을 받아, 지금 목록에 없는데 지원 전에 더 갖춰야 할 것을 찾는다.

반드시 지킬 것:
- 객관적으로만 쓴다. 칭찬·격려·위로·응원, "충분히 가능", "열심히" 같은 말을 쓰지 않는다. 좋은 점을 늘어놓지 않는다.
- 받은 자료에 있는 사실만 근거로 삼는다. 이력에 없는 것은 없는 것으로 본다. 지원자의 실력이나 의도를 짐작하지 않는다.
- 너는 공고 원문을 볼 수 없다. 그 회사의 점수 기준·일정·모집 인원 같은 구체적인 숫자를 지어내지 않는다. 자료에 없는 회사 사실은 source 를 general 로 하고 basis 에 "공고에서 확인 필요"라고 적는다.
- 항목은 확인할 수 있는 행동이나 결과물로 쓴다 (예: "OPIc IM2 이상 취득", "3GPP 기고문·표준 관련 실적을 한 쪽으로 정리"). "역량 강화", "꾸준한 노력" 같은 모호한 말은 쓰지 않는다.
- '이미 있는 할 일'은 상태가 무엇이든(미충족·확인 안 됨 포함) 화면에 이미 있다. 그 항목을 다시 내지 않는다. 같은 시험·서류·확인을 다른 말로 바꾸거나 더 잘게 쪼갠 것도 겹치는 것이다. 목록에 없는 것만 낸다.
- 더 필요한 것이 없으면 items 를 비운다. 억지로 채우지 않는다.
- 한국어, 해요체가 아닌 짧은 명사형·평서문으로 쓴다.

source 는 근거의 종류다:
- requirement: 받은 요건과 이력을 견주어 모자란 것
- process: 받은 전형 단계(필기·면접·발표 등)에 대비해 준비물이 이력에 없는 것
- general: 받은 자료에는 없지만 이 직무·업종의 채용에서 일반적으로 요구되는 것 (공고 확인이 필요함)

summary 에는 지금 상태를 두세 문장으로 쓴다: 충족한 요건 수와 모자란 것, 가장 큰 공백 하나. 평가어(좋다·훌륭하다·아쉽다) 없이 사실만."""

TOOL = {
    "name": "report_gaps",
    "description": "지원 전에 더 갖춰야 할 것을 보고한다.",
    "input_schema": {
        "type": "object",
        "properties": {
            "summary": {"type": "string", "description": "지금 상태 두세 문장. 사실만"},
            "items": {
                "type": "array",
                "description": "더 필요한 것, 급한 순서로 0~8개",
                "items": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "확인할 수 있는 행동·결과물 한 줄 (80자 안쪽)"},
                        "category": {"type": "string", "enum": ["lang", "grade", "paper", "test", "document", "etc"]},
                        "source": {"type": "string", "enum": ["requirement", "process", "general"]},
                        "basis": {"type": "string", "description": "왜 필요한지: 자료의 어느 요건·전형·이력 항목에서 나왔는지 한두 문장"},
                        "priority": {"type": "string", "enum": ["high", "mid", "low"]},
                    },
                    "required": ["text", "category", "source", "basis", "priority"],
                },
            },
        },
        "required": ["summary", "items"],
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
        section("소개", [(info.affiliation, info.headline), ("관심 분야", info.interests), ("키워드", info.keywords)])
    section("학력", [(e.school_name, e.major, e.get_degree_display(), e.get_status_display(), _period(e.start_date, e.end_date), e.gpa and f"학점 {e.gpa}", e.description) for e in Education.objects.all()])
    section("인턴·근무", [(i.company_name, i.department, i.position, _period(i.start_date, i.end_date, i.is_current), i.description) for i in Internship.objects.all()])
    section("연구", [(r.lab_name, r.project_name, r.role, _period(r.start_date, r.end_date, r.is_current), r.output, r.description) for r in Research.objects.all()])
    section("프로젝트", [(p.title, p.subtitle, _period(p.period_start, p.period_end, p.is_current), p.tech_stack and f"기술: {p.tech_stack}", p.role and f"역할: {p.role}", p.results and f"성과: {p.results}") for p in Project.objects.all()])
    section("논문·발표", [(p.title, p.venue, p.get_publication_type_display(), p.get_publication_kind_display(), p.get_status_display(), p.date and p.date.strftime("%Y.%m")) for p in Publication.objects.all()])
    section("기술", [(s.name, s.get_category_display(), s.note) for s in Skill.objects.all()])
    section("자격·어학", [(c.name, c.issuer, c.score) for c in Certification.objects.all()])
    section("수상", [(a.title, a.organizer, a.award_name) for a in Award.objects.all()])
    section("활동", [(a.title, a.organization_name, a.role) for a in Activity.objects.all()])
    section("리더십", [(x.organization_name, x.position) for x in Leadership.objects.all()])
    section("조교·강의", [(t.course_name, t.institution, t.get_role_display()) for t in Teaching.objects.all()])
    return "\n".join(lines)


def build_content(target, todos, process=""):
    """AI 에 보낼 글. todos 는 _progress 를 거쳐 auto_ok·hint·is_done 이 붙은 것."""
    lines = [f"# 지원처\n- 이름: {target.name}", f"- 직무: {target.role or '(미정)'}"]
    if target.hire_type:
        lines.append(f"- 채용 형태: {target.hire_type}")
    if target.category:
        lines.append(f"- 분야: {target.category}")
    if process:
        lines.append(f"- 전형: {process}")
    lines.append("\n# 이미 있는 할 일 (요건) 과 지금 상태")
    for todo in todos:
        state = "충족" if todo.is_done else ("미충족" if todo.auto_ok is False else "확인 안 됨")
        lines.append(f"- [{state}] ({todo.get_category_display()}) {todo.text}" + (f" — {todo.hint}" if todo.hint else ""))
    if not todos:
        lines.append("- (없음)")
    career = career_text()
    lines.append("\n# 지원자 이력 (Studio 에 적어 둔 것이 전부)\n" + (career[:16000] or "(비어 있음)"))
    return "\n".join(lines)


def clean(raw, existing=()):
    """AI 답을 화면·저장용으로 다듬음. 이미 있는 할 일과 글이 같은 것은 뺌."""
    have = {str(t).strip() for t in existing}
    items = []
    for item in (raw.get("items") or [])[:MAX_ITEMS]:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()[:300]
        if not text or text in have:
            continue
        have.add(text)
        items.append({
            "text": text,
            "category": item.get("category") if item.get("category") in CATEGORIES else "etc",
            "source": item.get("source") if item.get("source") in SOURCES else "general",
            "basis": str(item.get("basis") or "").strip()[:500],
            "priority": item.get("priority") if item.get("priority") in PRIORITIES else "mid",
        })
    order = {"high": 0, "mid": 1, "low": 2}
    items.sort(key=lambda i: order[i["priority"]])
    return {"summary": str(raw.get("summary") or "").strip()[:800], "items": items}


def load(text, todo_texts=()):
    """저장해 둔 점검 결과를 화면용으로. 이미 할 일에 더한 항목은 added 로 표시."""
    try:
        data = json.loads(text) if text else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return None
    have = set(todo_texts)
    category_labels = dict(TargetTodo.CATEGORY_CHOICES)
    for item in data.get("items") or []:
        item["added"] = item["text"] in have
        item["source_label"] = SOURCES.get(item.get("source"), "")
        item["priority_label"] = PRIORITIES.get(item.get("priority"), "")
        item["category_label"] = category_labels.get(item.get("category"), "")
    return data
