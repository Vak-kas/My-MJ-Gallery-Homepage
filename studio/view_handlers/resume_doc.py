"""이력서 만들기 (Profile › Resume › 이력서 만들기) — 이력서 편집기.

Studio 에 적어 둔 학력·연구·논문… 으로 이력서 문서(ResumeDoc)를 만들고, 문서는 화면에서 직접 고친다(글·표·열 너비·정렬·쪽 나눔).
문서는 원본과 따로 저장돼서 고쳐도 Studio 의 내용은 바뀌지 않는다. PDF 는 브라우저 인쇄로, Word 는 python-docx 로 같은 문서를 만든다.
관리자만 · no-store · noindex. 인적 사항(생년월일·주소·병역·증명사진)은 여기서만 쓰고, 사진은 private_media/ 에 둔다.
"""

import json
from datetime import date, datetime
from io import BytesIO
from urllib.parse import quote
from uuid import uuid4

from django.contrib import messages
from django.core.files.base import ContentFile
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from PIL import Image, ImageOps

from studio import resume_build
from studio.models import ResumeDoc, ResumeProfile

from .resume import private_view

PHOTO_MAX_BYTES = 10 * 1024 * 1024
PHOTO_MAX_SIDE = 1200
MAX_DOCS = 40


def _editor(doc):
	return redirect("studio:resume_editor", doc_id=doc.id)


def _name(request, default):
	return (request.POST.get("name") or "").strip()[:80] or default


def _today():
	today = date.today()
	return f"{today.year}년 {today.month}월 {today.day}일"


def _saved(doc):
	return timezone.localtime(doc.updated_at).strftime("%m.%d %H:%M")


@require_GET
@private_view
def resume_builder(request):
	"""마지막에 고친 문서로. 하나도 없으면 Studio 내용으로 '전체 이력서' 를 만들어 줌."""
	doc = ResumeDoc.objects.first() or ResumeDoc.objects.create(name="전체 이력서", data=resume_build.fresh_doc())
	return _editor(doc)


@require_GET
@private_view
def resume_editor(request, doc_id):
	doc = get_object_or_404(ResumeDoc, id=doc_id)
	try:
		data = resume_build.normalize(doc.data)
	except ValueError:
		data = resume_build.fresh_doc()
	prof = ResumeProfile.load()
	return render(request, "studio/resume_builder.html", {
		"doc": doc, "docs": ResumeDoc.objects.all(), "profile": prof,
		"boot": {"id": doc.id, "name": doc.name, "data": data, "has_photo": bool(prof.photo), "today": _today(), "saved": _saved(doc), "defaults": resume_build.STYLE},
	})


def _body(request):
	if len(request.body) > resume_build.MAX_BYTES:
		raise ValueError("문서가 너무 커요.")
	try:
		body = json.loads(request.body or b"{}")
	except ValueError:
		raise ValueError("보낸 내용을 읽지 못했어요.")
	if not isinstance(body, dict):
		raise ValueError("보낸 내용을 읽지 못했어요.")
	return body


@require_POST
@private_view
def resume_doc_save(request, doc_id):
	"""화면에서 고친 문서를 저장 (저절로 저장). 이름도 같이."""
	doc = get_object_or_404(ResumeDoc, id=doc_id)
	try:
		body = _body(request)
		doc.data = resume_build.normalize(body.get("data"))
	except ValueError as exc:
		return JsonResponse({"ok": False, "error": str(exc)}, status=400)
	name = body.get("name")
	if isinstance(name, str) and name.strip():
		doc.name = name.strip()[:80]
	doc.save()
	return JsonResponse({"ok": True, "name": doc.name, "saved": _saved(doc)})


@require_POST
@private_view
def resume_doc_sync(request, doc_id):
	"""Studio 의 지금 내용을 다시 들여옴 — 내가 고친 칸은 그대로. 화면의 문서를 받아 합친 것을 저장하고 돌려줌."""
	doc = get_object_or_404(ResumeDoc, id=doc_id)
	try:
		data, report = resume_build.sync_doc(_body(request).get("data"))
	except ValueError as exc:
		return JsonResponse({"ok": False, "error": str(exc)}, status=400)
	doc.data = data
	doc.save()
	return JsonResponse({"ok": True, "data": data, **report, "saved": _saved(doc)})


