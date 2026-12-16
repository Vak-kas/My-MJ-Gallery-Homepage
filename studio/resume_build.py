"""이력서 만들기 — Studio 에 적어 둔 것을 이력서 문서(ResumeDoc)로 만들고, 문서는 따로 고쳐 쓴다.

- all_sections()·person(): Studio 의 원본을 읽음 (숨김 포함 — 이력서는 나만 봄)
- fresh_doc(): 원본으로 새 문서(JSON)를 만듦. 문서는 원본과 따로 저장되고, 문서를 고쳐도 원본은 바뀌지 않음
- sync_doc(): 원본이 바뀐 것을 문서에 다시 들여옴 — 내가 고친 칸(처음 들여온 값 base 와 다른 칸)은 건드리지 않음
- normalize(): 브라우저가 보낸 문서를 정해진 모양으로 다시 지음 (모르는 값·너무 큰 값은 버림)

문서 모양 (화면 static/studio/resume_editor.js 와 Word 가 같이 씀):
  {v, template: table|free, file, style: {...}, sections: [
     {id, kind: info|table|text, src, title, base_title, on, brk, head, when, tw, cols: [{label, base, k, w, a, v}],
      rows: [{id, src, on, h, cells: [{t, a, v, b, s, h, cs, rs}], base: [...], desc: [...], base_desc: [...]}], text: [...]}]}
  k = 원본의 몇 번째 칸인지(내가 더한 열은 None), a·v = 가로·세로 정렬, cs·rs = 합친 칸 수
"""

from datetime import date

from .models import (Activity, Award, BasicInfo, Certification, Contact, Education, Internship, Leadership, Project, Publication, Research,
                     ResumeAnswer, ResumeProfile, Skill, Teaching)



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


STYLE = {
	"mt": 15, "mr": 16, "mb": 15, "ml": 16, "font": "gothic", "size": 9.5, "lh": 1.45, "para": 2, "gap": 6,
	"title": "이 력 서", "title_on": True, "title_size": 20, "title_align": "center", "h2": 11,
	"page_no": False, "photo": True, "photo_w": 30, "sign": True, "sign_text": "위 내용은 사실과 다름없음을 확인합니다.\n\n{날짜}   {이름}",
	"pad": 1.5, "bw": 0.5, "bc": "#555555", "hbg": "#f2f2f4", "hsize": 9.5, "hbold": True, "row_h": 0, "repeat": True,
}
FONTS = {"gothic": ("맑은 고딕", "맑은 고딕"), "batang": ("바탕", "바탕"), "arial": ("Arial", "맑은 고딕"), "times": ("Times New Roman", "바탕")}   # (영문, 한글)
ALIGN, VALIGN = ("", "left", "center", "right"), ("", "top", "middle", "bottom")
MAX_BYTES, MAX_SECTIONS, MAX_ROWS, MAX_COLS, MAX_TEXT = 900_000, 60, 300, 12, 6000


def _cell(text, head=False, cs=1):
	return {"t": text or "", "a": "", "v": "", "b": 0, "s": 0, "h": 1 if head else 0, "cs": cs, "rs": 1}


def _row(src, texts, desc=(), heads=(), spans=None):
	cells = [_cell(t, head=i in heads, cs=(spans or {}).get(i, 1)) for i, t in enumerate(texts)]
	return {"id": src, "src": src, "on": True, "h": 0, "cells": cells, "base": [c["t"] for c in cells], "desc": list(desc), "base_desc": list(desc)}


def fresh_doc():
	"""Studio 의 지금 내용으로 만든 새 문서."""
	who = person()
	info_rows = [
		_row("info-0", ["성명", who["name"], "한자", who["hanja"]], heads=(0, 2)),
		_row("info-1", ["영문", who["english"], "생년월일", who["birth"]], heads=(0, 2)),
		_row("info-2", ["휴대폰", who["phone"], "이메일", who["email"]], heads=(0, 2)),
		_row("info-3", ["병역", who["military"], "소속", who["affiliation"]], heads=(0, 2)),
		_row("info-4", ["주소", who["address"], "", ""], heads=(0,), spans={1: 3}),
	]
	sections = [{"id": "info", "kind": "info", "src": "info", "title": "인적 사항", "base_title": "인적 사항", "on": True, "brk": False, "head": False, "when": False, "tw": 100,
	             "cols": [{"label": "", "base": "", "k": i, "w": w, "a": "left" if i % 2 else "center", "v": ""} for i, w in enumerate((13, 37, 13, 37))],
	             "rows": info_rows, "text": []}]
	for sec in all_sections():
		if sec.get("essay"):
			for item in sec["items"]:
				sections.append({"id": item["id"], "kind": "text", "src": item["id"], "title": item["cells"][1], "base_title": item["cells"][1], "on": False, "brk": False,
				                 "head": False, "when": False, "tw": 100, "cols": [], "rows": [], "text": [ln for ln in item["text"].splitlines() if ln.strip()],
				                 "base_text": [ln for ln in item["text"].splitlines() if ln.strip()]})
			continue
		labels = sec["columns"]
		skip = 0 if labels[0] else 1   # 보유 기술은 기간 칸이 없음
		labels = labels[skip:]
		wide = max(0, sec["wide"] - skip)
		widths = [19 if (i == 0 and not skip) else (34 if i == wide else 20) for i in range(len(labels))]
		cols = [{"label": lb, "base": lb, "k": i, "w": widths[i], "a": "left" if i == wide else "center", "v": ""} for i, lb in enumerate(labels)]
		rows = [_row(it["id"], it["cells"][skip:], it["desc"]) for it in sec["items"]]
		sections.append({"id": sec["key"], "kind": "table", "src": sec["key"], "title": sec["title"], "base_title": sec["title"], "on": True, "brk": False, "head": True,
		                 "when": not skip, "tw": 100, "cols": cols, "rows": rows, "text": []})
	return {"v": 2, "template": "table", "file": f"이력서_{who['name']}" if who["name"] else "이력서", "name": who["name"], "style": dict(STYLE), "sections": sections}


