"""이력서 만들기 (Profile › Resume › 이력서 만들기).

Studio 에 적어 둔 학력·연구·논문… 을 이력서 양식에 채워 보여 준다. PDF 는 브라우저 인쇄로, Word 는 python-docx 로 만든다.
관리자만 · no-store · noindex. 인적 사항(생년월일·주소·병역·증명사진)은 여기서만 쓰고, 사진은 private_media/ 에 둔다.
"""

from datetime import datetime
from io import BytesIO
from urllib.parse import quote
from uuid import uuid4

from django.contrib import messages
from django.core.files.base import ContentFile
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_POST
from PIL import Image, ImageOps

from studio import resume_build
from studio.models import ResumeProfile

from .resume import private_view

PHOTO_MAX_BYTES = 10 * 1024 * 1024
PHOTO_MAX_SIDE = 1200


@require_GET
@private_view
def resume_builder(request):
	doc = resume_build.build(request.GET)
	return render(request, "studio/resume_builder.html", {"doc": doc, "query": request.GET.urlencode()})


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
	added = False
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
			added = True
	prof.save()
	messages.success(request, "인적 사항을 저장했어요.")
	back = post.get("back") or ""
	if added and "f=1" in back.split("&") and "photo=1" not in back.split("&"):
		back += "&photo=1"   # 사진이 없을 때 고른 상태(사진 칸 꺼짐)로 돌아가면 방금 올린 사진이 안 보임
	return redirect("/studio/profile/resume/build/" + (f"?{back}" if back and "\n" not in back and "\r" not in back else ""))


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

