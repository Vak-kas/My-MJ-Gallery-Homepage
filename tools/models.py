import secrets
from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver

from .storage import private_storage


def clip_upload_to(instance, filename):
	# 원래 파일 이름은 DB 에만 두고, 디스크에는 추측할 수 없는 이름으로 저장
	return f"clipboard/{instance.user_id}/{uuid4().hex}"


class ClipItem(models.Model):
	"""계정별 개인 클립보드 항목 (텍스트 / 이미지 / 파일)."""

	KIND_TEXT = "text"
	KIND_IMAGE = "image"
	KIND_FILE = "file"
	KIND_CHOICES = [(KIND_TEXT, "텍스트"), (KIND_IMAGE, "이미지"), (KIND_FILE, "파일")]

	user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="clip_items")
	kind = models.CharField(max_length=10, choices=KIND_CHOICES)
	text = models.TextField(blank=True)
	file = models.FileField(upload_to=clip_upload_to, storage=private_storage, blank=True)
	filename = models.CharField(max_length=255, blank=True)
	mime = models.CharField(max_length=120, blank=True)
	size = models.BigIntegerField(default=0)
	pinned = models.BooleanField(default=False)
	created_at = models.DateTimeField(auto_now_add=True, db_index=True)

	class Meta:
		ordering = ["-pinned", "-created_at", "-id"]

	def __str__(self):
		return f"{self.user_id}:{self.kind}:{self.pk}"


@receiver(post_delete, sender=ClipItem)
def _delete_clip_file(sender, instance, **kwargs):
	if instance.file:
		instance.file.delete(save=False)


def _share_token():
	return secrets.token_urlsafe(24)


def shared_upload_to(instance, filename):
	return f"shared/{instance.token}"


class SharedFile(models.Model):
	"""맡겨두기: 받는 사람이 없을 때 서버에 잠시 올려두고 링크로 내려받는 파일."""

	token = models.CharField(max_length=64, unique=True, default=_share_token)
	file = models.FileField(upload_to=shared_upload_to, storage=private_storage, blank=True)
	name = models.CharField(max_length=255)
	mime = models.CharField(max_length=120, blank=True)
	size = models.BigIntegerField()  # 올릴 전체 크기
	received = models.BigIntegerField(default=0)  # 지금까지 받은 크기
	sha256 = models.CharField(max_length=64, blank=True)
	completed = models.BooleanField(default=False)
	download_count = models.PositiveIntegerField(default=0)
	created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="shared_files")
	created_at = models.DateTimeField(auto_now_add=True)
	expires_at = models.DateTimeField(db_index=True)

	class Meta:
		ordering = ["-created_at", "-id"]

	def __str__(self):
		return f"{self.name} ({self.token[:6]}…)"


@receiver(post_delete, sender=SharedFile)
def _delete_shared_file(sender, instance, **kwargs):
	if instance.file:
		instance.file.delete(save=False)


BASE62 = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"


def short_code(length=6):
	return "".join(secrets.choice(BASE62) for _ in range(length))


class ShortLink(models.Model):
	"""단축 URL: smjgallery.kr/s/<code> → 원래 주소로 이동."""

	code = models.CharField(max_length=16, unique=True)
	target_url = models.URLField(max_length=2000)
	owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="short_links")
	created_at = models.DateTimeField(auto_now_add=True)
	expires_at = models.DateTimeField(null=True, blank=True)
	click_count = models.PositiveIntegerField(default=0)
	last_clicked_at = models.DateTimeField(null=True, blank=True)

	class Meta:
		ordering = ["-created_at", "-id"]

	def __str__(self):
		return f"{self.code} → {self.target_url}"


def _note_id():
	return secrets.token_urlsafe(16)


class SecretNote(models.Model):
	"""1회용 비밀 메모. 내용은 브라우저에서 AES-GCM 으로 암호화되어 오고, 키는 링크의 # 뒤에만 있어 서버는 모름.
	한 번 열리면 암호문을 지우고 열람 시각만 남김."""

	note_id = models.CharField(max_length=32, unique=True, default=_note_id)
	ciphertext = models.TextField(blank=True)  # base64(iv + 암호문)
	label = models.CharField(max_length=60, blank=True)  # 만든 사람만 보는 메모 이름
	created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="secret_notes")
	created_at = models.DateTimeField(auto_now_add=True)
	expires_at = models.DateTimeField()
	opened_at = models.DateTimeField(null=True, blank=True)

	class Meta:
		ordering = ["-created_at", "-id"]

	def __str__(self):
		return f"secret:{self.note_id}"