def _num(value, lo, hi, default):
	try:
		value = float(value)
	except (TypeError, ValueError):
		return default
	if value != value:   # NaN
		return default
	value = min(hi, max(lo, value))
	return int(value) if value == int(value) else round(value, 2)


def _text(value, limit=MAX_TEXT):
	return value[:limit] if isinstance(value, str) else ""


def _color(value, default):
	value = _text(value, 7)
	return value.lower() if len(value) == 7 and value[0] == "#" and all(c in "0123456789abcdefABCDEF" for c in value[1:]) else default


def _pick(value, choices):
	return value if value in choices else choices[0]


def normalize(data):
	"""브라우저가 보낸 문서를 정해진 모양으로 다시 지음. 모양이 아니면 ValueError."""
	if not isinstance(data, dict) or not isinstance(data.get("sections"), list):
		raise ValueError("문서 모양이 아니에요.")
	st, base = data.get("style") if isinstance(data.get("style"), dict) else {}, STYLE
	style = {
		"mt": _num(st.get("mt"), 5, 40, base["mt"]), "mr": _num(st.get("mr"), 5, 40, base["mr"]), "mb": _num(st.get("mb"), 5, 40, base["mb"]), "ml": _num(st.get("ml"), 5, 40, base["ml"]),
		"font": _pick(st.get("font"), tuple(FONTS)), "size": _num(st.get("size"), 6, 16, base["size"]), "lh": _num(st.get("lh"), 1, 2.5, base["lh"]),
		"para": _num(st.get("para"), 0, 20, base["para"]), "gap": _num(st.get("gap"), 0, 30, base["gap"]),
		"title": _text(st.get("title"), 80), "title_on": bool(st.get("title_on")), "title_size": _num(st.get("title_size"), 8, 40, base["title_size"]),
		"title_align": _pick(st.get("title_align"), ("center", "left", "right")), "h2": _num(st.get("h2"), 7, 24, base["h2"]),
		"page_no": bool(st.get("page_no")), "photo": bool(st.get("photo")), "photo_w": _num(st.get("photo_w"), 15, 60, base["photo_w"]),
		"sign": bool(st.get("sign")), "sign_text": _text(st.get("sign_text"), 600),
		"pad": _num(st.get("pad"), 0, 8, base["pad"]), "bw": _num(st.get("bw"), 0, 4, base["bw"]), "bc": _color(st.get("bc"), base["bc"]), "hbg": _color(st.get("hbg"), base["hbg"]),
		"hsize": _num(st.get("hsize"), 6, 16, base["hsize"]), "hbold": bool(st.get("hbold")), "row_h": _num(st.get("row_h"), 0, 60, 0), "repeat": bool(st.get("repeat")),
	}
	sections, seen = [], set()

	def uid(value, prefix):
		value = _text(value, 40) or prefix
		while value in seen:
			value += "x"
		seen.add(value)
		return value

	def lines(value, count=60):
		return [_text(x) for x in value if isinstance(x, str)][:count] if isinstance(value, list) else []

	for sec in data["sections"][:MAX_SECTIONS]:
		if not isinstance(sec, dict):
			continue
		cols = [{"label": _text(c.get("label"), 200), "base": _text(c.get("base"), 200), "k": c.get("k") if isinstance(c.get("k"), int) and not isinstance(c.get("k"), bool) else None,
		         "w": _num(c.get("w"), 1, 1000, 20), "a": _pick(c.get("a"), ALIGN), "v": _pick(c.get("v"), VALIGN)}
		        for c in (sec.get("cols") if isinstance(sec.get("cols"), list) else [])[:MAX_COLS] if isinstance(c, dict)]
		rows = []
		for row in (sec.get("rows") if isinstance(sec.get("rows"), list) else [])[:MAX_ROWS]:
			if not isinstance(row, dict):
				continue
			cells = [{"t": _text(c.get("t")), "a": _pick(c.get("a"), ALIGN), "v": _pick(c.get("v"), VALIGN), "b": 1 if c.get("b") else 0, "s": _num(c.get("s"), 0, 30, 0),
			          "h": 1 if c.get("h") else 0, "cs": int(_num(c.get("cs"), 1, MAX_COLS, 1)), "rs": int(_num(c.get("rs"), 1, MAX_ROWS, 1))}
			         for c in (row.get("cells") if isinstance(row.get("cells"), list) else [])[:len(cols)] if isinstance(c, dict)]
			cells += [_cell("") for _ in range(len(cols) - len(cells))]
			rows.append({"id": uid(row.get("id"), "r"), "src": _text(row.get("src"), 40), "on": bool(row.get("on")), "h": _num(row.get("h"), 0, 80, 0), "cells": cells,
			             "base": [x if isinstance(x, str) else None for x in (row.get("base") if isinstance(row.get("base"), list) else [])][:len(cols)],
			             "desc": lines(row.get("desc"), 12), "base_desc": lines(row.get("base_desc"), 12)})
		sections.append({"id": uid(sec.get("id"), "s"), "kind": _pick(sec.get("kind"), ("table", "info", "text")), "src": _text(sec.get("src"), 40),
		                 "title": _text(sec.get("title"), 200), "base_title": _text(sec.get("base_title"), 200), "on": bool(sec.get("on")), "brk": bool(sec.get("brk")),
		                 "head": bool(sec.get("head")), "when": bool(sec.get("when")), "tw": _num(sec.get("tw"), 30, 100, 100), "cols": cols, "rows": rows,
		                 "text": lines(sec.get("text"), 200), "base_text": lines(sec.get("base_text"), 200)})
	return {"v": 2, "template": _pick(data.get("template"), ("table", "free")), "file": _text(data.get("file"), 80).replace("/", " ").replace("\\", " ").strip(),
	        "name": _text(data.get("name"), 60), "style": style, "sections": sections}


