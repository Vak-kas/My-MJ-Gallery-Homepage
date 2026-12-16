"""이력서 만들기 — Studio 에 적어 둔 것을 이력서 한 벌로 묶는다.

화면(인쇄 → PDF)과 Word 파일이 같은 자료(build)를 쓴다. 양식은 두 가지:
- table: 표 양식 (이 력 서 · 인적 사항 표 · 항목마다 표)
- free : 자유 양식 (왼쪽 사진·연락처, 오른쪽에 항목을 글로)

무엇을 넣을지는 주소의 값으로 정한다 (저장하지 않음 — 지원처마다 다르게 뽑아 쓰는 용도):
  t=table|free · f=1(골랐음) · s=넣을 묶음 · i=넣을 항목("pub-3") · photo=1
f 가 없으면 처음 연 것 — 자기소개서 글만 빼고 다 넣는다.
"""

from datetime import date

from .models import (Activity, Award, BasicInfo, Certification, Contact, Education, Internship, Leadership, Project, Publication, Research,
                     ResumeAnswer, ResumeProfile, Skill, Teaching)

TEMPLATES = [("table", "표 양식"), ("free", "자유 양식")]


def _ym(d):
	return d.strftime("%Y.%m") if d else ""


def _period(start, end, current=False):
	a, b = _ym(start), "현재" if current else _ym(end)
	return f"{a} ~ {b}" if a and b else a or b


def _lines(text, limit=4):
	"""여러 줄 글 → 줄 목록 (글머리 기호는 뗌)."""
	out = [ln.strip().lstrip("-•·*").strip() for ln in (text or "").splitlines()]
	return [ln for ln in out if ln][:limit]


def age_on(birth, today=None):
	"""만 나이."""
	today = today or date.today()
	return today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))


def _plain(name):
	"""이름 견주기용: 글자·숫자만, 소문자로 ("MinJae Seo*" → "minjaeseo")."""
	return "".join(ch for ch in (name or "").lower() if ch.isalnum())


def author_role(authors, my_names):
	"""저자 목록에서 내가 맨 앞이면 '주저자', 뒤에 있으면 '공저자', 없으면 ''."""
	mine = {_plain(n) for n in my_names if _plain(n)}
	people = [_plain(part.strip().removeprefix("and ")) for part in (authors or "").replace(";", ",").replace(" and ", ", ").split(",")]
	people = [p for p in people if p]
	if not mine or not people:
		return ""
	if people[0] in mine:
		return "주저자"
	return "공저자" if any(p in mine for p in people[1:]) else ""


def _section(key, title, columns, items, wide=None):
	"""columns: 표 머리글. items: [{"id", "cells": [...], "desc": [줄…]}] — cells[0] 은 기간·날짜, cells[1] 은 이름."""
	return {"key": key, "title": title, "columns": columns, "items": items, "wide": wide or 1}