@require_POST
@private_view
def resume_doc_create(request):
	if ResumeDoc.objects.count() >= MAX_DOCS:
		messages.error(request, f"이력서는 {MAX_DOCS}개까지 만들 수 있어요.")
		return redirect("studio:resume_builder")
	return _editor(ResumeDoc.objects.create(name=_name(request, "새 이력서"), data=resume_build.fresh_doc()))


@require_POST
@private_view
def resume_doc_duplicate(request, doc_id):
	doc = get_object_or_404(ResumeDoc, id=doc_id)
	if ResumeDoc.objects.count() >= MAX_DOCS:
		messages.error(request, f"이력서는 {MAX_DOCS}개까지 만들 수 있어요.")
		return _editor(doc)
	return _editor(ResumeDoc.objects.create(name=_name(request, f"{doc.name} 사본"[:80]), data=doc.data))


@require_POST
@private_view
def resume_doc_reset(request, doc_id):
	"""이 문서를 Studio 의 지금 내용으로 처음부터 다시 만듦 (고친 것은 사라짐)."""
	doc = get_object_or_404(ResumeDoc, id=doc_id)
	doc.data = resume_build.fresh_doc()
	doc.save()
	messages.success(request, "Studio 내용으로 다시 만들었어요.")
	return _editor(doc)


@require_POST
@private_view
def resume_doc_delete(request, doc_id):
	get_object_or_404(ResumeDoc, id=doc_id).delete()
	messages.success(request, "이력서를 지웠어요.")
	return redirect("studio:resume_builder")


def _photo_file(upload):
	"""올린 사진을 다시 그려 저장할 내용으로 (JPEG, 이름은 uuid). 그림이 아니면 None."""
	try:
		img = Image.open(upload)
		img.verify()
		upload.seek(0)
		img = ImageOps.exif_transpose(Image.open(upload))
		img.thumbnail((PHOTO_MAX_SIDE, PHOTO_MAX_SIDE))
		buf = BytesIO()
		img.convert("RGB").save(buf, format="JPEG", quality=90)
		return ContentFile(buf.getvalue(), name=f"{uuid4().hex}.jpg")
	except Exception:
		return None


@require_POST
@private_view
def resume_profile_save(request):
	"""원본 인적 사항(이력서에만 쓰는 것) 저장. 문서에는 '다시 불러오기' 를 눌러야 들어감."""
	prof = ResumeProfile.load()
	post = request.POST
	prof.hanja_name = (post.get("hanja_name") or "").strip()[:30]
	prof.phone = (post.get("phone") or "").strip()[:40]
	prof.email = (post.get("email") or "").strip()[:120]
	prof.address = (post.get("address") or "").strip()[:200]
	prof.military = (post.get("military") or "").strip()[:120]
	birth = (post.get("birth_date") or "").strip()
	try:
		prof.birth_date = datetime.strptime(birth, "%Y-%m-%d").date() if birth else None
	except ValueError:
		messages.error(request, "생년월일은 2000-01-31 처럼 적어 주세요.")
	upload = request.FILES.get("photo")
	if post.get("photo_clear") == "on" and prof.photo:
		prof.photo.delete(save=False)
		prof.photo = None
	if upload:
		content = _photo_file(upload) if upload.size <= PHOTO_MAX_BYTES else None
		if content is None:
			messages.error(request, "증명사진은 10MB 이하 그림 파일로 올려 주세요.")
		else:
			if prof.photo:
				prof.photo.delete(save=False)
			prof.photo = content
	prof.save()
	messages.success(request, "인적 사항을 저장했어요. 글자는 '🔄 Studio 내용 다시 불러오기' 를 누르면 이력서에 들어가요.")
	back = post.get("back") or ""
	doc = ResumeDoc.objects.filter(id=int(back)).first() if back.isdigit() else None
	return _editor(doc) if doc else redirect("studio:resume_builder")


