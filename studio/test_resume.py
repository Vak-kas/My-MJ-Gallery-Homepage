"""Profile › Resume: 이력서 파일·목표 직무·할 일 — 관리자만, 밖으로 안 나감."""

import json
import os
import tempfile
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from studio.models import Education, ResumeFile, ResumeNote, RoleTodo, Skill, TargetRole
from tools.models import AIUsage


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
        override = override_settings(PRIVATE_MEDIA_ROOT=self.private, MEDIA_ROOT=self.media, ANTHROPIC_API_KEY="test-key")
        override.enable()
        self.addCleanup(override.disable)

    def upload(self, name="이력서.pdf", data=b"%PDF-1.4 secret resume"):
        return self.client.post(reverse("studio:profile_resume"), {"file": SimpleUploadedFile(name, data), "title": "국문 이력서", "note": "A사 제출"})


class PrivacyTests(ResumeTestBase):
    def urls(self):
        role = TargetRole.objects.create(title="무선통신 연구원")
        todo = RoleTodo.objects.create(role=role, text="38.211 정리")
        self.client.force_login(self.admin)
        self.upload()
        self.client.logout()
        item = ResumeFile.objects.get()
        gets = [reverse("studio:profile_resume"), reverse("studio:resume_file_download", args=[item.id])]
        posts = [reverse("studio:profile_resume"), reverse("studio:resume_note_save"), reverse("studio:resume_file_delete", args=[item.id]),
                 reverse("studio:role_create"), reverse("studio:role_suggest"), reverse("studio:role_update", args=[role.id]),
                 reverse("studio:role_delete", args=[role.id]), reverse("studio:role_todo_create", args=[role.id]),
                 reverse("studio:role_todo_toggle", args=[todo.id]), reverse("studio:role_todo_delete", args=[todo.id])]
        return gets, posts

    def test_only_superuser_can_reach_anything(self):
        gets, posts = self.urls()
        for user in (None, self.member, self.staff):   # 손님 · 회원 · 스태프(관리자 아님)
            if user:
                self.client.force_login(user)
            for url in gets:
                res = self.client.get(url)
                self.assertEqual(res.status_code, 302, (user, url))
                self.assertIn("/login", res["Location"])
            for url in posts:
                res = self.client.post(url, {"title": "x", "text": "x"})
                self.assertEqual(res.status_code, 302, (user, url))
                self.assertIn("/login", res["Location"])
            self.client.logout()
        # 아무것도 바뀌지 않음
        self.assertEqual((ResumeFile.objects.count(), TargetRole.objects.count(), RoleTodo.objects.count()), (1, 1, 1))
        self.assertFalse(RoleTodo.objects.get().done)
        self.assertEqual(ResumeNote.objects.count(), 0)
        self.assertEqual(AIUsage.objects.count(), 0)

    def test_file_lives_outside_public_media_and_has_no_url(self):
        self.client.force_login(self.admin)
        self.upload()
        item = ResumeFile.objects.get()
        self.assertTrue(item.file.path.startswith(self.private))
        self.assertFalse(os.path.exists(self.media) and any(files for _, _, files in os.walk(self.media)))
        with self.assertRaises(ValueError):   # 공개 주소 자체가 없음
            item.file.url
        self.client.logout()
        self.assertEqual(self.client.get(f"/media/{item.file.name}").status_code, 404)

    def test_pages_are_not_cached_or_indexed_and_public_pages_show_nothing(self):
        self.client.force_login(self.admin)
        self.upload()
        role = TargetRole.objects.create(title="비밀직무-가나다", fit_note="비밀사유-라마바")
        RoleTodo.objects.create(role=role, text="비밀할일-사아자")
        self.client.post(reverse("studio:resume_note_save"), {"text": "비밀메모-차카타"})
        item = ResumeFile.objects.get()
        for url in (reverse("studio:profile_resume"), reverse("studio:resume_file_download", args=[item.id])):
            res = self.client.get(url)
            self.assertEqual(res.status_code, 200)
            self.assertIn("no-store", res["Cache-Control"])
            self.assertIn("noindex", res["X-Robots-Tag"])
        self.client.logout()
        for path in ("/", "/sitemap.xml", "/robots.txt"):
            body = self.client.get(path).content.decode(errors="ignore")
            for secret in ("비밀직무-가나다", "비밀사유-라마바", "비밀할일-사아자", "비밀메모-차카타", "국문 이력서", "이력서.pdf"):
                self.assertNotIn(secret, body, path)


