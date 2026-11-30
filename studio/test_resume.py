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