def _meet_id():
	return secrets.token_urlsafe(9)


class Meeting(models.Model):
	"""팀플 일정 맞추기. 날짜 × 시간 칸 중 각자 되는 칸을 칠함.
	칸 번호 = 날짜 순번 × 하루 칸 수 + 그날 안에서 칸 순번."""

	meet_id = models.CharField(max_length=24, unique=True, default=_meet_id)
	owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="meetings")
	title = models.CharField(max_length=80)
	note = models.CharField(max_length=300, blank=True)
	dates = models.JSONField()  # ["2026-10-12", ...] 정렬됨
	start_min = models.PositiveSmallIntegerField()  # 00:00 부터 몇 분
	end_min = models.PositiveSmallIntegerField()  # 이 시각 전까지
	slot_min = models.PositiveSmallIntegerField(default=30)
	created_at = models.DateTimeField(auto_now_add=True)
	updated_at = models.DateTimeField(auto_now=True)  # 응답이 바뀌어도 갱신 → 화면 자동 새로고침 기준
	expires_at = models.DateTimeField(db_index=True)

	class Meta:
		ordering = ["-created_at", "-id"]

	def __str__(self):
		return f"meet:{self.meet_id} {self.title}"

	def get_absolute_url(self):
		from django.urls import reverse

		return reverse("tools:meet_room", args=[self.meet_id])

	@property
	def slots_per_day(self):
		return (self.end_min - self.start_min) // self.slot_min

	@property
	def slot_count(self):
		return self.slots_per_day * len(self.dates)


class MeetingResponse(models.Model):
	meeting = models.ForeignKey(Meeting, on_delete=models.CASCADE, related_name="responses")
	name = models.CharField(max_length=30)
	key_hash = models.CharField(max_length=64)  # 이 기기에서 고칠 때 쓰는 열쇠(sha256)
	pin_hash = models.CharField(max_length=128, blank=True)  # 다른 기기에서 다시 들어올 때 비밀번호 (선택)
	slots = models.JSONField(default=list)
	created_at = models.DateTimeField(auto_now_add=True)
	updated_at = models.DateTimeField(auto_now=True)

	class Meta:
		ordering = ["created_at", "id"]
		constraints = [models.UniqueConstraint(fields=["meeting", "name"], name="uniq_meeting_response_name")]

	def __str__(self):
		return f"{self.meeting_id}:{self.name}"


class AIUsage(models.Model):
	"""AI 기능 한 번 부를 때마다 한 줄. 입력한 글·결과는 저장하지 않고 토큰 수·어림 비용만."""

	FEATURES = [("qr", "QR 스타일 추천"), ("regex", "정규식 만들기"), ("diff", "글 비교 요약"), ("netcheck", "네트워크 결과 풀이"), ("ocr", "사진 글자 추출"), ("paper", "논문 정리"), ("stdlib", "표준 서재 질문"), ("github", "깃허브 찾기"), ("iq", "IQ 신호 분석"), ("career", "어울리는 직무 추천")]

	user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="ai_usages")
	feature = models.CharField(max_length=20, choices=FEATURES)
	tier = models.CharField(max_length=10, blank=True)
	input_tokens = models.PositiveIntegerField(default=0)
	output_tokens = models.PositiveIntegerField(default=0)
	cost_usd = models.DecimalField(max_digits=10, decimal_places=6, default=0)
	ok = models.BooleanField(default=True)
	created_at = models.DateTimeField(auto_now_add=True, db_index=True)

	class Meta:
		ordering = ["-created_at", "-id"]

	def __str__(self):
		return f"{self.feature} {self.user_id} ${self.cost_usd}"