def sync_doc(data):
	"""원본(Studio)의 지금 내용을 문서에 다시 들여옴. 돌려주는 값: (문서, {"updated", "added"}).

	내가 고치지 않은 칸(base 와 같은 칸)만 새 값으로 바꾸고, 고친 칸은 그대로 둠. 원본에 새로 생긴 항목은 뺀 채(on=False)로 더함.
	"""
	doc, fresh = normalize(data), fresh_doc()
	by_src = {s["src"]: s for s in fresh["sections"]}
	updated = added = 0
	have = set()
	for sec in doc["sections"]:
		src = by_src.get(sec["src"]) if sec["src"] else None
		if src is None:
			continue
		have.add(sec["src"])
		if sec["title"] == sec["base_title"] and sec["title"] != src["title"]:
			sec["title"] = src["title"]
			updated += 1
		sec["base_title"] = src["title"]
		if sec["kind"] == "text":
			if sec["text"] == sec["base_text"] and sec["text"] != src["text"]:
				sec["text"] = list(src["text"])
				updated += 1
			sec["base_text"] = list(src["text"])
			continue
		for col in sec["cols"]:
			if col["k"] is None or col["k"] >= len(src["cols"]):
				continue
			new = src["cols"][col["k"]]["label"]
			if col["label"] == col["base"] and col["label"] != new:
				col["label"] = new
				updated += 1
			col["base"] = new
		rows = {r["src"]: r for r in src["rows"]}
		mine = set()
		for row in sec["rows"]:
			new = rows.get(row["src"]) if row["src"] else None
			if new is None:
				continue
			mine.add(row["src"])
			row["base"] += [None] * (len(sec["cols"]) - len(row["base"]))
			for j, col in enumerate(sec["cols"]):
				if col["k"] is None or col["k"] >= len(new["cells"]):
					continue
				value = new["cells"][col["k"]]["t"]
				if row["cells"][j]["t"] == row["base"][j] and row["cells"][j]["t"] != value:
					row["cells"][j]["t"] = value
					updated += 1
				row["base"][j] = value
			if row["desc"] == row["base_desc"] and row["desc"] != new["desc"]:
				row["desc"] = list(new["desc"])
			row["base_desc"] = list(new["desc"])
		for row in src["rows"]:
			if row["src"] in mine:
				continue
			cells = [dict(row["cells"][c["k"]]) if c["k"] is not None and c["k"] < len(row["cells"]) else _cell("") for c in sec["cols"]]
			sec["rows"].append({**row, "on": False, "cells": cells, "base": [c["t"] if col["k"] is not None else None for c, col in zip(cells, sec["cols"])]})
			added += 1
	for sec in fresh["sections"]:
		if sec["src"] not in have:
			doc["sections"].append({**sec, "on": False})
			added += 1
	return normalize(doc), {"updated": updated, "added": added}