def all_sections():
	"""넣을 수 있는 것 전부 (숨김 포함 — 이력서는 나만 봄)."""
	out = []
	info = BasicInfo.objects.first()
	my_names = (info.korean_name, info.english_name) if info else ()

	def pub_kind(p):
		place = "국제" if p.publication_type == "international" else "국내"
		return " · ".join(x for x in (place, author_role(p.authors, my_names)) if x) + ("" if p.status == "published" else f" ({p.get_status_display()})")

	out.append(_section("edu", "학력사항", ["기간", "학교명", "전공", "졸업 여부", "학점"], [
		{"id": f"edu-{e.id}", "cells": [_period(e.start_date, e.end_date, e.status == "enrolled" and not e.end_date), e.school_name, e.major,
		                                 " ".join(x for x in (e.get_degree_display() if e.degree != "none" else "", e.get_status_display()) if x), e.gpa],
		 "desc": _lines(e.description)} for e in Education.objects.all()]))
	out.append(_section("career", "경력사항", ["기간", "회사명", "부서 · 직위", "담당 업무"], [
		{"id": f"career-{i.id}", "cells": [_period(i.start_date, i.end_date, i.is_current), i.company_name,
		                                    " · ".join(x for x in (i.department, i.position) if x), " / ".join(_lines(i.description, 3))],
		 "desc": _lines(i.description)} for i in Internship.objects.all()], wide=3))
	out.append(_section("research", "연구 경험", ["기간", "연구 과제", "연구실 · 역할", "성과"], [
		{"id": f"research-{r.id}", "cells": [_period(r.start_date, r.end_date, r.is_current), r.project_name,
		                                      " · ".join(x for x in (r.lab_name, r.role) if x), " / ".join(_lines(r.output, 3))],
		 "desc": _lines(r.description) + _lines(r.output, 3)} for r in Research.objects.all()], wide=1))
	out.append(_section("project", "프로젝트", ["기간", "프로젝트", "역할 · 기술", "성과"], [
		{"id": f"project-{p.id}", "cells": [_period(p.period_start, p.period_end, p.is_current), p.title,
		                                     " · ".join(x for x in (" / ".join(_lines(p.role, 2)), p.tech_stack) if x), " / ".join(_lines(p.results, 2))],
		 "desc": ([p.subtitle] if p.subtitle else []) + _lines(p.role, 3) + _lines(p.results, 3)} for p in Project.objects.all()], wide=1))
	out.append(_section("pub", "논문 · 발표", ["발표일", "제목", "게재처", "구분"], [
		{"id": f"pub-{p.id}", "cells": [_ym(p.date) or p.get_status_display(), p.title, p.venue,
		                                 pub_kind(p)],
		 "desc": [p.authors] if p.authors else []} for p in Publication.objects.all()], wide=1))
	out.append(_section("cert", "자격 · 어학", ["취득일", "자격 · 시험", "점수 · 등급", "발행처"], [
		{"id": f"cert-{c.id}", "cells": [_ym(c.acquired_date), c.name, c.score, c.issuer], "desc": []}
		for c in sorted(Certification.objects.all(), key=lambda c: (c.acquired_date is not None, c.acquired_date or date.min), reverse=True)]))   # 최근 것이 위로
	out.append(_section("award", "수상", ["수상일", "대회 · 행사", "수상 내용", "주최"], [
		{"id": f"award-{a.id}", "cells": [_ym(a.date), a.title, a.award_name, a.organizer], "desc": _lines(a.description, 2)} for a in Award.objects.all()]))
	out.append(_section("activity", "대외활동", ["기간", "활동", "기관", "역할"], [
		{"id": f"activity-{a.id}", "cells": [_period(a.start_date, a.end_date, a.is_current), a.title, a.organization_name, a.role],
		 "desc": _lines(a.description, 3)} for a in Activity.objects.all()]))
	out.append(_section("lead", "리더십", ["기간", "단체", "직책", "내용"], [
		{"id": f"lead-{x.id}", "cells": [_period(x.start_date, x.end_date, x.is_current), x.organization_name, x.position, " / ".join(_lines(x.description, 2))],
		 "desc": _lines(x.description, 3)} for x in Leadership.objects.all()], wide=3))
	out.append(_section("teach", "조교 · 강의", ["기간", "과목", "기관", "역할"], [
		{"id": f"teach-{t.id}", "cells": [_period(t.start_date, t.end_date, t.is_current) or " ".join(str(x) for x in (t.year, t.semester) if x),
		                                   t.course_name, t.institution, t.get_role_display()], "desc": _lines(t.description, 2)} for t in Teaching.objects.all()]))
	groups = {}
	for s in Skill.objects.all():
		groups.setdefault(s.get_category_display(), []).append(s.name + (f" ({s.note})" if s.note else ""))
	out.append(_section("skill", "보유 기술", ["", "분류", "기술"], [
		{"id": f"skill-{n}", "cells": ["", cat, ", ".join(names)], "desc": []} for n, (cat, names) in enumerate(groups.items())], wide=2))
	out.append({"key": "essay", "title": "자기소개서", "columns": [], "wide": 0, "essay": True, "items": [
		{"id": f"essay-{a.id}", "cells": ["", a.title], "desc": [], "text": a.text.strip(), "chars": len(a.text.strip())}
		for a in ResumeAnswer.objects.filter(group__in=("essay", "custom")).exclude(text="")]})
	return [s for s in out if s["items"]]


def person():
	info = BasicInfo.objects.first()
	prof = ResumeProfile.load()

	def contact(kind):
		row = Contact.objects.filter(contact_type=kind).first()
		return row.value.strip() if row else ""

	birth = ""
	if prof.birth_date:
		birth = f"{prof.birth_date:%Y.%m.%d} (만 {age_on(prof.birth_date)}세)"
	return {
		"name": info.korean_name if info else "", "hanja": prof.hanja_name, "english": info.english_name if info else "",
		"birth": birth, "phone": prof.phone or contact("phone"), "email": prof.email or contact("email"),
		"address": prof.address or contact("address"), "military": prof.military,
		"headline": info.headline if info else "", "affiliation": info.affiliation if info else "",
		"has_photo": bool(prof.photo), "profile": prof,
	}


def build(params):
	"""주소 값(QueryDict·dict) → 화면·Word 가 쓰는 한 벌. 고르는 칸을 그리려고 뺀 것도 on=False 로 같이 돌려줌."""
	get = params.get
	getlist = params.getlist if hasattr(params, "getlist") else (lambda k: params.get(k, []))
	template = get("t") if get("t") in dict(TEMPLATES) else "table"
	chosen = get("f") == "1"
	on_sections, on_items = set(getlist("s")), set(getlist("i"))
	sections = all_sections()
	for sec in sections:
		sec["on"] = sec["key"] in on_sections if chosen else not sec.get("essay")
		for item in sec["items"]:
			item["on"] = item["id"] in on_items if chosen else True
			item["rest"] = " · ".join(c for c in item["cells"][2:] if c)
		sec["shown"] = [it for it in sec["items"] if it["on"]] if sec["on"] else []
	who = person()
	who["photo"] = who["has_photo"] and (get("photo") == "1" if chosen else True)
	return {"template": template, "templates": TEMPLATES, "person": who, "sections": sections,
	        "shown": [s for s in sections if s["shown"]], "today": date.today()}