class SavedPaper(models.Model):
	"""논문 찾기의 '내 논문함' — 계정별로 담아 둔 논문 (검색 결과 그대로 data 에)."""

	STATUS_TODO = "todo"
	STATUS_READING = "reading"
	STATUS_DONE = "done"
	STATUS_CHOICES = [(STATUS_TODO, "읽을 것"), (STATUS_READING, "읽는 중"), (STATUS_DONE, "다 읽음")]

	user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="saved_papers")
	key = models.CharField(max_length=255)  # doi / arxiv:번호 / OpenAlex 번호 — 같은 논문을 두 번 담지 않게
	data = models.JSONField(default=dict)
	status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_TODO)
	starred = models.BooleanField(default=False)
	note = models.TextField(blank=True)
	created_at = models.DateTimeField(auto_now_add=True)
	updated_at = models.DateTimeField(auto_now=True)

	class Meta:
		ordering = ["-starred", "-created_at", "-id"]
		constraints = [models.UniqueConstraint(fields=["user", "key"], name="unique_saved_paper")]

	def __str__(self):
		return f"{self.user_id}:{self.key}"


def stddoc_upload_to(instance, filename):
	return f"stdlib/{instance.user_id}/{uuid4().hex}.pdf"


class StdDoc(models.Model):
	"""표준 서재(VIP)의 문서 한 개. 올린 사람만 볼 수 있음 (IEEE 등 저작권 문서라 다른 사람에게 보여 주지 않음)."""

	STATUS_PROCESSING = "processing"
	STATUS_READY = "ready"
	STATUS_ERROR = "error"
	STATUS_CHOICES = [(STATUS_PROCESSING, "나누는 중"), (STATUS_READY, "준비됨"), (STATUS_ERROR, "실패")]

	user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="std_docs")
	title = models.CharField(max_length=200)
	file = models.FileField(upload_to=stddoc_upload_to, storage=private_storage)
	filename = models.CharField(max_length=255, blank=True)
	size = models.BigIntegerField(default=0)
	pages = models.PositiveIntegerField(default=0)
	chunks = models.PositiveIntegerField(default=0)
	status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_PROCESSING)
	progress = models.PositiveSmallIntegerField(default=0)  # 0~100
	error = models.CharField(max_length=300, blank=True)
	created_at = models.DateTimeField(auto_now_add=True)
	updated_at = models.DateTimeField(auto_now=True)

	class Meta:
		ordering = ["-created_at", "-id"]

	def __str__(self):
		return f"{self.user_id}:{self.title}"


class StdChunk(models.Model):
	"""표준 문서의 한 조각 — 절(clause) 하나 또는 긴 절의 일부, 표·그림 제목."""

	KIND_CLAUSE = "clause"
	KIND_TABLE = "table"
	KIND_FIGURE = "figure"

	doc = models.ForeignKey(StdDoc, on_delete=models.CASCADE, related_name="parts")
	order = models.PositiveIntegerField()
	kind = models.CharField(max_length=8, default=KIND_CLAUSE)
	clause = models.CharField(max_length=40, blank=True)  # 36.3.12.11 / Z.2 / Table 36-30
	title = models.CharField(max_length=300, blank=True)
	page = models.PositiveIntegerField(default=1)  # PDF 쪽 번호 (1부터)
	text = models.TextField()

	class Meta:
		ordering = ["doc_id", "order"]
		indexes = [models.Index(fields=["doc", "clause"])]


@receiver(post_delete, sender=StdDoc)
def _delete_std_file(sender, instance, **kwargs):
	if instance.file:
		instance.file.delete(save=False)


def _paste_id():
	return secrets.token_urlsafe(9)


class Paste(models.Model):
	"""코드 붙여넣기 공유. 만들기는 회원, 링크가 있으면 누구나 봄 (목록·검색에는 안 나옴)."""

	paste_id = models.CharField(max_length=24, unique=True, default=_paste_id)
	owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="pastes")
	title = models.CharField(max_length=100, blank=True)
	language = models.CharField(max_length=30, default="auto")
	content = models.TextField()
	size = models.PositiveIntegerField(default=0)  # UTF-8 바이트
	forked_from = models.CharField(max_length=24, blank=True)
	view_count = models.PositiveIntegerField(default=0)
	created_at = models.DateTimeField(auto_now_add=True)
	expires_at = models.DateTimeField(null=True, blank=True, db_index=True)  # 비어 있으면 지울 때까지

	class Meta:
		ordering = ["-created_at", "-id"]

	def __str__(self):
		return f"paste:{self.paste_id}"


