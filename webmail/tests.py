import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.mail import send_mail
from django.core.mail.backends.base import BaseEmailBackend
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from .imap import WebmailError, date_group, mutf7_decode, mutf7_encode
from .models import SentMail, classify_subject
from .sanitize import sanitize_html, text_to_html


class SanitizeTests(SimpleTestCase):
	def test_scripts_forms_and_handlers_removed(self):
		out = sanitize_html('<div onclick="x()"><script>alert(1)</script><p style="color:red;background:url(x)">hi'
		                    '<a href="javascript:1">a</a><a href="https://x.y">b</a></p><iframe src=x>evil</iframe>'
		                    '<form><input><button>b</button></form>tail</div>')
		self.assertNotIn("script", out)
		self.assertNotIn("onclick", out)
		self.assertNotIn("javascript:", out)
		self.assertNotIn("url(", out)
		self.assertNotIn("evil", out)
		self.assertNotIn("<form", out)
		self.assertIn('href="https://x.y"', out)
		self.assertIn('rel="noopener noreferrer nofollow"', out)
		self.assertTrue(out.endswith("tail</div>"))

	def test_remote_images_blocked_until_allowed(self):
		src = '<img src="https://t/p.png"><img src="cid:abc"><img src="data:image/png;base64,AA">'
		blocked = sanitize_html(src)
		self.assertIn('data-src="https://t/p.png"', blocked)
		self.assertIn('src="cid:abc"', blocked)
		self.assertIn('src="data:image/png;base64,AA"', blocked)
		self.assertIn('src="https://t/p.png"', sanitize_html(src, show_images=True))

	def test_text_mail_links(self):
		out = text_to_html("see https://smjgallery.kr <b>")
		self.assertIn('<a href="https://smjgallery.kr"', out)
		self.assertIn("&lt;b&gt;", out)


class ImapHelperTests(SimpleTestCase):
	def test_mutf7_roundtrip(self):
		for name in ("학교", "영수증 2026", "Work&Life", "plain"):
			enc = mutf7_encode(name)
			self.assertTrue(all(0x20 <= ord(c) <= 0x7E for c in enc), enc)
			self.assertEqual(mutf7_decode(enc), name)
		self.assertEqual(mutf7_encode("Work&Life"), "Work&-Life")

	def test_date_group(self):
		from django.utils import timezone

		now = timezone.localtime()
		self.assertEqual(date_group(now.isoformat()), "오늘")
		self.assertEqual(date_group(""), "이전")
		self.assertEqual(date_group("2000-01-01T00:00:00+09:00"), "이전")


class ClassifyTests(SimpleTestCase):
	def test_kinds(self):
		self.assertEqual(classify_subject("[MJ Gallery] 가입 이메일 인증"), "verify")
		self.assertEqual(classify_subject("[MJ Gallery] 비밀번호 재설정"), "reset")
		self.assertEqual(classify_subject("[MJ Gallery] 찾으신 아이디"), "find_id")
		self.assertEqual(classify_subject("아무거나", {"X-MJ-Kind": "webmail"}), "webmail")
		self.assertEqual(classify_subject("아무거나"), "other")