def _docx(doc):
	from docx import Document
	from docx.enum.table import WD_TABLE_ALIGNMENT
	from docx.enum.text import WD_ALIGN_PARAGRAPH
	from docx.oxml import OxmlElement
	from docx.oxml.ns import qn
	from docx.shared import Mm, Pt, RGBColor

	FONT = "맑은 고딕"
	out = Document()
	sec = out.sections[0]
	sec.page_width, sec.page_height = Mm(210), Mm(297)
	sec.left_margin = sec.right_margin = Mm(16)
	sec.top_margin = sec.bottom_margin = Mm(15)
	normal = out.styles["Normal"]
	normal.font.name, normal.font.size = FONT, Pt(9.5)
	normal.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
	normal.paragraph_format.space_after = Pt(0)
	width = Mm(210 - 32)

	def run(par, text, bold=False, size=None, color=None):
		r = par.add_run(str(text or ""))
		r.bold = bold
		r.font.name = FONT
		r._element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
		if size:
			r.font.size = Pt(size)
		if color:
			r.font.color.rgb = RGBColor.from_string(color)
		return r

	def shade(cell, fill="F2F2F4"):
		shd = OxmlElement("w:shd")
		shd.set(qn("w:val"), "clear")
		shd.set(qn("w:color"), "auto")
		shd.set(qn("w:fill"), fill)
		cell._tc.get_or_add_tcPr().append(shd)

	def put(cell, text, head=False, center=False):
		par = cell.paragraphs[0]
		par.alignment = WD_ALIGN_PARAGRAPH.CENTER if (head or center) else WD_ALIGN_PARAGRAPH.LEFT
		run(par, text, bold=head, size=9)
		if head:
			shade(cell)

	def table(rows, cols, widths):
		t = out.add_table(rows=rows, cols=cols)
		t.style = "Table Grid"
		t.alignment = WD_TABLE_ALIGNMENT.CENTER
		t.autofit = False   # 칸 너비를 글 길이에 맞춰 바꾸지 않게 (w:tblLayout fixed)
		pr = t._tbl.tblPr
		tw = pr.find(qn("w:tblW"))
		if tw is None:
			tw = OxmlElement("w:tblW")
			pr.append(tw)
		tw.set(qn("w:type"), "dxa")
		tw.set(qn("w:w"), str(int(sum(widths) / 635)))
		for row in t.rows:
			for cell, w in zip(row.cells, widths):
				cell.width = w
		return t

	def heading(text):
		par = out.add_paragraph()
		par.paragraph_format.space_before, par.paragraph_format.space_after = Pt(10), Pt(3)
		run(par, text, bold=True, size=11)

	who, free = doc["person"], doc["template"] == "free"
	photo = None
	if who["photo"]:
		try:
			with who["profile"].photo.open("rb") as fh:
				photo = BytesIO(fh.read())
		except (FileNotFoundError, ValueError):
			photo = None
	facts = [(k, v) for k, v in (("생년월일", who["birth"]), ("휴대폰", who["phone"]), ("이메일", who["email"]), ("주소", who["address"]), ("병역", who["military"])) if v]

	if free:
		par = out.add_paragraph()
		run(par, who["name"], bold=True, size=20)
		if who["english"]:
			run(par, f"  {who['english']}", size=11, color="6E6E73")
		if who["headline"]:
			run(out.add_paragraph(), who["headline"], size=10, color="3A3A3C")
		if facts:
			run(out.add_paragraph(), "  |  ".join(f"{k} {v}" for k, v in facts), size=9, color="3A3A3C")
		if photo:
			out.add_picture(photo, width=Mm(28))
			out.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.RIGHT
	else:
		par = out.add_paragraph()
		par.alignment = WD_ALIGN_PARAGRAPH.CENTER
		par.paragraph_format.space_after = Pt(8)
		run(par, "이 력 서", bold=True, size=18)
		label, value, pic = Mm(22), Mm(52), Mm(30)
		widths = [label, value, label, value] + ([pic] if photo else [])
		if not photo:
			widths = [label, Mm(67), label, Mm(67)]
		name_ko = who["name"]
		rows = [("성명", name_ko, "한자", who["hanja"]), ("영문", who["english"], "생년월일", who["birth"]),
		        ("휴대폰", who["phone"], "이메일", who["email"]), ("병역", who["military"], "소속", who["affiliation"])]
		t = table(len(rows) + 1, len(widths), widths)
		for r, (a, b, c, d) in enumerate(rows):
			for cidx, (text, head) in enumerate(((a, True), (b, False), (c, True), (d, False))):
				put(t.cell(r, cidx), text, head=head)
		last = len(rows)
		put(t.cell(last, 0), "주소", head=True)
		put(t.cell(last, 1).merge(t.cell(last, 3)), who["address"])
		if photo:
			pcell = t.cell(0, 4).merge(t.cell(last, 4))
			pcell.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
			pcell.paragraphs[0].add_run().add_picture(photo, width=Mm(26))

	for section in doc["shown"]:
		if section.get("essay"):
			for item in section["shown"]:
				heading(item["cells"][1])
				for chunk in item["text"].splitlines():
					par = out.add_paragraph()
					par.paragraph_format.line_spacing = 1.5
					run(par, chunk, size=10)
			continue
		heading(section["title"])
		items = section["shown"]
		if free:
			for item in items:
				cells = item["cells"]
				par = out.add_paragraph()
				par.paragraph_format.space_before = Pt(3)
				run(par, cells[1], bold=True, size=10)
				rest = "  ·  ".join(c for c in cells[2:] if c)
				if rest:
					run(par, f"   {rest}", size=9, color="3A3A3C")
				if cells[0]:
					run(par, f"   {cells[0]}", size=8.5, color="8E8E93")
				for line in item["desc"]:
					bullet = out.add_paragraph()
					bullet.paragraph_format.left_indent = Mm(4)
					run(bullet, f"· {line}", size=9, color="3A3A3C")
			continue
		cols = [c for c in section["columns"]]
		skip_first = not cols[0]
		cols = cols[1:] if skip_first else cols
		n = len(cols)
		first = Mm(26)
		others = (width - first) / (n - 1) if n > 1 else width
		widths = ([first] + [others] * (n - 1)) if not skip_first else [Mm(34)] + [(width - Mm(34)) / max(1, n - 1)] * (n - 1)
		t = table(len(items) + 1, n, widths)
		for cidx, name in enumerate(cols):
			put(t.cell(0, cidx), name, head=True)
		for r, item in enumerate(items, start=1):
			cells = item["cells"][1:] if skip_first else item["cells"]
			for cidx, text in enumerate(cells[:n]):
				put(t.cell(r, cidx), text, center=(cidx == 0))

	par = out.add_paragraph()
	par.paragraph_format.space_before = Pt(14)
	par.alignment = WD_ALIGN_PARAGRAPH.CENTER
	if not free:
		run(par, f"위 내용은 사실과 다름없음을 확인합니다.   {doc['today']:%Y년 %m월 %d일}   {who['name']}", size=9.5)
	buf = BytesIO()
	out.save(buf)
	return buf.getvalue()


@require_GET
@private_view
def resume_docx(request):
	doc = resume_build.build(request.GET)
	try:
		data = _docx(doc)
	except ImportError:
		messages.error(request, "서버에 python-docx 가 없어 Word 파일을 만들지 못했어요. (pip install -r requirements.txt)")
		return redirect("/studio/profile/resume/build/")
	name = f"이력서_{doc['person']['name'] or 'resume'}_{doc['today']:%Y%m%d}.docx"
	response = HttpResponse(data, content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
	response["Content-Disposition"] = f"attachment; filename=\"resume.docx\"; filename*=UTF-8''{quote(name)}"
	return response