class ResumeFileTests(ResumeTestBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def test_upload_download_delete(self):
        self.upload()
        item = ResumeFile.objects.get()
        self.assertEqual((item.title, item.original_name, item.note, item.size), ("국문 이력서", "이력서.pdf", "A사 제출", 22))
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


class RoleTodoTests(ResumeTestBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def test_role_and_todo_flow(self):
        self.client.post(reverse("studio:role_create"), {"title": "  무선통신 연구원 ", "organization": "출연연", "status": "preparing", "deadline": "2027-03-01",
                                                         "url": "javascript:alert(1)", "fit_note": "USRP 실험 경험"})
        role = TargetRole.objects.get()
        self.assertEqual((role.title, role.status, str(role.deadline), role.url, role.from_ai), ("무선통신 연구원", "preparing", "2027-03-01", "", False))
        self.client.post(reverse("studio:role_todo_create", args=[role.id]), {"text": "38.211 정리", "category": "skill", "due": "2026-12-20"})
        self.client.post(reverse("studio:role_todo_create", args=[role.id]), {"text": "포트폴리오 PDF", "category": "nope"})
        self.client.post(reverse("studio:role_todo_create", args=[role.id]), {"text": "   "})
        a, b = RoleTodo.objects.order_by("id")
        self.assertEqual((a.category, str(a.due), b.category), ("skill", "2026-12-20", "etc"))
        res = self.client.post(reverse("studio:role_todo_toggle", args=[a.id])).json()
        self.assertEqual((res["done"], res["role_done"], res["role_total"], res["all_done"], res["all_total"]), (True, 1, 2, 1, 2))
        a.refresh_from_db()
        self.assertIsNotNone(a.done_at)
        page = self.client.get(reverse("studio:profile_resume")).content.decode()
        for text in ("무선통신 연구원", "38.211 정리", "1 / 2", "준비 중", "USRP 실험 경험"):
            self.assertIn(text, page)
        self.assertFalse(self.client.post(reverse("studio:role_todo_toggle", args=[a.id])).json()["done"])   # 다시 누르면 되돌림
        self.client.post(reverse("studio:role_update", args=[role.id]), {"title": "RF 엔지니어", "status": "applied", "url": "https://example.com/job"})
        role.refresh_from_db()
        self.assertEqual((role.title, role.status, role.url, role.deadline), ("RF 엔지니어", "applied", "https://example.com/job", None))
        self.client.post(reverse("studio:role_todo_delete", args=[b.id]))
        self.assertEqual(RoleTodo.objects.count(), 1)
        self.client.post(reverse("studio:role_delete", args=[role.id]))
        self.assertEqual((TargetRole.objects.count(), RoleTodo.objects.count()), (0, 0))

    def test_role_needs_title_and_get_is_not_allowed(self):
        self.client.post(reverse("studio:role_create"), {"title": " "})
        self.assertFalse(TargetRole.objects.exists())
        self.assertEqual(self.client.get(reverse("studio:role_create")).status_code, 405)

    def test_upcoming_todos_and_note(self):
        role = TargetRole.objects.create(title="A")
        RoleTodo.objects.create(role=role, text="곧 마감인 일", due="2020-01-01")
        self.client.post(reverse("studio:resume_note_save"), {"text": "대전·수도권 희망"})
        page = self.client.get(reverse("studio:profile_resume")).content.decode()
        self.assertIn("날짜가 가까운 할 일", page)
        self.assertIn("일 지남", page)
        self.assertIn("대전·수도권 희망", page)
        self.assertEqual(ResumeNote.objects.count(), 1)


class SuggestTests(ResumeTestBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def fill(self):
        Education.objects.create(school_name="한밭대학교", major="정보통신공학과", degree="bachelor", status="enrolled")
        for name in ("Python", "GNU Radio", "USRP", "MATLAB", "5G NR"):
            Skill.objects.create(name=name)
        self.client.post(reverse("studio:resume_note_save"), {"text": "통신 연구개발 희망"})

    def test_needs_some_career_first(self):
        with mock.patch("tools.ai._post") as post:
            res = self.client.post(reverse("studio:role_suggest"))
        self.assertEqual(res.status_code, 400)
        post.assert_not_called()

    def test_suggest_sends_career_and_note_but_saves_only_what_is_added(self):
        self.fill()
        TargetRole.objects.create(title="이미 있는 직무")
        answer = {"content": [{"type": "tool_use", "input": {"summary": "실험 경험이 강점이에요.", "roles": [
            {"title": "무선통신 연구원", "organization": "출연연", "fit": "USRP 경험", "todos": [{"text": "38.211 정리", "category": "skill"}, {"text": "논문 1편", "category": "weird"}, {"text": " "}]},
            {"title": " ", "fit": "x", "todos": []}]}}], "usage": {"input_tokens": 100, "output_tokens": 50}}
        with mock.patch("tools.ai._post", return_value=answer) as post:
            res = self.client.post(reverse("studio:role_suggest"))
        self.assertEqual(res.status_code, 200)
        self.assertIn("no-store", res["Cache-Control"])
        sent = post.call_args[0][0]["messages"][0]["content"]
        for text in ("한밭대학교", "GNU Radio", "통신 연구개발 희망", "이미 있는 직무"):
            self.assertIn(text, sent)
        for secret in ("a@example.com", "admin"):   # 계정·연락처는 안 보냄
            self.assertNotIn(secret, sent)
        data = res.json()
        self.assertEqual(data["roles"], [{"title": "무선통신 연구원", "organization": "출연연", "fit": "USRP 경험",
                                          "todos": [{"text": "38.211 정리", "category": "skill"}, {"text": "논문 1편", "category": "etc"}]}])
        self.assertEqual(TargetRole.objects.count(), 1)   # 추천만으로는 저장 안 됨
        self.assertEqual(AIUsage.objects.get().feature, "career")
        role = data["roles"][0]
        self.client.post(reverse("studio:role_create"), {"title": role["title"], "organization": role["organization"], "fit_note": role["fit"],
                                                         "from_ai": "1", "todos": json.dumps(role["todos"])})
        saved = TargetRole.objects.get(title="무선통신 연구원")
        self.assertTrue(saved.from_ai)
        self.assertEqual(list(saved.todos.values_list("text", "category")), [("38.211 정리", "skill"), ("논문 1편", "etc")])

    def test_ai_failure_is_reported(self):
        self.fill()
        with mock.patch("tools.ai._post", side_effect=OSError("down")):
            res = self.client.post(reverse("studio:role_suggest"))
        self.assertEqual(res.status_code, 502)
        self.assertIn("error", res.json())
        with override_settings(ANTHROPIC_API_KEY=""):
            self.assertEqual(self.client.post(reverse("studio:role_suggest")).status_code, 503)