@require_GET
@private_view
def resume_photo(request):
	prof = ResumeProfile.load()
	if not prof.photo:
		raise Http404
	try:
		return FileResponse(prof.photo.open("rb"), content_type="image/jpeg")
	except (FileNotFoundError, ValueError):
		raise Http404


# ── Word (.docx) ──

def grid(section):
	"""보이는 행만 추려 합친 칸을 정리: [(row, [(col, cell, cs, rs) …])] — 다른 칸에 덮인 칸은 빠짐. 화면(JS)과 같은 규칙."""
	rows = [r for r in section["rows"] if r["on"]]
	n = len(section["cols"])
	covered, out = set(), []
	for ri, row in enumerate(rows):
		cells = []
		for ci in range(n):
			if (ri, ci) in covered:
				continue
			cell = row["cells"][ci]
			cs = 1
			while cs < cell["cs"] and ci + cs < n and (ri, ci + cs) not in covered:
				cs += 1
			rs = max(1, min(cell["rs"], len(rows) - ri))
			for dr in range(rs):
				for dc in range(cs):
					if dr or dc:
						covered.add((ri + dr, ci + dc))
			cells.append((ci, cell, cs, rs))
		out.append((row, cells))
	return out


def pairs(section):
	"""인적 사항 표 → [(이름표, 값)] (자유 양식 머리 부분에 씀). 화면(JS)과 같은 규칙."""
	found = []
	for row in section["rows"]:
		if not row["on"]:
			continue
		label = None
		for cell in row["cells"]:
			if cell["h"]:
				label = cell["t"]
			elif label is not None:
				found.append((label, cell["t"]))
				label = None
	return found