def _hook_id():
	return secrets.token_urlsafe(12)


class HookBin(models.Model):
	"""웹훅·요청 확인기 주소 하나. /hook/<bin_id> 로 오는 요청을 모두 기록해 만든 사람에게 보여줌."""

	RESPONSE_TYPES = [("json", "JSON"), ("text", "글")]

	bin_id = models.CharField(max_length=32, unique=True, default=_hook_id)
	owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="hook_bins")
	name = models.CharField(max_length=60, blank=True)
	response_status = models.PositiveSmallIntegerField(default=200)
	response_type = models.CharField(max_length=10, choices=RESPONSE_TYPES, default="json")
	response_body = models.TextField(blank=True, default='{"ok": true}')
	request_count = models.PositiveIntegerField(default=0)  # 지금까지 받은 수 (지운 것 포함)
	created_at = models.DateTimeField(auto_now_add=True)
	expires_at = models.DateTimeField(db_index=True)

	class Meta:
		ordering = ["-created_at", "-id"]

	def __str__(self):
		return f"hook:{self.bin_id}"


class HookRequest(models.Model):
	bin = models.ForeignKey(HookBin, on_delete=models.CASCADE, related_name="requests")
	method = models.CharField(max_length=12)
	path = models.CharField(max_length=500, blank=True)  # /hook/<id> 뒤에 붙은 부분
	query = models.TextField(blank=True)
	headers = models.JSONField(default=list)  # [[이름, 값], ...] 받은 순서대로
	body = models.TextField(blank=True)
	body_base64 = models.BooleanField(default=False)  # 글자가 아니면 base64 로 저장
	body_size = models.PositiveIntegerField(default=0)  # 실제 받은 크기
	truncated = models.BooleanField(default=False)
	content_type = models.CharField(max_length=200, blank=True)
	ip = models.GenericIPAddressField(null=True, blank=True)
	created_at = models.DateTimeField(auto_now_add=True, db_index=True)

	class Meta:
		ordering = ["-id"]


class SpecDoc(models.Model):
	"""3GPP 본문 검색용 규격 한 개 (공식 zip 을 받아 절 단위로 나눠 둠). 문서 파일은 저장하지 않음."""

	STATUS_PENDING = "pending"
	STATUS_PROCESSING = "processing"
	STATUS_READY = "ready"
	STATUS_ERROR = "error"
	STATUS_CHOICES = [(STATUS_PENDING, "기다리는 중"), (STATUS_PROCESSING, "받는 중"), (STATUS_READY, "준비됨"), (STATUS_ERROR, "실패")]

	number = models.CharField(max_length=16, unique=True)  # 38.331 / 38.101-5
	kind = models.CharField(max_length=2, default="TS")
	title = models.CharField(max_length=300, blank=True)
	version = models.CharField(max_length=16, blank=True)  # 나눠 둔 버전
	release = models.CharField(max_length=4, blank=True)
	zip_url = models.URLField(max_length=300, blank=True)
	status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_PENDING)
	progress = models.PositiveSmallIntegerField(default=0)
	chunks = models.PositiveIntegerField(default=0)
	error = models.CharField(max_length=300, blank=True)
	indexed_at = models.DateTimeField(null=True, blank=True)
	updated_at = models.DateTimeField(auto_now=True)

	class Meta:
		ordering = ["number"]

	def __str__(self):
		return f"{self.kind} {self.number} {self.version}"


class SpecChunk(models.Model):
	"""규격의 한 조각 — 절 본문(긴 절은 여러 조각), 표, ASN.1 블록, 그림 제목."""

	KIND_CLAUSE = "clause"
	KIND_TABLE = "table"
	KIND_ASN1 = "asn1"

	doc = models.ForeignKey(SpecDoc, on_delete=models.CASCADE, related_name="parts")
	order = models.PositiveIntegerField()
	kind = models.CharField(max_length=8, default=KIND_CLAUSE)
	clause = models.CharField(max_length=40, blank=True)  # 절 번호 6.3.2 / A.1
	title = models.CharField(max_length=300, blank=True)  # 절 제목 또는 표 제목
	text = models.TextField()

	class Meta:
		ordering = ["doc_id", "order"]
		indexes = [models.Index(fields=["doc", "clause"])]
