"""Profile › Resume: 문항별로 써 두는 이력서·자기소개서 + 파일 — 관리자만, 밖으로 안 나감."""

import os
import tempfile
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from studio.models import ResumeAnswer, ResumeFile
from studio.view_handlers import resume as views


class ResumeTestBase(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_superuser("admin", "a@example.com", "pw")
        self.member = User.objects.create_user("member", "m@example.com", "pw")
        self.staff = User.objects.create_user("staff", "s@example.com", "pw", is_staff=True)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.private = os.path.join(self.tmp.name, "private")
        self.media = os.path.join(self.tmp.name, "media")
        override = override_settings(PRIVATE_MEDIA_ROOT=self.private, MEDIA_ROOT=self.media)
        override.enable()
        self.addCleanup(override.disable)
        self.client.force_login(self.admin)

    def upload(self, name="이력서.pdf", data=b"%PDF-1.4 secret resume"):
        return self.client.post(reverse("studio:profile_resume"), {"file": SimpleUploadedFile(name, data), "title": "국문 이력서", "note": "A사 제출"})

    def save(self, **data):
        return self.client.post(reverse("studio:resume_answer_save"), data)


class AnswerTests(ResumeTestBase):
    def test_page_lists_common_questions_before_anything_is_written(self):
        page = self.client.get(reverse("studio:profile_resume")).content.decode()
        for text in ("이력서 항목", "자기소개서 문항", "면접 준비", "자기소개", "지원 동기", "성격의 장단점", "입사 후 포부", "학력 사항", "1분 자기소개 (면접)", "문항 추가", "📎 파일"):
            self.assertIn(text, page)
        for gone in ("관리자만 볼 수 있어요", "목표 직무와 할 일", "어울리는 직무 추천", "비공개 메모"):
            self.assertNotIn(gone, page)
        self.assertIn(f"/ {len(views.PRESETS)}", page)
        self.assertFalse(ResumeAnswer.objects.exists())   # 보기만 해서는 아무것도 안 생김
        keys = [p[0] for p in views.PRESETS]
        self.assertEqual(len(keys), len(set(keys)))

    def test_write_save_and_reload(self):
        res = self.save(key="self-intro", text="저는 무선통신을 연구합니다.", limit="700").json()
        self.assertEqual((res["ok"], res["chars"]), (True, 15))
        answer = ResumeAnswer.objects.get()
        self.assertEqual((answer.key, answer.group, answer.title, answer.limit, answer.id), ("self-intro", "essay", "자기소개", 700, res["id"]))
        self.save(key="self-intro", text="고쳐 쓴 글", limit="")   # 다시 저장하면 같은 줄을 고침
        answer.refresh_from_db()
        self.assertEqual((ResumeAnswer.objects.count(), answer.text, answer.limit), (1, "고쳐 쓴 글", None))
        page = self.client.get(reverse("studio:profile_resume")).content.decode()
        self.assertIn("고쳐 쓴 글</textarea>", page)
        self.assertIn('id="ra-written">1<', page)
        self.assertEqual(self.save(key="nope", text="x").status_code, 400)
        self.assertEqual(self.save(text="x").status_code, 400)
        self.assertEqual(self.client.get(reverse("studio:resume_answer_save")).status_code, 405)
        self.assertEqual(len(ResumeAnswer.objects.get().text), 6)
        self.save(key="motivation", text="가" * 30000)
        self.assertEqual(len(ResumeAnswer.objects.get(key="motivation").text), views.MAX_TEXT)

    def test_my_own_questions(self):
        self.client.post(reverse("studio:resume_answer_create"), {"title": "  최근 관심 있게 본 기술과 그 이유  ", "limit": "500"})
        self.client.post(reverse("studio:resume_answer_create"), {"title": " "})
        answer = ResumeAnswer.objects.get()
        self.assertEqual((answer.key, answer.group, answer.title, answer.limit), ("", "custom", "최근 관심 있게 본 기술과 그 이유", 500))
        self.save(id=str(answer.id), text="NTN 입니다", title="고친 문항", limit="99999")
        answer.refresh_from_db()
        self.assertEqual((answer.text, answer.title, answer.limit), ("NTN 입니다", "고친 문항", None))
        page = self.client.get(reverse("studio:profile_resume")).content.decode()
        self.assertIn("내가 만든 문항", page)
        self.assertIn('value="고친 문항"', page)
        self.save(key="growth", text="성장")
        self.client.post(reverse("studio:resume_answer_delete", args=[answer.id]))                                    # 내 문항은 통째로
        self.client.post(reverse("studio:resume_answer_delete", args=[ResumeAnswer.objects.get(key="growth").id]))   # 미리 있는 문항은 글만 비움
        self.assertFalse(ResumeAnswer.objects.exists())
        page = self.client.get(reverse("studio:profile_resume")).content.decode()
        self.assertIn("성장 과정", page)
        self.assertNotIn("고친 문항", page)


class FileTests(ResumeTestBase):
    def test_upload_download_delete(self):
        self.upload()
        item = ResumeFile.objects.get()
        self.assertEqual((item.title, item.original_name, item.note, item.size), ("국문 이력서", "이력서.pdf", "A사 제출", 22))
        self.assertTrue(item.file.path.startswith(self.private))   # 웹에서 바로 열리는 media/ 밖
        self.assertFalse(os.path.exists(self.media) and any(files for _, _, files in os.walk(self.media)))
        with self.assertRaises(ValueError):   # 공개 주소 자체가 없음
            item.file.url
        res = self.client.get(reverse("studio:resume_file_download", args=[item.id]))
        self.assertEqual(b"".join(res.streaming_content), b"%PDF-1.4 secret resume")
        self.assertIn("attachment", res["Content-Disposition"])
        path = item.file.path
        self.client.post(reverse("studio:resume_file_delete", args=[item.id]))
        self.assertFalse(ResumeFile.objects.exists())
        self.assertFalse(os.path.exists(path))

    def test_rejects_other_types_and_big_files(self):
        self.upload(name="run.exe")
        self.upload(name="page.html")
        with mock.patch("studio.view_handlers.resume.MAX_FILE_BYTES", 10):
            self.upload()
        self.assertFalse(ResumeFile.objects.exists())
        self.assertEqual(self.client.get(reverse("studio:resume_file_delete", args=[1])).status_code, 405)   # 지우기는 POST 만


class PrivacyTests(ResumeTestBase):
    def test_only_superuser_can_reach_anything_and_nothing_leaks(self):
        self.upload()
        self.save(key="self-intro", text="비밀자기소개-가나다")
        self.client.post(reverse("studio:resume_answer_create"), {"title": "비밀문항-라마바"})
        item, answer = ResumeFile.objects.get(), ResumeAnswer.objects.get(key="")
        gets = [reverse("studio:profile_resume"), reverse("studio:resume_file_download", args=[item.id])]
        for url in gets:
            res = self.client.get(url)
            self.assertEqual(res.status_code, 200)
            self.assertIn("no-store", res["Cache-Control"])
            self.assertIn("noindex", res["X-Robots-Tag"])
        posts = [reverse("studio:profile_resume"), reverse("studio:resume_answer_save"), reverse("studio:resume_answer_create"),
                 reverse("studio:resume_answer_delete", args=[answer.id]), reverse("studio:resume_file_delete", args=[item.id])]
        for user in (None, self.member, self.staff):   # 손님 · 회원 · 스태프(관리자 아님)
            self.client.logout()
            if user:
                self.client.force_login(user)
            for url in gets:
                res = self.client.get(url)
                self.assertEqual(res.status_code, 302, (user, url))
                self.assertIn("/login", res["Location"])
            for url in posts:
                res = self.client.post(url, {"key": "self-intro", "text": "덮어씀", "title": "x"})
                self.assertEqual(res.status_code, 302, (user, url))
                self.assertIn("/login", res["Location"])
        self.assertEqual((ResumeFile.objects.count(), ResumeAnswer.objects.count(), ResumeAnswer.objects.get(key="self-intro").text), (1, 2, "비밀자기소개-가나다"))
        self.client.logout()
        self.assertEqual(self.client.get(f"/media/{item.file.name}").status_code, 404)
        for path in ("/", "/sitemap.xml", "/robots.txt"):
            body = self.client.get(path).content.decode(errors="ignore")
            for secret in ("비밀자기소개-가나다", "비밀문항-라마바", "국문 이력서", "이력서.pdf"):
                self.assertNotIn(secret, body, path)


class ResumeEditorTests(TestCase):
    """이력서 편집기 — Studio 자료로 만든 문서를 따로 고쳐 쓰고, 화면·Word 로 내보냄."""

    def setUp(self):
        from datetime import date

        from studio.models import BasicInfo, Certification, Education, Publication

        self.admin = get_user_model().objects.create_superuser("root", "root@example.com", "pw-12345678")
        self.client.force_login(self.admin)
        BasicInfo.objects.create(korean_name="홍길동", english_name="Gildong Hong")
        self.edu = Education.objects.create(school_name="한국대학교", major="전자공학과", degree="master", status="enrolled", start_date=date(2025, 3, 1), gpa="4.3 / 4.5")
        self.pub = Publication.objects.create(title="빔 추적 논문", venue="IEEE ICC", authors="홍길동, 김철수", date=date(2026, 6, 1))
        self.other = Publication.objects.create(title="뺄 논문", venue="학회", authors="김철수, 홍길동", publication_type="domestic", date=date(2025, 6, 1))
        Certification.objects.create(name="옛 자격", acquired_date=date(2021, 7, 1), order=0)
        Certification.objects.create(name="새 자격", acquired_date=date(2026, 6, 1), order=1)
        ResumeAnswer.objects.create(key="motivation", group="essay", title="지원 동기", text="지원 동기 본문입니다.")

    def open(self):
        """편집기를 처음 열면 '전체 이력서' 가 생김 → (문서, 문서 JSON)."""
        from studio.models import ResumeDoc

        response = self.client.get(reverse("studio:resume_builder"))
        doc = ResumeDoc.objects.get()
        self.assertEqual(response["Location"], reverse("studio:resume_editor", args=[doc.id]))
        return doc, doc.data

    def post(self, name, doc, payload):
        return self.client.post(reverse(f"studio:{name}", args=[doc.id]), data=payload, content_type="application/json")

    @staticmethod
    def section(data, key):
        return next(s for s in data["sections"] if s["id"] == key)

    def test_hanja_name_is_filled_by_migration(self):
        from studio.models import ResumeProfile

        self.assertEqual(ResumeProfile.load().hanja_name, "徐旻材")

    def test_author_role(self):
        from studio.resume_build import author_role

        mine = ("홍길동", "Gildong Hong")
        self.assertEqual(author_role("홍길동, 김철수*, 이영희*", mine), "주저자")
        self.assertEqual(author_role("GilDong Hong, C. Kim, and Y. Lee", mine), "주저자")
        self.assertEqual(author_role("김철수, 홍길동*", mine), "공저자")
        self.assertEqual(author_role("C. Kim and Gildong Hong", mine), "공저자")
        self.assertEqual(author_role("김철수, 이영희", mine), "")
        self.assertEqual(author_role("", mine), "")

    def test_admin_only_and_never_cached(self):
        doc, _ = self.open()
        page = self.client.get(reverse("studio:resume_editor", args=[doc.id]))
        self.assertEqual(page.status_code, 200)
        self.assertIn("no-store", page["Cache-Control"])
        self.assertIn("noindex", page["X-Robots-Tag"])
        gets = [reverse("studio:resume_builder"), reverse("studio:resume_editor", args=[doc.id]), reverse("studio:resume_docx", args=[doc.id]), reverse("studio:resume_photo")]
        posts = [reverse(f"studio:{n}", args=[doc.id]) for n in ("resume_doc_save", "resume_doc_sync", "resume_doc_duplicate", "resume_doc_reset", "resume_doc_delete")]
        for user in (None, get_user_model().objects.create_user("guest", "g@example.com", "pw-12345678")):
            self.client.logout()
            if user:
                self.client.force_login(user)
            for url in gets:
                self.assertNotEqual(self.client.get(url).status_code, 200)
            for url in posts:
                self.assertEqual(self.client.post(url, data="{}", content_type="application/json").status_code, 302)
        from studio.models import ResumeDoc

        self.assertEqual(ResumeDoc.objects.count(), 1)

    def test_first_document_is_built_from_studio(self):
        _, data = self.open()
        info = self.section(data, "info")
        self.assertEqual([c["t"] for c in info["rows"][0]["cells"]], ["성명", "홍길동", "한자", "徐旻材"])
        self.assertEqual(self.section(data, "edu")["rows"][0]["cells"][0]["t"], "2025.03 ~ 현재")
        pubs = self.section(data, "pub")
        self.assertEqual([r["cells"][3]["t"] for r in pubs["rows"]], ["국제 · 주저자", "국내 · 공저자"])
        self.assertEqual([r["cells"][1]["t"] for r in self.section(data, "cert")["rows"]], ["새 자격", "옛 자격"])   # 최근 것이 위로
        essay = next(s for s in data["sections"] if s["kind"] == "text")
        self.assertEqual((essay["title"], essay["text"], essay["on"]), ("지원 동기", ["지원 동기 본문입니다."], False))   # 자기소개서는 꺼진 채로

    def test_editing_the_document_leaves_studio_untouched(self):
        from studio.models import Education, ResumeDoc

        doc, data = self.open()
        research = self.section(data, "edu")
        research["title"] = "주요 활동"
        research["cols"][1]["label"] = "소속"
        research["cols"][1]["w"] = 55
        research["rows"][0]["cells"][2].update(t="전자공학과\n(통신 전공)", a="right", v="top")
        response = self.post("resume_doc_save", doc, {"name": "연구직 지원용", "data": data})
        self.assertEqual(response.json()["ok"], True)
        doc = ResumeDoc.objects.get()
        saved = self.section(doc.data, "edu")
        self.assertEqual((doc.name, saved["title"], saved["cols"][1]["label"], saved["cols"][1]["w"]), ("연구직 지원용", "주요 활동", "소속", 55))
        self.assertEqual(saved["rows"][0]["cells"][2], {**saved["rows"][0]["cells"][2], "t": "전자공학과\n(통신 전공)", "a": "right", "v": "top"})
        self.assertEqual(Education.objects.get().major, "전자공학과")   # 원본은 그대로
        boot = self.client.get(reverse("studio:resume_editor", args=[doc.id])).context["boot"]
        self.assertEqual(self.section(boot["data"], "edu")["title"], "주요 활동")   # 새로 열어도 고친 내용 그대로

    def test_save_rejects_garbage_and_clamps_values(self):
        from studio.models import ResumeDoc

        doc, data = self.open()
        self.assertEqual(self.post("resume_doc_save", doc, {"data": "x"}).status_code, 400)
        self.assertEqual(self.client.post(reverse("studio:resume_doc_save", args=[doc.id]), data="{", content_type="application/json").status_code, 400)
        data["style"].update(mt=999, bc="red; x", font="evil", size="big")
        data["sections"][1]["rows"][0]["cells"][0]["cs"] = 9999
        data["sections"].append("junk")
        self.assertEqual(self.post("resume_doc_save", doc, {"data": data}).status_code, 200)
        style = ResumeDoc.objects.get().data["style"]
        self.assertEqual((style["mt"], style["bc"], style["font"], style["size"]), (40, "#555555", "gothic", 9.5))
        self.assertEqual(len(ResumeDoc.objects.get().data["sections"]), len(data["sections"]) - 1)

    def test_sync_brings_in_changes_but_keeps_my_edits(self):
        from datetime import date

        from studio.models import Education, Publication

        doc, data = self.open()
        edu = self.section(data, "edu")
        edu["rows"][0]["cells"][2]["t"] = "내가 고친 전공"
        Education.objects.filter(id=self.edu.id).update(major="전파공학과", gpa="4.4 / 4.5")
        Publication.objects.create(title="새 논문", venue="학회", date=date(2026, 11, 1))
        result = self.post("resume_doc_sync", doc, {"data": data}).json()
        self.assertEqual((result["ok"], result["added"]), (True, 1))
        row = self.section(result["data"], "edu")["rows"][0]
        self.assertEqual((row["cells"][2]["t"], row["cells"][4]["t"]), ("내가 고친 전공", "4.4 / 4.5"))   # 고친 칸은 그대로, 안 고친 칸만 새 값
        self.assertEqual(row["base"][2], "전파공학과")
        added = self.section(result["data"], "pub")["rows"][-1]
        self.assertEqual((added["cells"][1]["t"], added["on"]), ("새 논문", False))   # 새 항목은 뺀 채로 목록에
        again = self.post("resume_doc_sync", doc, {"data": result["data"]}).json()
        self.assertEqual((again["updated"], again["added"]), (0, 0))

    def test_copies_are_independent(self):
        from studio.models import ResumeDoc

        doc, data = self.open()
        response = self.client.post(reverse("studio:resume_doc_duplicate", args=[doc.id]), {"name": "특강 강사 제출용"})
        copy = ResumeDoc.objects.get(name="특강 강사 제출용")
        self.assertEqual(response["Location"], reverse("studio:resume_editor", args=[copy.id]))
        changed = copy.data
        self.section(changed, "pub")["rows"][1]["on"] = False
        self.post("resume_doc_save", copy, {"data": changed})
        self.assertTrue(self.section(ResumeDoc.objects.get(id=doc.id).data, "pub")["rows"][1]["on"])
        self.assertFalse(self.section(ResumeDoc.objects.get(id=copy.id).data, "pub")["rows"][1]["on"])
        self.client.post(reverse("studio:resume_doc_create"), {"name": "영문 CV"})
        self.assertEqual(ResumeDoc.objects.count(), 3)
        self.client.post(reverse("studio:resume_doc_delete", args=[copy.id]))
        self.assertEqual(sorted(ResumeDoc.objects.values_list("name", flat=True)), ["영문 CV", "전체 이력서"])
        self.section(changed, "edu")["title"] = "바꾼 제목"
        self.post("resume_doc_save", doc, {"data": changed})
        self.client.post(reverse("studio:resume_doc_reset", args=[doc.id]))
        self.assertEqual(self.section(ResumeDoc.objects.get(id=doc.id).data, "edu")["title"], "학력사항")

    def test_saves_private_info_and_photo_outside_media(self):
        from io import BytesIO

        from PIL import Image

        from studio.models import ResumeProfile

        doc, _ = self.open()
        buf = BytesIO()
        Image.new("RGB", (30, 40), (10, 20, 30)).save(buf, "PNG")
        with tempfile.TemporaryDirectory() as tmp, override_settings(PRIVATE_MEDIA_ROOT=tmp):
            response = self.client.post(reverse("studio:resume_profile_save"), {
                "hanja_name": "徐旻材", "birth_date": "2000-05-05", "address": "서울", "military": "만기전역",
                "photo": SimpleUploadedFile("../me.png", buf.getvalue()), "back": str(doc.id)})
            self.assertEqual(response["Location"], reverse("studio:resume_editor", args=[doc.id]))
            prof = ResumeProfile.load()
            self.assertEqual((prof.address, str(prof.birth_date)), ("서울", "2000-05-05"))
            self.assertTrue(prof.photo.name.startswith("resume/photo/") and prof.photo.name.endswith(".jpg"))
            self.assertNotIn("me.", prof.photo.name)   # 올린 이름 대신 uuid
            photo = self.client.get(reverse("studio:resume_photo"))
            self.assertEqual((photo.status_code, photo["Content-Type"]), (200, "image/jpeg"))
            b"".join(photo.streaming_content)
            # 원본 인적 사항은 '다시 불러오기' 로 문서에 들어감
            synced = self.post("resume_doc_sync", doc, {"data": doc.data}).json()["data"]
            self.assertIn("2000.05.05 (만 ", self.section(synced, "info")["rows"][1]["cells"][3]["t"])
            # 그림이 아닌 파일은 받지 않음 (있던 사진은 그대로)
            self.client.post(reverse("studio:resume_profile_save"), {"photo": SimpleUploadedFile("a.jpg", b"<script>x</script>")})
            self.assertEqual(ResumeProfile.load().photo.name, prof.photo.name)
            word = self.client.get(reverse("studio:resume_docx", args=[doc.id]))
            from docx import Document

            self.assertEqual(len(Document(BytesIO(word.content)).inline_shapes), 1)   # Word 에도 사진

    def test_word_file_follows_the_edited_document(self):
        from io import BytesIO

        from docx import Document
        from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.oxml.ns import qn

        doc, data = self.open()
        pub = self.section(data, "pub")
        pub["title"] = "연구 성과"
        pub["cols"][1]["label"] = "논문 제목"
        pub["cols"][1]["w"] = pub["cols"][1]["w"] * 2
        pub["rows"][0]["cells"][1].update(t="고친 제목\n둘째 줄", a="right", v="bottom")
        pub["rows"][0]["cells"][3]["rs"] = 2   # 아래 칸과 합침
        pub["rows"].append({"id": "mine", "src": "", "on": True, "cells": [{"t": "2027.01"}, {"t": "내가 더한 행", "cs": 3}, {"t": "가려짐"}, {"t": "가려짐"}]})
        self.section(data, "cert")["on"] = False
        self.section(data, "edu")["brk"] = True
        next(s for s in data["sections"] if s["kind"] == "text")["on"] = True
        data["style"].update(page_no=True, ml=25, mr=25, font="times", sign_text="확인합니다. {날짜} {이름}")
        data["file"] = "연구직_홍길동"
        self.assertEqual(self.post("resume_doc_save", doc, {"data": data}).status_code, 200)
        response = self.client.get(reverse("studio:resume_docx", args=[doc.id]))
        self.assertEqual(response.status_code, 200)
        self.assertIn("wordprocessingml", response["Content-Type"])
        self.assertIn("no-store", response["Cache-Control"])
        self.assertIn("%EC%97%B0%EA%B5%AC%EC%A7%81_%ED%99%8D%EA%B8%B8%EB%8F%99.docx", response["Content-Disposition"])
        word = Document(BytesIO(response.content))
        texts = [p.text for p in word.paragraphs]
        self.assertIn("연구 성과", texts)
        self.assertIn("지원 동기 본문입니다.", texts)
        self.assertTrue(any(t.startswith("확인합니다. 2") and t.endswith("홍길동") for t in texts))
        self.assertEqual(round(word.sections[0].left_margin.mm), 25)
        table = next(t for t in word.tables if t.rows[0].cells[0].text == "발표일")
        self.assertEqual([c.text for c in table.rows[0].cells][1], "논문 제목")
        self.assertIsNotNone(table.rows[0]._tr.trPr.find(qn("w:tblHeader")))   # 머리글 반복
        self.assertIsNotNone(table.rows[1]._tr.trPr.find(qn("w:cantSplit")))   # 행이 쪽 사이에서 안 잘림
        cell = table.cell(1, 1)
        self.assertEqual((cell.text, cell.paragraphs[0].alignment, cell.vertical_alignment), ("고친 제목\n둘째 줄", WD_ALIGN_PARAGRAPH.RIGHT, WD_CELL_VERTICAL_ALIGNMENT.BOTTOM))
        self.assertGreater(cell.width, table.cell(1, 2).width * 1.5)   # 넓힌 열
        self.assertIs(table.cell(1, 3)._tc, table.cell(2, 3)._tc)   # 세로로 합친 칸
        self.assertIs(table.cell(3, 1)._tc, table.cell(3, 3)._tc)   # 가로로 합친 칸
        self.assertEqual(table.cell(3, 1).text, "내가 더한 행")
        self.assertFalse(any(t.rows[0].cells[0].text == "취득일" for t in word.tables))   # 뺀 섹션
        self.assertIn("PAGE", word.sections[0].footer._element.xml)
        # 자유 양식도 만들어짐
        data["template"] = "free"
        self.post("resume_doc_save", doc, {"data": data})
        free = Document(BytesIO(self.client.get(reverse("studio:resume_docx", args=[doc.id])).content))
        self.assertTrue(any("고친 제목" in p.text for p in free.paragraphs))