def _docx(data, photo=None, today=""):
	from docx import Document
	from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_ROW_HEIGHT_RULE, WD_TABLE_ALIGNMENT
	from docx.enum.text import WD_ALIGN_PARAGRAPH
	from docx.oxml import OxmlElement
	from docx.oxml.ns import qn
	from docx.shared import Mm, Pt, RGBColor

	st = data["style"]
	latin, korean = resume_build.FONTS[st["font"]]
	H = {"left": WD_ALIGN_PARAGRAPH.LEFT, "center": WD_ALIGN_PARAGRAPH.CENTER, "right": WD_ALIGN_PARAGRAPH.RIGHT}
	V = {"top": WD_CELL_VERTICAL_ALIGNMENT.TOP, "middle": WD_CELL_VERTICAL_ALIGNMENT.CENTER, "bottom": WD_CELL_VERTICAL_ALIGNMENT.BOTTOM}
	free = data["template"] == "free"
	out = Document()
	page = out.sections[0]
	page.page_width, page.page_height = Mm(210), Mm(297)
	page.top_margin, page.bottom_margin, page.left_margin, page.right_margin = Mm(st["mt"]), Mm(st["mb"]), Mm(st["ml"]), Mm(st["mr"])
	content_mm = 210 - st["ml"] - st["mr"]
	normal = out.styles["Normal"]
	normal.font.name, normal.font.size = latin, Pt(st["size"])
	normal.element.rPr.rFonts.set(qn("w:eastAsia"), korean)
	normal.paragraph_format.space_after = Pt(0)
	normal.paragraph_format.line_spacing = st["lh"]

	def el(tag, **attrs):
		node = OxmlElement(tag)
		for key, value in attrs.items():
			node.set(qn(f"w:{key}"), str(value))
		return node

	def write(par, text, bold=False, size=None, color=None):
		"""여러 줄 글을 한 문단에 (줄바꿈은 줄 나눔으로)."""
		for n, line in enumerate(str(text or "").split("\n")):
			run = par.add_run()
			if n:
				run.add_break()
			run.add_text(line)
			run.bold = bold
			run.font.name = latin
			run._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), korean)
			if size:
				run.font.size = Pt(size)
			if color:
				run.font.color.rgb = RGBColor.from_string(color)

	def heading(text, brk=False):
		par = out.add_paragraph()
		par.paragraph_format.space_before, par.paragraph_format.space_after = Mm(st["gap"]), Pt(3)
		par.paragraph_format.keep_with_next = True
		par.paragraph_format.page_break_before = brk
		write(par, text, bold=True, size=st["h2"])

	def table(section, with_photo=False):
		rows = grid(section)
		if not rows:
			return
		cols = section["cols"]
		total = sum(c["w"] for c in cols) or 1
		table_mm = content_mm * section["tw"] / 100
		photo_mm = st["photo_w"] + 2 if with_photo else 0
		widths = [Mm((table_mm - photo_mm) * c["w"] / total) for c in cols] + ([Mm(photo_mm)] if with_photo else [])
		head = 1 if section["head"] else 0
		t = out.add_table(rows=len(rows) + head, cols=len(widths))
		t.style = "Table Grid"
		t.alignment = WD_TABLE_ALIGNMENT.CENTER
		t.autofit = False
		pr = t._tbl.tblPr
		for tag in ("w:tblW", "w:tblBorders", "w:tblCellMar"):
			old = pr.find(qn(tag))
			if old is not None:
				pr.remove(old)
		pr.append(el("w:tblW", type="dxa", w=int(sum(widths) / 635)))
		borders = el("w:tblBorders")
		for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
			borders.append(el(f"w:{side}", val="single" if st["bw"] else "nil", sz=max(2, round(st["bw"] * 8)), space=0, color=st["bc"][1:].upper()))
		pr.append(borders)
		margins = el("w:tblCellMar")
		for side in ("top", "left", "bottom", "right"):
			margins.append(el(f"w:{side}", w=round(st["pad"] * 56.7), type="dxa"))
		pr.append(margins)
		for row in t.rows:
			for cell, width in zip(row.cells, widths):
				cell.width = width
			row._tr.get_or_add_trPr().append(el("w:cantSplit"))   # 한 행이 쪽 사이에서 잘리지 않게

		def fill(cell, text, head_style, align, valign, bold=False, size=None):
			par = cell.paragraphs[0]
			par.alignment = H.get(align, WD_ALIGN_PARAGRAPH.LEFT)
			cell.vertical_alignment = V.get(valign, WD_CELL_VERTICAL_ALIGNMENT.CENTER)
			write(par, text, bold=bold or (head_style and st["hbold"]), size=size or (st["hsize"] if head_style else None))
			if head_style:
				cell._tc.get_or_add_tcPr().append(el("w:shd", val="clear", color="auto", fill=st["hbg"][1:].upper()))

		if head:
			if st["repeat"]:
				t.rows[0]._tr.get_or_add_trPr().append(el("w:tblHeader"))   # 다음 쪽에서 머리글 반복
			for ci, col in enumerate(cols):
				fill(t.cell(0, ci), col["label"], True, "center", "middle")
		for ri, (row, cells) in enumerate(rows, start=head):
			height = row["h"] or st["row_h"]
			if height:
				t.rows[ri].height, t.rows[ri].height_rule = Mm(height), WD_ROW_HEIGHT_RULE.AT_LEAST
			for ci, cell, cs, rs in cells:
				target = t.cell(ri, ci)
				if cs > 1 or rs > 1:
					target = target.merge(t.cell(ri + rs - 1, ci + cs - 1))
				col = cols[ci]
				fill(target, cell["t"], bool(cell["h"]), cell["a"] or col["a"] or ("center" if cell["h"] else "left"), cell["v"] or col["v"] or "middle",
				     bold=bool(cell["b"]), size=cell["s"] or None)
		if with_photo:
			box = t.cell(head, len(cols)).merge(t.cell(len(rows) + head - 1, len(cols)))
			box.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
			box.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
			box.paragraphs[0].add_run().add_picture(BytesIO(photo), width=Mm(st["photo_w"] - 2))

	if st["title_on"] and st["title"] and not free:
		par = out.add_paragraph()
		par.alignment = H[st["title_align"]]
		par.paragraph_format.space_after = Mm(4)
		write(par, st["title"], bold=True, size=st["title_size"])

	first = True
	for section in data["sections"]:
		if not section["on"]:
			continue
		brk = section["brk"] and not first
		if section["kind"] == "text":
			if not section["text"]:
				continue
			heading(section["title"], brk)
			for chunk in section["text"]:
				par = out.add_paragraph()
				par.paragraph_format.space_after = Pt(st["para"])
				par.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
				write(par, chunk)
		elif not any(r["on"] for r in section["rows"]):
			continue
		elif section["kind"] == "info" and free:
			found = pairs(section)
			par = out.add_paragraph()
			par.paragraph_format.page_break_before = brk
			write(par, found[0][1] if found else "", bold=True, size=st["title_size"])
			rest = [f"{k} {v}" for k, v in found[1:] if v]
			if rest:
				write(out.add_paragraph(), "  |  ".join(rest), size=st["size"] - 0.5, color="3A3A3C")
			if photo and st["photo"]:
				out.add_picture(BytesIO(photo), width=Mm(st["photo_w"]))
		elif section["kind"] == "info":
			if brk:
				out.add_paragraph().paragraph_format.page_break_before = True
			table(section, with_photo=bool(photo and st["photo"]))
		elif free:
			heading(section["title"], brk)
			lead = 1 if section["when"] else 0
			for row in section["rows"]:
				if not row["on"]:
					continue
				texts = [c["t"] for c in row["cells"]]
				par = out.add_paragraph()
				par.paragraph_format.space_before = Pt(3)
				par.paragraph_format.keep_with_next = bool(row["desc"])
				write(par, texts[lead] if len(texts) > lead else "", bold=True, size=st["size"] + 0.5)
				rest = "  ·  ".join(x for x in texts[lead + 1:] if x)
				if rest:
					write(par, f"   {rest}", color="3A3A3C")
				if lead and texts[0]:
					write(par, f"   {texts[0]}", size=st["size"] - 1, color="8E8E93")
				for line in row["desc"]:
					bullet = out.add_paragraph()
					bullet.paragraph_format.left_indent = Mm(4)
					write(bullet, f"· {line}", color="3A3A3C")
		else:
			heading(section["title"], brk)
			table(section)
		first = False

	if st["sign"] and st["sign_text"].strip():
		par = out.add_paragraph()
		par.paragraph_format.space_before = Mm(8)
		par.paragraph_format.keep_together = True
		par.alignment = WD_ALIGN_PARAGRAPH.CENTER
		write(par, st["sign_text"].replace("{날짜}", today).replace("{이름}", data.get("name") or ""))
	if st["page_no"]:
		par = page.footer.paragraphs[0]
		par.alignment = WD_ALIGN_PARAGRAPH.CENTER
		field = el("w:fldSimple", instr="PAGE")
		field.append(el("w:r"))
		par._p.append(field)
	buf = BytesIO()
	out.save(buf)
	return buf.getvalue()


@require_GET
@private_view
def resume_docx(request, doc_id):
	doc = get_object_or_404(ResumeDoc, id=doc_id)
	prof, photo = ResumeProfile.load(), None
	if prof.photo:
		try:
			with prof.photo.open("rb") as fh:
				photo = fh.read()
		except (FileNotFoundError, ValueError):
			photo = None
	try:
		data = resume_build.normalize(doc.data)
		body = _docx(data, photo=photo, today=_today())
	except ImportError:
		messages.error(request, "서버에 python-docx 가 없어 Word 파일을 만들지 못했어요. (pip install -r requirements.txt)")
		return _editor(doc)
	except ValueError:
		messages.error(request, "문서를 읽지 못했어요.")
		return _editor(doc)
	name = f"{data['file'] or doc.name}.docx"
	response = HttpResponse(body, content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
	response["Content-Disposition"] = f"attachment; filename=\"resume.docx\"; filename*=UTF-8''{quote(name)}"
	return response
