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


class ResumeBuilderTests(TestCase):
    """이력서 만들기 — Studio 자료를 양식에 채워 화면·Word 로."""

    def setUp(self):
        from datetime import date

        from studio.models import BasicInfo, Education, Publication

        self.admin = get_user_model().objects.create_superuser("root", "root@example.com", "pw-12345678")
        self.client.force_login(self.admin)
        BasicInfo.objects.create(korean_name="홍길동", english_name="Gildong Hong")
        self.edu = Education.objects.create(school_name="한국대학교", major="전자공학과", degree="master", status="enrolled", start_date=date(2025, 3, 1), gpa="4.3 / 4.5")
        self.pub = Publication.objects.create(title="빔 추적 논문", venue="IEEE ICC", date=date(2026, 6, 1))
        self.hidden = Publication.objects.create(title="뺄 논문", venue="학회", date=date(2025, 6, 1))
        ResumeAnswer.objects.create(key="motivation", group="essay", title="지원 동기", text="지원 동기 본문입니다.")

    def test_hanja_name_is_filled_by_migration(self):
        from studio.models import ResumeProfile

        self.assertEqual(ResumeProfile.load().hanja_name, "徐旻材")

    def test_admin_only_and_never_cached(self):
        response = self.client.get(reverse("studio:resume_builder"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertIn("noindex", response["X-Robots-Tag"])
        self.client.logout()
        for name in ("resume_builder", "resume_docx", "resume_photo"):
            self.assertNotEqual(self.client.get(reverse(f"studio:{name}")).status_code, 200)
        user = get_user_model().objects.create_user("guest", "g@example.com", "pw-12345678")
        self.client.force_login(user)
        self.assertNotEqual(self.client.get(reverse("studio:resume_builder")).status_code, 200)

    def test_first_open_has_everything_but_essays(self):
        page = self.client.get(reverse("studio:resume_builder")).content.decode()
        sheet = page.split('id="rb-sheet"')[1]
        for text in ("홍길동", "徐旻材", "한국대학교", "2025.03 ~ 현재", "빔 추적 논문", "뺄 논문"):
            self.assertIn(text, sheet)
        self.assertNotIn("지원 동기 본문입니다.", sheet)

    def test_only_chosen_items_are_on_the_sheet(self):
        query = f"?f=1&t=free&s=pub&s=essay&i=pub-{self.pub.id}&i=essay-{ResumeAnswer.objects.get().id}"
        sheet = self.client.get(reverse("studio:resume_builder") + query).content.decode().split('id="rb-sheet"')[1]
        self.assertIn("빔 추적 논문", sheet)
        self.assertIn("지원 동기 본문입니다.", sheet)
        self.assertNotIn("뺄 논문", sheet)
        self.assertNotIn("전자공학과", sheet)

    def test_saves_private_info_and_photo_outside_media(self):
        from io import BytesIO

        from PIL import Image

        from studio.models import ResumeProfile

        buf = BytesIO()
        Image.new("RGB", (30, 40), (10, 20, 30)).save(buf, "PNG")
        with tempfile.TemporaryDirectory() as tmp, override_settings(PRIVATE_MEDIA_ROOT=tmp):
            response = self.client.post(reverse("studio:resume_profile_save"), {
                "hanja_name": "徐旻材", "birth_date": "2000-05-05", "address": "서울", "military": "만기전역",
                "photo": SimpleUploadedFile("../me.png", buf.getvalue()), "back": "f=1&t=free&s=edu"})
            self.assertEqual(response["Location"], "/studio/profile/resume/build/?f=1&t=free&s=edu&photo=1")   # 올린 사진이 바로 보이게
            self.assertIn('alt="증명사진"', self.client.get(response["Location"]).content.decode())
            prof = ResumeProfile.load()
            self.assertEqual((prof.address, str(prof.birth_date)), ("서울", "2000-05-05"))
            self.assertTrue(prof.photo.name.startswith("resume/photo/") and prof.photo.name.endswith(".jpg"))
            self.assertNotIn("me.", prof.photo.name)   # 올린 이름 대신 uuid
            photo = self.client.get(reverse("studio:resume_photo"))
            self.assertEqual((photo.status_code, photo["Content-Type"]), (200, "image/jpeg"))
            b"".join(photo.streaming_content)
            page = self.client.get(reverse("studio:resume_builder")).content.decode()
            self.assertIn("2000.05.05 (만 ", page.split('id="rb-sheet"')[1])
            # 그림이 아닌 파일은 받지 않음 (있던 사진은 그대로)
            self.client.post(reverse("studio:resume_profile_save"), {"photo": SimpleUploadedFile("a.jpg", b"<script>x</script>")})
            self.assertEqual(ResumeProfile.load().photo.name, prof.photo.name)

    def test_author_role_and_newest_certificate_first(self):
        from datetime import date

        from studio.models import Certification, Publication
        from studio.resume_build import author_role

        mine = ("홍길동", "Gildong Hong")
        self.assertEqual(author_role("홍길동, 김철수*, 이영희*", mine), "주저자")
        self.assertEqual(author_role("GilDong Hong, C. Kim, and Y. Lee", mine), "주저자")
        self.assertEqual(author_role("김철수, 홍길동*", mine), "공저자")
        self.assertEqual(author_role("C. Kim and Gildong Hong", mine), "공저자")
        self.assertEqual(author_role("김철수, 이영희", mine), "")
        self.assertEqual(author_role("", mine), "")
        Publication.objects.filter(id=self.pub.id).update(authors="홍길동, 김철수")
        Publication.objects.filter(id=self.hidden.id).update(authors="김철수, 홍길동", publication_type="domestic")
        Certification.objects.create(name="옛 자격", acquired_date=date(2021, 7, 1), order=0)
        Certification.objects.create(name="새 자격", acquired_date=date(2026, 6, 1), order=1)
        sheet = self.client.get(reverse("studio:resume_builder")).content.decode().split('id="rb-sheet"')[1]
        self.assertIn("국제 · 주저자", sheet)
        self.assertIn("국내 · 공저자", sheet)
        self.assertLess(sheet.index("새 자격"), sheet.index("옛 자격"))

    def test_word_file_has_the_same_content(self):
        from io import BytesIO

        from docx import Document

        for query in ("", "?t=free", f"?f=1&s=pub&i=pub-{self.pub.id}"):
            response = self.client.get(reverse("studio:resume_docx") + query)
            self.assertEqual(response.status_code, 200)
            self.assertIn("wordprocessingml", response["Content-Type"])
            self.assertIn("no-store", response["Cache-Control"])
            doc = Document(BytesIO(response.content))
            text = "\n".join(p.text for p in doc.paragraphs) + "\n".join(c.text for t in doc.tables for r in t.rows for c in r.cells)
            self.assertIn("빔 추적 논문", text)
            self.assertEqual("뺄 논문" in text, "f=1" not in query)