@override_settings(EMAIL_BACKEND="webmail.backend.LoggingEmailBackend",
                   WEBMAIL_INNER_EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class LoggingBackendTests(TestCase):
	def test_every_send_is_recorded(self):
		send_mail("[MJ Gallery] 가입 이메일 인증", "본문", None, ["a@example.com"])
		self.assertEqual(len(mail.outbox), 1)
		row = SentMail.objects.get()
		self.assertEqual((row.kind, row.to, row.ok), ("verify", "a@example.com", True))

	@override_settings(WEBMAIL_INNER_EMAIL_BACKEND="webmail.tests.BrokenBackend")
	def test_failure_is_recorded_and_silent_when_asked(self):
		sent = send_mail("x", "y", None, ["b@example.com"], fail_silently=True)
		self.assertEqual(sent, 0)
		row = SentMail.objects.get()
		self.assertFalse(row.ok)
		self.assertIn("boom", row.error)


class BrokenBackend(BaseEmailBackend):
	def send_messages(self, messages):
		raise RuntimeError("boom")


def _msg(uid, folder="inbox", **kw):
	base = {
		"uid": uid, "folder": folder, "subject": "안녕", "from": {"name": "홍길동", "email": "hong@example.com"}, "from_text": "홍길동 <hong@example.com>",
		"to": [{"name": "", "email": "mjseo@smjgallery.kr"}], "to_text": "mjseo@smjgallery.kr", "cc": [], "cc_text": "", "bcc_text": "", "reply_to": "hong@example.com",
		"date": "2026-11-04T10:00:00+09:00", "date_text": "2026.11.04 10:00", "message_id": "<m1@example.com>", "references": "", "text": "", "html": "",
		"attachments": [], "seen": False, "flagged": False, "answered": False, "draft": False, "has_attachment": False, "size": 100, "preview": "hi",
	}
	base.update(kw)
	return base


class FakeMailbox:
	"""IMAP 없이 뷰를 시험하기 위한 가짜 메일함."""
	calls = []
	labels = ["학교"]
	messages = {}

	@classmethod
	def reset(cls):
		cls.calls = []
		cls.labels = ["학교"]
		cls.messages = {
			("inbox", 7): _msg(7, html='<p>hi</p><script>x</script><img src="https://t/p.png"><img src="cid:pic1">',
			                   attachments=[{"index": 2, "filename": "pic.png", "content_type": "image/png", "size": 10, "content_id": "pic1", "inline": True},
			                                {"index": 3, "filename": "doc.pdf", "content_type": "application/pdf", "size": 20, "content_id": "", "inline": False}],
			                   has_attachment=True),
			("inbox", 5): _msg(5, subject="두 번째", seen=True, flagged=True, text="plain body"),
			("drafts", 9): _msg(9, folder="drafts", subject="초안", draft=True, text="쓰다 만 글", seen=True),
		}

	def __init__(self):
		pass

	def __enter__(self):
		return self

	def __exit__(self, *exc):
		pass

	def folder_status(self):
		sys_ = [{"key": k, "label": k, "icon": "x", "total": 1, "unseen": 1 if k == "inbox" else 0, "system": True} for k in ("inbox", "sent", "drafts", "junk", "trash")]
		return sys_ + [{"key": f"f:{n}", "label": n, "icon": "🏷", "total": 0, "unseen": 0, "system": False} for n in FakeMailbox.labels]

	def unread_count(self):
		return sum(1 for (f, _u), m in self.messages.items() if f == "inbox" and not m["seen"])

	def list(self, folder, page=1, per_page=30, query="", filter="all", sort="newest", advanced=None):
		FakeMailbox.calls.append(("list", folder, query, filter, sort, advanced or {}))
		items = [dict(m) for (f, _u), m in sorted(self.messages.items(), reverse=True) if f == folder]
		if filter == "unseen":
			items = [m for m in items if not m["seen"]]
		if filter == "flagged":
			items = [m for m in items if m["flagged"]]
		if query:
			items = [m for m in items if query in m["subject"]]
		return {"items": items, "total": len(items), "page": page, "pages": 1}

	def message(self, folder, uid):
		try:
			return dict(self.messages[(folder, uid)])
		except KeyError:
			raise WebmailError("메일을 찾을 수 없어요")

	def neighbors(self, folder, uid, **kw):
		uids = [u for (f, u) in sorted(self.messages, reverse=True) if f == folder]
		i = uids.index(uid)
		return (uids[i - 1] if i > 0 else None), (uids[i + 1] if i + 1 < len(uids) else None)

	def fetch_raw(self, folder, uid):
		if (folder, uid) not in self.messages:
			raise WebmailError("없음")
		return b"Subject: raw\r\n\r\nbody"

	def set_flag(self, folder, uids, flag, on=True):
		FakeMailbox.calls.append(("flag", folder, tuple(uids), flag, on))

	def move(self, folder, uids, to):
		FakeMailbox.calls.append(("move", folder, tuple(uids), to))

	def delete(self, folder, uids):
		FakeMailbox.calls.append(("delete", folder, tuple(uids)))

	def empty(self, folder):
		FakeMailbox.calls.append(("empty", folder))
		return 3

	def append(self, folder, raw, flags="(\\Seen)"):
		FakeMailbox.calls.append(("append", folder, flags))
		return 42

	def create_label(self, name):
		if name in FakeMailbox.labels:
			raise WebmailError("이미 있어요")
		FakeMailbox.labels.append(name)
		return "f:" + name

	def rename_label(self, old, new):
		FakeMailbox.labels[FakeMailbox.labels.index(old)] = new
		return "f:" + new

	def delete_label(self, name):
		FakeMailbox.labels.remove(name)


@override_settings(WEBMAIL_ENABLED=True, WEBMAIL_PASSWORD="x", WEBMAIL_USER="mjseo@smjgallery.kr",
                   EMAIL_BACKEND="webmail.backend.LoggingEmailBackend",
                   WEBMAIL_INNER_EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class WebmailViewTests(TestCase):
	def setUp(self):
		User = get_user_model()
		self.admin = User.objects.create_superuser("mail-admin", "a@example.com", "pw")
		self.member = User.objects.create_user("mail-member", "m@example.com", "pw")
		FakeMailbox.reset()
		patcher = mock.patch("webmail.views.imap.Mailbox", FakeMailbox)
		patcher.start()
		self.addCleanup(patcher.stop)

	def test_only_admin(self):
		self.assertEqual(self.client.get(reverse("webmail:index")).status_code, 302)
		self.client.force_login(self.member)
		self.assertEqual(self.client.get(reverse("webmail:index")).status_code, 302)
		self.assertEqual(self.client.get(reverse("webmail:api_list")).status_code, 302)
		self.client.force_login(self.admin)
		res = self.client.get(reverse("webmail:index"))
		self.assertEqual(res.status_code, 200)
		self.assertContains(res, 'id="mail-app"')
		self.assertContains(res, "/mail/")  # navbar 버튼

	def test_compose_to_param(self):
		self.client.force_login(self.admin)
		res = self.client.get(reverse("webmail:index") + "?to=hong@example.com")
		self.assertContains(res, 'data-compose-to="hong@example.com"')
		res = self.client.get(reverse("webmail:index") + "?to=not-an-address")
		self.assertContains(res, 'data-compose-to=""')

	def test_widget_only_for_admin_and_hidden_on_mail_page(self):
		self.client.force_login(self.member)
		self.assertNotContains(self.client.get(reverse("main:home")), 'id="mail-fab"')
		self.client.force_login(self.admin)
		self.assertContains(self.client.get(reverse("main:home")), 'id="mail-fab"')
		self.assertNotContains(self.client.get(reverse("webmail:index")), 'id="mail-fab"')

	def test_state_lists_labels(self):
		self.client.force_login(self.admin)
		data = self.client.get(reverse("webmail:api_state")).json()
		self.assertIn("f:학교", [f["key"] for f in data["folders"]])

	def test_list_filters_sort_and_groups(self):
		self.client.force_login(self.admin)
		data = self.client.get(reverse("webmail:api_list"), {"folder": "inbox"}).json()
		self.assertEqual(data["total"], 2)
		self.assertIn(data["items"][0]["group"], ("오늘", "어제", "이번 주", "이번 달", "이전"))  # 가짜 메일 시각이 시간대·자정에 걸려 달라짐
		self.assertTrue(data["items"][0]["has_attachment"])
		data = self.client.get(reverse("webmail:api_list"), {"folder": "inbox", "filter": "flagged"}).json()
		self.assertEqual([m["uid"] for m in data["items"]], [5])
		data = self.client.get(reverse("webmail:api_list"), {"folder": "inbox", "filter": "weird", "sort": "oldest", "from": "hong", "since": "2026-01-01"}).json()
		self.assertEqual((data["filter"], data["sort"]), ("all", "oldest"))
		self.assertEqual(FakeMailbox.calls[-1][5]["from"], "hong")
		self.assertEqual(str(FakeMailbox.calls[-1][5]["since"]), "2026-01-01")
		self.assertEqual(self.client.get(reverse("webmail:api_list"), {"folder": "inbox", "since": "bad"}).status_code, 400)
		self.assertEqual(self.client.get(reverse("webmail:api_list"), {"folder": "nope"}).status_code, 400)
		self.assertEqual(self.client.get(reverse("webmail:api_list"), {"folder": "f:학교"}).status_code, 200)

	def test_message_sanitized_with_neighbors(self):
		self.client.force_login(self.admin)
		msg = self.client.get(reverse("webmail:api_message"), {"folder": "inbox", "uid": 7}).json()
		self.assertTrue(msg["is_html"])
		self.assertNotIn("<script", msg["body_html"])
		self.assertIn('data-src="https://t/p.png"', msg["body_html"])
		self.assertTrue(msg["has_remote_images"])
		self.assertIn("/mail/attachment/?folder=inbox&uid=7&i=2", msg["body_html"])  # cid → 첨부 주소
		self.assertEqual(msg["attachments"][1]["url"], "/mail/attachment/?folder=inbox&uid=7&i=3")
		self.assertEqual((msg["prev_uid"], msg["next_uid"]), (None, 5))
		self.assertEqual(msg["raw_url"], "/mail/raw/?folder=inbox&uid=7")
		self.assertIn(("flag", "inbox", (7,), "\\Seen", True), FakeMailbox.calls)
		self.assertEqual(self.client.get(reverse("webmail:api_message"), {"folder": "inbox", "uid": 99}).status_code, 502)
		raw = self.client.get(reverse("webmail:raw"), {"folder": "inbox", "uid": 7})
		self.assertEqual(raw.status_code, 200)
		self.assertEqual(raw["Content-Type"], "text/plain; charset=utf-8")
		self.assertEqual(self.client.get(reverse("webmail:raw"), {"folder": "inbox", "uid": 99}).status_code, 404)

	def test_actions_and_empty(self):
		self.client.force_login(self.admin)
		post = lambda body: self.client.post(reverse("webmail:api_action"), json.dumps(body), content_type="application/json")  # noqa: E731
		self.assertEqual(post({"folder": "inbox", "uids": [7], "action": "move", "to": "f:학교"}).status_code, 200)
		self.assertIn(("move", "inbox", (7,), "f:학교"), FakeMailbox.calls)
		self.assertEqual(post({"folder": "inbox", "uids": [7], "action": "flag"}).status_code, 200)
		self.assertIn(("flag", "inbox", (7,), "\\Flagged", True), FakeMailbox.calls)
		self.assertEqual(post({"folder": "inbox", "uids": [], "action": "seen"}).status_code, 400)
		self.assertEqual(post({"folder": "inbox", "action": "empty"}).status_code, 400)
		res = post({"folder": "trash", "action": "empty"})
		self.assertEqual(res.json()["count"], 3)

	def test_labels(self):
		self.client.force_login(self.admin)
		post = lambda body: self.client.post(reverse("webmail:api_labels"), json.dumps(body), content_type="application/json")  # noqa: E731
		res = post({"action": "create", "name": "영수증"})
		self.assertEqual(res.json()["key"], "f:영수증")
		self.assertIn("f:영수증", [f["key"] for f in res.json()["folders"]])
		self.assertEqual(post({"action": "create", "name": "영수증"}).status_code, 502)
		self.assertEqual(post({"action": "rename", "folder": "f:영수증", "name": "지출"}).json()["key"], "f:지출")
		self.assertEqual(post({"action": "rename", "folder": "inbox", "name": "x"}).status_code, 400)
		self.assertEqual(post({"action": "delete", "folder": "f:지출"}).status_code, 200)
		self.assertNotIn("지출", FakeMailbox.labels)

	def test_draft_then_send(self):
		self.client.force_login(self.admin)
		res = self.client.post(reverse("webmail:api_draft"), {"to": "", "subject": "초안", "body": "쓰는 중"})
		self.assertEqual(res.status_code, 200, res.content)
		self.assertEqual(res.json()["uid"], 42)
		self.assertIn(("append", "drafts", "(\\Seen \\Draft)"), FakeMailbox.calls)
		res = self.client.post(reverse("webmail:api_send"), {"to": "hong@example.com", "cc": "", "bcc": "b@example.com", "subject": "Re: 안녕", "body": "답장이에요",
		                                                     "in_reply_to": "<m1@example.com>", "reply_folder": "inbox", "reply_uid": "7", "draft_uid": "42"})
		self.assertEqual(res.status_code, 200, res.content)
		sent = mail.outbox[0]
		self.assertEqual((sent.to, sent.bcc), (["hong@example.com"], ["b@example.com"]))
		self.assertEqual(sent.extra_headers["In-Reply-To"], "<m1@example.com>")
		self.assertIn("mjseo@smjgallery.kr", sent.from_email)
		self.assertEqual(SentMail.objects.get().kind, "webmail")
		self.assertIn(("append", "sent", "(\\Seen)"), FakeMailbox.calls)
		self.assertIn(("flag", "inbox", (7,), "\\Answered", True), FakeMailbox.calls)
		self.assertIn(("delete", "drafts", (42,)), FakeMailbox.calls)
		self.assertEqual(self.client.post(reverse("webmail:api_send"), {"to": "not-an-address", "body": "x"}).status_code, 400)

	def test_unread_endpoint(self):
		self.client.force_login(self.admin)
		self.assertEqual(self.client.get(reverse("webmail:api_unread")).json()["unread"], 1)


class StudioMailLogTests(TestCase):
	def test_page_lists_rows_and_filters(self):
		User = get_user_model()
		admin = User.objects.create_superuser("log-admin", "a@example.com", "pw")
		SentMail.objects.create(kind="verify", to="a@example.com", subject="가입 인증", ok=True)
		SentMail.objects.create(kind="reset", to="b@example.com", subject="비번", ok=False, error="connection refused")
		self.assertEqual(self.client.get(reverse("studio:mail")).status_code, 302)
		self.client.force_login(admin)
		res = self.client.get(reverse("studio:mail"))
		self.assertEqual(res.status_code, 200)
		self.assertContains(res, "a@example.com")
		self.assertContains(res, "connection refused")
		res = self.client.get(reverse("studio:mail"), {"failed": "1"})
		self.assertEqual([r.to for r in res.context["rows"]], ["b@example.com"])
		res = self.client.get(reverse("studio:mail"), {"kind": "verify"})
		self.assertEqual([r.to for r in res.context["rows"]], ["a@example.com"])


@override_settings(WEBMAIL_ENABLED=True, WEBMAIL_PASSWORD="x", WEBMAIL_USER="mjseo@smjgallery.kr",
                   EMAIL_BACKEND="webmail.backend.LoggingEmailBackend",
                   WEBMAIL_INNER_EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class WebmailV3Tests(TestCase):
	"""서명·템플릿·주소록·예약 발송·HTML 메일"""

	def setUp(self):
		User = get_user_model()
		self.admin = User.objects.create_superuser("v3-admin", "a@example.com", "pw")
		self.client.force_login(self.admin)
		FakeMailbox.reset()
		patcher = mock.patch("webmail.views.imap.Mailbox", FakeMailbox)
		patcher.start()
		self.addCleanup(patcher.stop)
		patcher2 = mock.patch("webmail.scheduled.imap.Mailbox", FakeMailbox)
		patcher2.start()
		self.addCleanup(patcher2.stop)

	def post_json(self, name, body):
		return self.client.post(reverse(name), json.dumps(body), content_type="application/json")

	def test_state_has_signature_templates_contacts(self):
		data = self.client.get(reverse("webmail:api_state")).json()
		self.assertIn("<b>Minjae Seo", data["signature"])
		self.assertIn("mjseo@smjgallery.kr", data["signature"])
		self.assertEqual(data["contacts"], {})

	def test_signature_saved_sanitized(self):
		res = self.post_json("webmail:api_prefs", {"signature": "<b>민재</b><script>x</script>"})
		self.assertEqual(res.json()["signature"], "<b>민재</b>")
		self.assertEqual(self.client.get(reverse("webmail:api_state")).json()["signature"], "<b>민재</b>")

	def test_contacts(self):
		res = self.post_json("webmail:api_contacts", {"action": "set", "email": "Hey_minj@naver.com", "name": "서민재", "note": "본인"})
		self.assertEqual(res.json()["contacts"]["hey_minj@naver.com"]["name"], "서민재")
		self.assertEqual(self.post_json("webmail:api_contacts", {"action": "set", "email": "bad", "name": "x"}).status_code, 400)
		res = self.post_json("webmail:api_contacts", {"action": "delete", "email": "hey_minj@naver.com"})
		self.assertEqual(res.json()["contacts"], {})

	def test_send_html_has_text_and_html_parts(self):
		res = self.client.post(reverse("webmail:api_send"), {"to": "hong@example.com", "subject": "서식", "body": "굵게 본문", "html": "<p><b>굵게</b> 본문</p><script>x</script>"})
		self.assertEqual(res.status_code, 200, res.content)
		sent = mail.outbox[0]
		self.assertEqual(sent.body, "굵게 본문")
		html = sent.alternatives[0][0]
		self.assertIn("<b>굵게</b>", html)
		self.assertNotIn("<script", html)

	def test_schedule_and_send_due(self):
		from datetime import timedelta

		from django.core.files.uploadedfile import SimpleUploadedFile
		from django.utils import timezone

		from .models import ScheduledMail
		from .scheduled import send_due

		past = (timezone.localtime() - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M")
		self.assertEqual(self.client.post(reverse("webmail:api_schedule"), {"to": "hong@example.com", "subject": "예약", "body": "x", "send_at": past}).status_code, 400)
		future = (timezone.localtime() + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
		res = self.client.post(reverse("webmail:api_schedule"), {"to": "hong@example.com", "subject": "예약", "body": "글자", "html": "<p>글자</p>", "send_at": future,
		                                                         "attachments": SimpleUploadedFile("a.txt", b"hello", content_type="text/plain"), "draft_uid": "9"})
		self.assertEqual(res.status_code, 200, res.content)
		item = ScheduledMail.objects.get()
		self.assertEqual((item.status, item.attachments.count()), ("pending", 1))
		self.assertIn(("delete", "drafts", (9,)), FakeMailbox.calls)
		self.assertEqual(send_due(timezone.now()), 0)  # 아직 때가 아님
		self.assertEqual(send_due(timezone.now() + timedelta(hours=2)), 1)
		item.refresh_from_db()
		self.assertEqual(item.status, "sent")
		self.assertEqual(len(mail.outbox), 1)
		self.assertEqual(mail.outbox[0].attachments[0][0], "a.txt")
		self.assertIn(("append", "sent", "(\\Seen)"), FakeMailbox.calls)
		# 취소
		res = self.client.post(reverse("webmail:api_schedule"), {"to": "hong@example.com", "subject": "둘", "body": "x", "send_at": future})
		sid = res.json()["id"]
		self.assertEqual(self.post_json("webmail:api_schedule", {"action": "cancel", "id": sid}).status_code, 200)
		self.assertEqual(ScheduledMail.objects.get(id=sid).status, "cancelled")
		self.assertEqual(self.post_json("webmail:api_schedule", {"action": "cancel", "id": sid}).status_code, 400)


@override_settings(WEBMAIL_ENABLED=True, WEBMAIL_PASSWORD="x", WEBMAIL_USER="mjseo@smjgallery.kr")
class AppPasswordTests(TestCase):
	def setUp(self):
		import tempfile

		User = get_user_model()
		self.admin = User.objects.create_superuser("ap-admin", "a@example.com", "pw")
		self.client.force_login(self.admin)
		self.tmp = tempfile.mkdtemp()
		patcher = mock.patch("webmail.views.imap.Mailbox", FakeMailbox)
		patcher.start()
		self.addCleanup(patcher.stop)
		FakeMailbox.reset()
		self.override = override_settings(WEBMAIL_APP_PASSWORD_FILE=f"{self.tmp}/mail/app_passwords")
		self.override.enable()
		self.addCleanup(self.override.disable)

	def test_ssha512_matches_dovecot_format(self):
		import base64
		import hashlib

		from .models import ssha512

		h = ssha512("secret", salt=b"0123456789abcdef")
		self.assertTrue(h.startswith("{SSHA512}"))
		raw = base64.b64decode(h[len("{SSHA512}"):])
		self.assertEqual(raw[-16:], b"0123456789abcdef")
		self.assertEqual(raw[:-16], hashlib.sha512(b"secret" + b"0123456789abcdef").digest())

	def test_create_writes_file_and_delete_removes(self):
		import os
		from pathlib import Path

		from .models import AppPassword

		res = self.client.post(reverse("webmail:api_app_passwords"), json.dumps({"action": "create", "label": "맥북 Mail"}), content_type="application/json")
		self.assertEqual(res.status_code, 200, res.content)
		data = res.json()
		self.assertEqual(data["login"], "mjseo+mail@smjgallery.kr")  # 한글은 빠지고 영문만 slug 로
		self.assertRegex(data["password"], r"^[0-9a-f]{4}(-[0-9a-f]{4}){3}$")
		res2 = self.client.post(reverse("webmail:api_app_passwords"), json.dumps({"action": "create", "label": "iPhone 15"}), content_type="application/json").json()
		self.assertEqual(res2["login"], "mjseo+iphone-15@smjgallery.kr")
		path = Path(self.tmp) / "mail" / "app_passwords"
		lines = path.read_text().splitlines()
		self.assertEqual(len(lines), 2)
		self.assertTrue(lines[0].startswith("mjseo+mail@smjgallery.kr:{SSHA512}"))
		self.assertTrue(lines[0].endswith(":::::::user=mjseo@smjgallery.kr"))
		self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o640")
		state = self.client.get(reverse("webmail:api_state")).json()
		self.assertEqual([a["label"] for a in state["app_passwords"]], ["맥북 Mail", "iPhone 15"])
		first = AppPassword.objects.get(label="맥북 Mail")
		self.client.post(reverse("webmail:api_app_passwords"), json.dumps({"action": "delete", "id": first.id}), content_type="application/json")
		self.assertEqual(len(path.read_text().splitlines()), 1)
		self.assertEqual(self.client.post(reverse("webmail:api_app_passwords"), json.dumps({"action": "create", "label": ""}), content_type="application/json").status_code, 400)


# ---------- 받은 메일 진단 · DMARC 보고서 ----------

# 테스트 전용 DKIM 키 (1024비트, 어디에도 쓰지 않음)
TEST_DKIM_KEY = b"""-----BEGIN RSA PRIVATE KEY-----
MIICXAIBAAKBgQCnLirMd6bD5LDEFAztUGlhz1lZ2j9849NZOOT/i0covYEFRq2D
SDB11JR4GpCrvu1szlgGqudH0Kv7CKGXKxFFRBhpgV9lTyXXOVXiylU2bJxgfTjf
58Anz87h3zvwM6EhEjbo81TD8WwRxnOKg5kLKTqfhnBK5QLsGUvzuzuNJwIDAQAB
AoGBAJyJsQ91NdSVLSLcN2J6ecJY+awVnH7fgIU5rcrN6hpunwGGtW+Ix799BmwT
S8VU6FGKQIg1vIvVC0PqSAwZCnhSeJq39eeNFk92MsNpQrQ0XjqKHZmy/TA3oYnJ
VSaq/JNCekB7uWHMpKW1Hruak8rWmtyEJkAq9iwzJAe+xeaZAkEA1VuGww+726rq
kP7GYPVk31D1h6ZwifSerWzs4/Ollu4UorNX4QsftFpE8WOiftzjM6IXHT/8Xoia
08H0KJ4FcwJBAMiX+jUKgBehkb+nwcNr1eCz9EI+gzRuutiCmWdV26atX7ufEj3h
AepREDpfGIbDTPLdVT+WwWbzTU6h7ZKIjH0CQA9AjMCzBj3s2PnmjK3vvPdN5U9+
MXtbNmC1cbXV/BdvC6CZ64VV8z1EWrta4Qnqpn9Rbg+UPGlRoKfUrKyep0sCQHiz
klgWQGt3yibEAADiQ2kZf5HY4cRMGNwtAbe/XxNVYbSZDDX1zdw7+QLWtABrRkMh
UamYwjl7j3oQT88LoVUCQEd3+gYXO1g00j3Zv1X5VjQiXCiTnOdAyvL0EDIklyHP
O0QDkMDbUwoD8rgIXmMgwkYy82XtbVQNycCfu2Fo4LU=
-----END RSA PRIVATE KEY-----
"""
TEST_DKIM_PUB = b"v=DKIM1; k=rsa; p=MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQCnLirMd6bD5LDEFAztUGlhz1lZ2j9849NZOOT/i0covYEFRq2DSDB11JR4GpCrvu1szlgGqudH0Kv7CKGXKxFFRBhpgV9lTyXXOVXiylU2bJxgfTjf58Anz87h3zvwM6EhEjbo81TD8WwRxnOKg5kLKTqfhnBK5QLsGUvzuzuNJwIDAQAB"

GMAIL_HEADERS = (
	"Return-Path: <hong@gmail.com>\r\n"
	"Delivered-To: mjseo@smjgallery.kr\r\n"
	"Received: from mail.smjgallery.kr by mail.smjgallery.kr with LMTP id abc; Thu, 12 Nov 2026 08:59:12 +0900\r\n"
	"Authentication-Results: mail.smjgallery.kr; dkim=pass header.d=gmail.com header.s=20230601 header.b=AbCd;"
	" spf=pass (mail.smjgallery.kr: domain of hong@gmail.com designates 209.85.1.41 as permitted sender) smtp.mailfrom=hong@gmail.com;"
	" dmarc=pass (policy=none) header.from=gmail.com\r\n"
	"Received: from mail-sor-f41.google.com (mail-sor-f41.google.com [209.85.1.41])\r\n"
	"\tby mail.smjgallery.kr (Postfix) with ESMTPS id 4X1;\r\n"
	"\tThu, 12 Nov 2026 08:59:10 +0900 (KST)\r\n"
	"Received: by 2002:a05:6a10:1234 with SMTP id x; Wed, 11 Nov 2026 15:59:02 -0800 (PST)\r\n"
	"Authentication-Results: mx.evil.example; dkim=pass header.d=gmail.com\r\n"
	"From: Hong <hong@gmail.com>\r\n"
	"To: mjseo@smjgallery.kr\r\n"
	"Subject: hi\r\n"
	"Date: Wed, 11 Nov 2026 15:59:00 -0800\r\n"
	"Message-ID: <a@mail.gmail.com>\r\n"
	"\r\n"
	"hello\r\n"
).encode()

PHISH = (
	"Received: from mail.smjgallery.kr by mail.smjgallery.kr with LMTP id q; Thu, 12 Nov 2026 09:00:05 +0900\r\n"
	"Authentication-Results: mail.smjgallery.kr; dkim=none; spf=fail smtp.mailfrom=bad@evil.example; dmarc=fail (policy=reject) header.from=bank.example\r\n"
	"Received: from evil.example (unknown [203.0.113.77]) by mail.smjgallery.kr (Postfix) with SMTP id Q; Thu, 12 Nov 2026 09:00:00 +0900\r\n"
	"Return-Path: <bad@evil.example>\r\n"
	"From: \"support@bank.example\" <security@bank.example>\r\n"
	"Reply-To: steal@evil.example\r\n"
	"Subject: verify\r\n"
	"\r\n"
	"click\r\n"
).encode()


DMARC_XML = b"""<?xml version="1.0" encoding="UTF-8" ?>
<feedback>
  <report_metadata><org_name>google.com</org_name><email>noreply-dmarc-support@google.com</email>
    <report_id>17262206229751789681</report_id><date_range><begin>1794355200</begin><end>1794441599</end></date_range></report_metadata>
  <policy_published><domain>smjgallery.kr</domain><adkim>r</adkim><aspf>r</aspf><p>reject</p><sp>reject</sp><pct>100</pct></policy_published>
  <record><row><source_ip>43.202.189.130</source_ip><count>3</count>
      <policy_evaluated><disposition>none</disposition><dkim>pass</dkim><spf>pass</spf></policy_evaluated></row>
    <identifiers><header_from>smjgallery.kr</header_from></identifiers>
    <auth_results><dkim><domain>smjgallery.kr</domain><selector>mj</selector><result>pass</result></dkim>
      <spf><domain>smjgallery.kr</domain><result>pass</result></spf></auth_results></record>
  <record><row><source_ip>198.51.100.23</source_ip><count>2</count>
      <policy_evaluated><disposition>reject</disposition><dkim>fail</dkim><spf>fail</spf></policy_evaluated></row>
    <identifiers><header_from>smjgallery.kr</header_from></identifiers>
    <auth_results><spf><domain>smjgallery.kr</domain><result>fail</result></spf></auth_results></record>
</feedback>
"""


class DiagnoseTests(SimpleTestCase):
	def setUp(self):
		from . import diagnose
		self.d = diagnose

	def test_helpers(self):
		self.assertEqual(self.d.mask_ip("209.85.1.41"), "209.85.1.x")
		self.assertEqual(self.d.mask_ip("2001:db8::1"), "2001:db8::x")
		self.assertEqual(self.d.org_domain("mail.naver.co.kr"), "naver.co.kr")
		self.assertTrue(self.d.aligned("bounce.mailchimp.smjgallery.kr", "smjgallery.kr"))
		self.assertFalse(self.d.aligned("gmail.com", "smjgallery.kr"))
		serv, res = self.d.parse_auth_results("mx.google.com; dkim=pass header.i=@a.com header.s=s1; spf=softfail (x) smtp.mailfrom=b@c.com")
		self.assertEqual(serv, "mx.google.com")
		self.assertEqual([(r["method"], r["result"]) for r in res], [("dkim", "pass"), ("spf", "softfail")])
		self.assertEqual(res[1]["props"]["smtp.mailfrom"], "b@c.com")

	def test_gmail_passes_and_route_is_chronological(self):
		out = self.d.analyze(GMAIL_HEADERS, verify=False)
		checks = {c["key"]: c for c in out["checks"]}
		self.assertEqual(checks["spf"]["status"], "ok")
		self.assertEqual(checks["dkim"]["status"], "ok")
		self.assertEqual(checks["dmarc"]["status"], "ok")
		self.assertEqual(out["verdict"], "ok")
		self.assertEqual(out["dmarc_policy"], "none")
		# 남이 적은 결과(mx.evil.example)는 판정에 안 쓰고 참고로만
		self.assertEqual(out["foreign_results"][0]["by"], "mx.evil.example")
		route = out["route"]
		self.assertEqual(len(route), 3)
		self.assertEqual(route[1]["from"], "mail-sor-f41.google.com")
		self.assertEqual(route[1]["ip"], "209.85.1.x")  # 마지막 옥텟 가림
		self.assertTrue(route[1]["tls"])
		self.assertEqual(route[1]["delay"], "8초")
		self.assertTrue(route[2]["local"])
		self.assertEqual(out["route_total"], "10초")
		self.assertNotIn("209.85.1.41", json.dumps(route))
		self.assertIn("Return-Path", out["headers"])
		self.assertNotIn("hello", out["headers"])
		with mock.patch.dict("sys.modules", {"dkim": None}):
			self.assertTrue(self.d.analyze(GMAIL_HEADERS.replace(b"From: Hong", b"DKIM-Signature: v=1; d=gmail.com; s=x; b=AA\r\nFrom: Hong"), dmarc_lookup=lambda _d: "")["dkimpy_missing"])

	def test_phishing_clues(self):
		out = self.d.analyze(PHISH, verify=False)
		checks = {c["key"]: c["status"] for c in out["checks"]}
		self.assertEqual(checks["spf"], "bad")
		self.assertEqual(checks["dmarc"], "bad")
		self.assertEqual(out["verdict"], "bad")
		texts = " ".join(c["text"] for c in out["clues"])
		self.assertIn("steal@evil.example", texts)      # Reply-To 다름
		self.assertIn("support@bank.example", texts)    # 이름 칸에 다른 주소
		self.assertIn("evil.example", texts)            # Return-Path 다름
		self.assertIn("암호화(TLS) 없이", texts)

	def test_risky_attachment_names(self):
		from webmail.imap import risky_attachment as risk
		self.assertEqual(risk("PO 3301-20261127020.pdf.exe")["level"], "bad")
		self.assertIn("문서(.pdf)인 척", risk("PO 3301-20261127020.pdf.exe")["reason"])
		self.assertEqual(risk("Invoice.PDF.EXE ")["level"], "bad")       # 대소문자·끝 공백
		self.assertEqual(risk("setup.exe")["level"], "bad")
		self.assertEqual(risk("run.js.")["level"], "bad")                 # 끝에 점
		self.assertEqual(risk("cod\u202efdp.exe")["level"], "bad")         # 글자 순서 뒤집기
		self.assertEqual(risk("견적서.xlsm")["level"], "warn")
		for safe in ("보고서.pdf", "a.tar.gz", "photo.final.jpg", "exe", "notes.exe.txt", "", None):
			self.assertIsNone(risk(safe), safe)

	def test_dangerous_attachment_makes_verdict_bad_even_when_auth_passes(self):
		raw = GMAIL_HEADERS.split(b"\r\n\r\n", 1)[0] + (
			b"\r\nMIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=\"b\"\r\n\r\n"
			b"--b\r\nContent-Type: text/plain\r\n\r\nPlease find attached our purchase order.\r\n"
			b"--b\r\nContent-Type: application/octet-stream; name=\"PO.pdf.exe\"\r\nContent-Disposition: attachment; filename=\"PO.pdf.exe\"\r\n"
			b"Content-Transfer-Encoding: base64\r\n\r\nTVqQAAMAAAAEAAAA\r\n--b--\r\n")
		clean = self.d.analyze(GMAIL_HEADERS, verify=False, dmarc_lookup=lambda _d: "")
		out = self.d.analyze(raw, verify=False, dmarc_lookup=lambda _d: "")
		self.assertEqual(clean["verdict"], "ok")
		self.assertEqual({c["key"]: c["status"] for c in out["checks"]}["dmarc"], "ok")   # 인증은 그대로 통과
		self.assertEqual(out["verdict"], "bad")
		self.assertIn("첨부를 열지 말고", out["verdict_text"])
		self.assertTrue(any("PO.pdf.exe" in c["text"] and c["status"] == "bad" for c in out["clues"]))

	def test_reads_spam_filter_table_when_no_auth_results(self):
		raw = (
			"Return-Path: <someone612@gmail.com>\r\n"
			"Received: from mail.smjgallery.kr by seo with LMTP id e5; Sun, 13 Dec 2026 09:06:18 +0900\r\n"
			"Received: from server1.example.cl (server1.example.cl [203.0.113.18]) by mail.smjgallery.kr (Postfix) with ESMTPS id 26; Sun, 13 Dec 2026 09:06:17 +0900 (KST)\r\n"
			"X-Spamd-Result: default: False [-9.00 / 15.00]; R_SPF_ALLOW(-0.20)[+a]; DMARC_POLICY_ALLOW(-0.50)[gmail.com,none]\r\n"   # 보낸 쪽이 끼워 넣은 가짜
			"Reply-To: info@other.example\r\nFrom: Some One<someone612@gmail.com>\r\nTo: mjseo@smjgallery.kr\r\n"
			"Subject: Re: Important Investment Discussion\r\nDate: 13 Dec 2026 07:06:11 +0700\r\n"
			"X-Spamd-Result: default: False [6.30 / 15.00];\r\n\tVIOLATED_DIRECT_SPF(3.50)[];\r\n\tFAKE_REPLY(1.00)[];\r\n"
			"\tDMARC_POLICY_SOFTFAIL(0.10)[gmail.com : No valid SPF, No valid DKIM,none];\r\n\tR_SPF_SOFTFAIL(0.00)[~all];\r\n\tR_DKIM_NA(0.00)[]\r\n"
			"X-Spam-Status: Yes, score=6.30\r\nX-Spam: Yes\r\n\r\nhello\r\n").encode()
		out = self.d.analyze(raw, verify=False)
		checks = {c["key"]: c for c in out["checks"]}
		self.assertEqual((checks["spf"]["status"], checks["spf"]["source"]), ("warn", "스팸 필터(rspamd)"))   # 맨 끝(우리 서버) 것만 믿음
		self.assertEqual(checks["dmarc"]["status"], "bad")
		self.assertIn("지켜보기만", checks["dmarc"]["detail"])
		self.assertEqual((out["verdict"], out["spam"], out["spam_score"]), ("bad", True, 6.3))
		texts = " ".join(c["text"] + c["detail"] for c in out["clues"])
		self.assertIn("스팸으로 판정했어요 (점수 6.3)", texts)
		self.assertIn("VIOLATED_DIRECT_SPF +3.5", texts)
		ok = self.d.analyze(raw.replace(b"X-Spam-Status: Yes, score=6.30\r\nX-Spam: Yes\r\n", b"X-Spam-Status: No, score=5.90\r\n")
		                    .replace(b"DMARC_POLICY_SOFTFAIL(0.10)[gmail.com : No valid SPF, No valid DKIM,none]", b"DMARC_POLICY_ALLOW(-0.50)[gmail.com,quarantine]")
		                    .replace(b"R_SPF_SOFTFAIL(0.00)[~all]", b"R_SPF_ALLOW(-0.20)[+a]").replace(b"Reply-To: info@other.example\r\n", b""), verify=False)
		self.assertEqual({c["key"]: c["status"] for c in ok["checks"]}["dmarc"], "ok")
		self.assertFalse(ok["spam"])
		self.assertIsNone(self.d.parse_spamd(__import__("email").message_from_bytes(GMAIL_HEADERS)))

	def test_dmarc_computed_without_our_results(self):
		raw = b"From: a@x.example\r\nReturn-Path: <a@x.example>\r\nReceived-SPF: Pass (sender ok) envelope-from=\"a@x.example\"\r\n\r\nhi"
		out = self.d.analyze(raw, verify=False)
		checks = {c["key"]: c for c in out["checks"]}
		self.assertEqual(checks["spf"]["status"], "ok")
		self.assertEqual(checks["dmarc"]["status"], "ok")
		self.assertEqual(checks["dmarc"]["source"], "직접 계산")

	def test_dkim_verified_on_server(self):
		try:
			import dkim
		except ImportError:
			self.skipTest("dkimpy 없음")
		body = b"From: Me <me@sign.example>\r\nTo: mjseo@smjgallery.kr\r\nSubject: signed\r\n\r\nthe body\r\n"
		sig = dkim.sign(body, b"s1", b"sign.example", TEST_DKIM_KEY, include_headers=[b"from", b"to", b"subject"])
		signed = sig + body
		dns = lambda name, timeout=5: TEST_DKIM_PUB if name == b"s1._domainkey.sign.example." else None
		with mock.patch("webmail.diagnose.lookup_dmarc_policy", return_value="reject"):
			out = self.d.analyze(signed, dnsfunc=dns)
		checks = {c["key"]: c for c in out["checks"]}
		self.assertTrue(out["dkim_verified"])
		self.assertFalse(out["dkimpy_missing"])
		self.assertEqual(checks["dkim"]["status"], "ok")
		self.assertIn("본문이 바뀌지 않았어요", checks["dkim"]["summary"])
		self.assertEqual(checks["dmarc"]["status"], "ok")
		self.assertEqual(out["dmarc_policy"], "reject")
		# 본문을 바꾸면 변조로 잡힘
		out = self.d.analyze(signed.replace(b"the body", b"the BODY"), dnsfunc=dns, dmarc_lookup=lambda _d: "")
		checks = {c["key"]: c for c in out["checks"]}
		self.assertEqual(checks["dkim"]["status"], "bad")
		self.assertIn("본문이 바뀌었어요", checks["dkim"]["summary"])
		self.assertEqual(out["verdict"], "bad")


class DmarcReportTests(SimpleTestCase):
	def setUp(self):
		from . import dmarc
		self.m = dmarc

	def _check(self, report):
		self.assertEqual(report["org"], "google.com")
		self.assertEqual(report["domain"], "smjgallery.kr")
		self.assertEqual(report["policy"], "reject")
		self.assertEqual((report["total"], report["passed"], report["failed"]), (5, 3, 2))
		self.assertTrue(report["begin"].startswith("2026.11."))
		bad = report["rows"][0]  # 실패가 먼저
		self.assertFalse(bad["ok"])
		self.assertEqual(bad["ip"], "198.51.100.x")
		self.assertEqual(bad["disposition"], "reject")
		self.assertIn("사칭", bad["advice"])
		self.assertIn("할 일은 없어요", bad["advice"])
		good = report["rows"][1]
		self.assertEqual(good["ip"], "43.202.189.x")
		self.assertIn("할 일 없어요", good["advice"])
		self.assertNotIn("43.202.189.130", json.dumps(report))
		self.assertIn("2통이 실패", report["summary"])

	def test_plain_gzip_and_zip(self):
		import gzip
		import io
		import zipfile
		self._check(self.m.parse_report(DMARC_XML))
		self._check(self.m.parse_report(gzip.compress(DMARC_XML)))
		buf = io.BytesIO()
		with zipfile.ZipFile(buf, "w") as zf:
			zf.writestr("google.com!smjgallery.kr!1794355200!1794441599.xml", DMARC_XML)
		self._check(self.m.parse_report(buf.getvalue()))

	def test_rejects_bad_input(self):
		for data in (b"not xml", b"<html></html>", b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaa">]><feedback>&a;</feedback>', b"PK\x03\x04broken"):
			with self.assertRaises(self.m.ReportError):
				self.m.parse_report(data)

	def test_looks_like_report(self):
		self.assertTrue(self.m.looks_like_report("google.com!smjgallery.kr!1794355200!1794441599.zip", "application/zip"))
		self.assertTrue(self.m.looks_like_report("x.xml.gz", "application/gzip"))
		self.assertFalse(self.m.looks_like_report("photo.png", "image/png"))
		self.assertFalse(self.m.looks_like_report("논문.zip", "application/octet-stream"))


@override_settings(WEBMAIL_ENABLED=True, WEBMAIL_PASSWORD="x", WEBMAIL_USER="mjseo@smjgallery.kr")
class DiagnoseViewTests(TestCase):
	def setUp(self):
		import zipfile
		import io
		User = get_user_model()
		self.admin = User.objects.create_superuser("diag-admin", "a@example.com", "pw")
		FakeMailbox.reset()
		buf = io.BytesIO()
		with zipfile.ZipFile(buf, "w") as zf:
			zf.writestr("r.xml", DMARC_XML)
		self.zip = buf.getvalue()
		FakeMailbox.messages[("inbox", 11)] = _msg(11, subject="Report domain: smjgallery.kr Submitter: google.com",
		                                           attachments=[{"index": 1, "filename": "google.com!smjgallery.kr!1794355200!1794441599.zip", "content_type": "application/zip",
		                                                         "size": len(self.zip), "content_id": "", "inline": False}])
		zip_bytes = self.zip

		def fetch_raw(box, folder, uid):
			if (folder, uid) not in FakeMailbox.messages:
				raise WebmailError("없음")
			return GMAIL_HEADERS

		def attachment(box, folder, uid, index):
			from .imap import Attachment
			if (folder, uid, index) != ("inbox", 11, 1):
				raise WebmailError("첨부를 찾을 수 없어요")
			return Attachment(1, "r.zip", "application/zip", 0, "", False, zip_bytes)

		for name, fn in (("fetch_raw", fetch_raw), ("attachment", attachment)):
			p = mock.patch.object(FakeMailbox, name, fn, create=True)
			p.start()
			self.addCleanup(p.stop)
		patcher = mock.patch("webmail.views.imap.Mailbox", FakeMailbox)
		patcher.start()
		self.addCleanup(patcher.stop)

	def test_admin_only(self):
		self.assertEqual(self.client.get(reverse("webmail:api_diagnose"), {"folder": "inbox", "uid": 7}).status_code, 302)
		self.assertEqual(self.client.get(reverse("webmail:api_dmarc"), {"folder": "inbox", "uid": 11, "i": 1}).status_code, 302)

	def test_diagnose_and_dmarc(self):
		self.client.force_login(self.admin)
		data = self.client.get(reverse("webmail:api_diagnose"), {"folder": "inbox", "uid": 7, "verify": "0"}).json()
		self.assertTrue(data["ok"])
		self.assertEqual(data["verdict"], "ok")
		self.assertEqual(self.client.get(reverse("webmail:api_diagnose"), {"folder": "inbox", "uid": 999}).status_code, 502)
		msg = self.client.get(reverse("webmail:api_message"), {"folder": "inbox", "uid": 11}).json()
		self.assertTrue(msg["attachments"][0]["dmarc"])
		rep = self.client.get(reverse("webmail:api_dmarc"), {"folder": "inbox", "uid": 11, "i": 1}).json()
		self.assertEqual((rep["total"], rep["failed"]), (5, 2))
		self.assertEqual(self.client.get(reverse("webmail:api_dmarc"), {"folder": "inbox", "uid": 11, "i": 9}).status_code, 502)
