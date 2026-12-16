from django.db import models


class BasicInfo(models.Model):
    profile_image = models.ImageField(
        upload_to="profile/",
        blank=True,
        null=True
    )

    korean_name = models.CharField(max_length=50)
    english_name = models.CharField(max_length=100, blank=True)

    profile_badge = models.CharField(max_length=255, blank=True)
    affiliation = models.CharField(max_length=200, blank=True)

    headline = models.CharField(max_length=255, blank=True)
    bio = models.TextField(blank=True)

    interests = models.TextField(blank=True)
    keywords = models.TextField(blank=True)

    # location = models.CharField(max_length=100, blank=True)

    is_visible = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def interest_list(self):
        return [item.strip() for item in self.interests.split(",") if item.strip()]

    def keyword_list(self):
        return [item.strip() for item in self.keywords.split(",") if item.strip()]

    def __str__(self):
        return self.korean_name
    


class Contact(models.Model):
    CONTACT_TYPE_CHOICES = [
        ("email", "Email"),
        ("phone", "Phone"),
        ("address", "Address"),
    ]

    contact_type = models.CharField(
        max_length=20,
        choices=CONTACT_TYPE_CHOICES
    )

    label = models.CharField(max_length=100, blank=True)
    value = models.TextField()

    is_visible = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "id"]

    def __str__(self):
        return f"{self.label} - {self.value}"
    

class Link(models.Model):
    PLATFORM_CHOICES = [
        ("github", "GitHub"),
        ("velog", "Velog"),
        ("tistory", "Tistory"),
        ("linkedin", "LinkedIn"),
        ("notion", "Notion"),
        ("scholar", "Google Scholar"),
        ("youtube", "YouTube"),
        ("instagram", "Instagram"),
        ("x", "X"),
        ("website", "Website"),
        ("other", "Other"),
    ]

    platform = models.CharField(max_length=30, choices=PLATFORM_CHOICES)
    label = models.CharField(max_length=100, blank=True)
    url = models.URLField()
    description = models.CharField("설명", max_length=200, blank=True)  # 비우면 플랫폼별 기본 문구

    is_visible = models.BooleanField(default=True)
    is_primary = models.BooleanField(default=False)
    order = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "id"]

    def __str__(self):
        return f"{self.get_platform_display()} - {self.url}"


class Education(models.Model):
    STATUS_CHOICES = [
        ("enrolled", "재학중"),
        ("graduated", "졸업"),
        ("admitted", "입학예정"),
    ]

    DEGREE_CHOICES = [
        ("none", "해당없음"),
        ("bachelor", "학부"),
        ("master", "석사"),
        ("phd", "박사"),
    ]

    school_name = models.CharField(max_length=200)
    major = models.CharField(max_length=200)
    degree = models.CharField(max_length=20, choices=DEGREE_CHOICES, default="none")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="graduated")
    
    start_date = models.DateField(blank=True, null=True)  # 입학일
    end_date = models.DateField(blank=True, null=True)    # 졸업일
    
    gpa = models.CharField(max_length=20, blank=True)      # 학점 ("4.098 / 4.5" 처럼 11자 넘는 값도 있음)
    description = models.TextField(blank=True)

    is_visible = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "-start_date", "id"]

    def __str__(self):
        return f"{self.school_name} - {self.major}"


class Internship(models.Model):
    country = models.CharField(max_length=100, blank=True)
    company_name = models.CharField(max_length=200)
    department = models.CharField(max_length=200, blank=True)
    position = models.CharField(max_length=200, blank=True)
    
    start_date = models.DateField(blank=True, null=True)
    end_date = models.DateField(blank=True, null=True)
    is_current = models.BooleanField(default=False)
    
    description = models.TextField(blank=True)

    is_visible = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "-start_date", "id"]

    def __str__(self):
        return f"{self.company_name} - {self.country}" if self.country else self.company_name


class Research(models.Model):
    lab_name = models.CharField(max_length=200, blank=True)
    project_name = models.CharField(max_length=200)
    role = models.CharField(max_length=200, blank=True)  # 학부연구생, 대학원생 등
    
    start_date = models.DateField(blank=True, null=True)
    end_date = models.DateField(blank=True, null=True)
    is_current = models.BooleanField(default=False)
    
    output = models.TextField(blank=True)  # 논문, 특허 등
    description = models.TextField(blank=True)

    is_visible = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "-start_date", "id"]

    def __str__(self):
        return f"{self.lab_name} - {self.project_name}"


class Leadership(models.Model):
    organization_name = models.CharField(max_length=200)
    position = models.CharField(max_length=200)
    
    start_date = models.DateField(blank=True, null=True)
    end_date = models.DateField(blank=True, null=True)
    is_current = models.BooleanField(default=False)
    
    description = models.TextField(blank=True)

    is_visible = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "-start_date", "id"]

    def __str__(self):
        return f"{self.organization_name} - {self.position}"


class Teaching(models.Model):
    ROLE_CHOICES = [
        ("ta", "TA / Assistant"),
        ("instructor", "강사"),
        ("professor", "멘토"),
        ("curriculum", "교재개발"),
    ]

    course_name = models.CharField(max_length=200)
    institution = models.CharField(max_length=200)
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default="ta")

    start_date = models.DateField(blank=True, null=True)
    end_date = models.DateField(blank=True, null=True)
    is_current = models.BooleanField(default=False)
    
    year = models.IntegerField(blank=True, null=True)  # 연도
    semester = models.CharField(max_length=10, blank=True)  # 1학기, 2학기
    
    description = models.TextField(blank=True)

    is_visible = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "-year", "id"]

    def __str__(self):
        return f"{self.course_name} - {self.get_role_display()}"


class Certification(models.Model):
    name = models.CharField(max_length=200)
    issuer = models.CharField(max_length=200, blank=True)
    score = models.CharField(max_length=80, blank=True)

    acquired_date = models.DateField(blank=True, null=True)
    expiration_date = models.DateField(blank=True, null=True)

    credential_id = models.CharField(max_length=120, blank=True)
    url = models.URLField(blank=True)
    description = models.TextField(blank=True)

    attachment = models.FileField(upload_to="certification/", blank=True, null=True)
    preview_image = models.ImageField(upload_to="certification/previews/", blank=True, null=True)

    is_visible = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "-acquired_date", "id"]

    def __str__(self):
        return self.name


class Project(models.Model):
    PROJECT_TYPE_CHOICES = [
        ("research", "연구"),
        ("personal", "개인"),
        ("team", "팀 프로젝트"),
    ]
    STATUS_CHOICES = [
        ("in_progress", "진행중"),
        ("completed", "완료"),
        ("on_hold", "보류"),
    ]

    title = models.CharField(max_length=200)
    subtitle = models.CharField(max_length=300, blank=True)
    project_type = models.CharField(max_length=20, choices=PROJECT_TYPE_CHOICES, default="team")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="in_progress")
    thumbnail = models.ImageField(upload_to="project/", blank=True, null=True)
    detail_image_1 = models.ImageField(upload_to="project/", blank=True, null=True)
    detail_image_2 = models.ImageField(upload_to="project/", blank=True, null=True)
    detail_image_3 = models.ImageField(upload_to="project/", blank=True, null=True)

    github_url = models.URLField(blank=True)
    deploy_url = models.URLField(blank=True)

    period_start = models.DateField(blank=True, null=True)
    period_end = models.DateField(blank=True, null=True)
    is_current = models.BooleanField(default=False)

    team_size = models.PositiveSmallIntegerField(blank=True, null=True)
    contribution = models.CharField(max_length=100, blank=True)  # e.g. "20% (6명)"

    tech_stack = models.CharField(max_length=500, blank=True)  # 쉼표 구분 입력

    description = models.TextField(blank=True)      # 프로젝트 소개
    role = models.TextField(blank=True)             # 담당 역할
    key_points = models.TextField(blank=True)       # 주요 고려사항
    lessons_learned = models.TextField(blank=True)  # 배운점
    results = models.TextField(blank=True)          # 결과물/성과

    attachment = models.FileField(upload_to="project/attachments/", blank=True, null=True)

    is_visible = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "-period_start", "id"]

    def __str__(self):
        return self.title

    def tech_list(self):
        return [t.strip() for t in self.tech_stack.split(",") if t.strip()]

    def period_display(self):
        if not self.period_start:
            return ""
        start = self.period_start.strftime("%Y.%m")
        if self.status == "in_progress":
            end = "현재"
        elif self.period_end:
            end = self.period_end.strftime("%Y.%m")
        elif self.status == "on_hold":
            end = "보류"
        else:
            return start
        return f"{start} ~ {end}"

    def all_images(self):
        return [img for img in [self.thumbnail, self.detail_image_1, self.detail_image_2, self.detail_image_3] if img]


class Activity(models.Model):
    ACTIVITY_TYPE_CHOICES = [
        ("external_program", "External Program"),
        ("community", "Community"),
        ("seminar", "Seminar"),
        ("volunteer", "Volunteer"),
        ("challenge", "Challenge"),
        ("other", "Other"),
    ]

    activity_type = models.CharField(max_length=20, choices=ACTIVITY_TYPE_CHOICES, default="external_program")
    title = models.CharField(max_length=200)
    organization_name = models.CharField(max_length=200, blank=True)
    role = models.CharField(max_length=200, blank=True)

    start_date = models.DateField(blank=True, null=True)
    end_date = models.DateField(blank=True, null=True)
    is_current = models.BooleanField(default=False)

    description = models.TextField(blank=True)
    url = models.URLField(blank=True)
    attachment = models.FileField(upload_to="activity/", max_length=255, blank=True, null=True)
    is_attachment_public = models.BooleanField(default=True, help_text="파일 공개 여부")
    preview_image = models.ImageField(upload_to="activity/previews/", max_length=255, blank=True, null=True)

    is_visible = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "-start_date", "id"]

    def __str__(self):
        return f"{self.get_activity_type_display()} - {self.title}"


class Award(models.Model):
    AWARD_CATEGORY_CHOICES = [
        ("campus", "교내"),
        ("external", "대외"),
        ("other", "기타"),
    ]

    title = models.CharField(max_length=200)
    organizer = models.CharField(max_length=200, blank=True)
    award_name = models.CharField(max_length=200, blank=True)
    award_category = models.CharField(max_length=20, choices=AWARD_CATEGORY_CHOICES, default="other")
    date = models.DateField(blank=True, null=True)

    description = models.TextField(blank=True)
    url = models.URLField(blank=True)
    attachment = models.FileField(upload_to="award/", max_length=255, blank=True, null=True)
    preview_image = models.ImageField(upload_to="award/previews/", max_length=255, blank=True, null=True)

    is_visible = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "-date", "id"]

    def __str__(self):
        return self.title


class Publication(models.Model):
    PUBLICATION_TYPE_CHOICES = [
        ("international", "국제지/국제학회"),
        ("domestic", "국내지/국내학회"),
    ]

    PUBLICATION_KIND_CHOICES = [
        ("journal", "저널"),
        ("conference", "학술지"),
    ]

    PUBLICATION_STATUS_CHOICES = [
        ("published", "게재됨"),
        ("accepted", "게재 확정"),
        ("under_review", "심사중"),
        ("submitted", "제출 완료"),
        ("in_prep", "준비중"),
    ]

    PENDING_STATUSES = ("under_review", "submitted", "in_prep")  # 발행일을 안 받는 상태
    # 이력서(CV)에서 쓰는 영어 표기 — Studio 폼의 "아직 출판되지 않았어요" 선택지에 같이 보여 줌
    STATUS_CV_TERMS = {
        "accepted": "Accepted · In press",
        "under_review": "Under review",
        "submitted": "Submitted",
        "in_prep": "In preparation",
    }

    publication_type = models.CharField(max_length=20, choices=PUBLICATION_TYPE_CHOICES, default="international")
    publication_kind = models.CharField(max_length=20, choices=PUBLICATION_KIND_CHOICES, default="journal")
    status = models.CharField("상태", max_length=20, choices=PUBLICATION_STATUS_CHOICES, default="published")
    title = models.CharField(max_length=255)
    venue = models.CharField(max_length=255, blank=True)
    authors = models.CharField(max_length=255, blank=True)
    date = models.DateField(blank=True, null=True)

    doi = models.CharField(max_length=120, blank=True)
    url = models.URLField(blank=True)
    abstract = models.TextField(blank=True)
    attachment = models.FileField(upload_to="publication/", max_length=255, blank=True, null=True)
    preview_image = models.ImageField(upload_to="publication/previews/", max_length=255, blank=True, null=True)

    is_visible = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "-date", "id"]

    def __str__(self):
        return self.title

    @property
    def is_pending(self):
        """아직 게재되지 않은 글(심사중·제출·준비) — 화면에 상태 배지를 붙임"""
        return self.status != "published"


class Skill(models.Model):
    CATEGORY_CHOICES = [
        ("language_framework", "Language & Framework"),
        ("devops_infra", "DevOps/Infra"),
        ("test_security", "Test & Security"),
        ("platform", "Platform"),
        ("other", "Other"),
    ]

    name = models.CharField(max_length=100)
    category = models.CharField(max_length=30, choices=CATEGORY_CHOICES, default="language_framework")
    note = models.CharField(max_length=150, blank=True)

    is_visible = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "id"]

    def __str__(self):
        return f"{self.get_category_display()} - {self.name}"

class SiteSetting(models.Model):
    """사이트 전체 설정 (한 줄만 사용). 내비 메뉴·홈 섹션의 공개 여부와 순서."""

    nav_items = models.JSONField(default=list, blank=True)
    home_sections = models.JSONField(default=list, blank=True)
    blog_goals = models.JSONField("블로그 주간 목표", default=dict, blank=True)  # {"tech": 1, "life": 1, ...}
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return "SiteSetting"


# ── 이력서·목표 직무 (관리자만 — 공개 화면 어디에도 쓰지 않음) ─────────────

def _resume_storage():
    from tools.storage import private_storage  # nginx 가 서빙하는 media/ 밖(private_media/)에 둠
    return private_storage()


class ResumeProfile(models.Model):
    """이력서 양식에만 쓰는 인적 사항 (한 줄만 둠). 공개 화면·AI 어디에도 보내지 않음. 사진은 private_media/ 에."""

    hanja_name = models.CharField("한자 이름", max_length=30, blank=True)
    birth_date = models.DateField("생년월일", blank=True, null=True)
    phone = models.CharField("휴대폰", max_length=40, blank=True)
    email = models.CharField("이메일", max_length=120, blank=True)
    address = models.CharField("주소", max_length=200, blank=True)
    military = models.CharField("병역 사항", max_length=120, blank=True)
    photo = models.ImageField("증명사진", upload_to="resume/photo/", storage=_resume_storage, max_length=255, blank=True, null=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return "ResumeProfile"

    @classmethod
    def load(cls):
        return cls.objects.order_by("id").first() or cls.objects.create()


class ResumeDoc(models.Model):
    """이력서 문서 한 벌 (전체 이력서 · 연구직 지원용 …). Studio 의 원본에서 만들어 따로 고쳐 쓰는 사본 — 고쳐도 원본은 안 바뀜.

    data 의 모양은 studio/resume_build.py 머리말. 공개 화면·AI 어디에도 보내지 않음.
    """

    name = models.CharField(max_length=80)
    data = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-id"]

    def __str__(self):
        return self.name


class ResumeFile(models.Model):
    """이력서 파일. 공개 URL 이 없고 관리자 전용 뷰로만 내려받음."""

    title = models.CharField(max_length=120, blank=True)
    file = models.FileField(upload_to="resume/", storage=_resume_storage, max_length=255)
    original_name = models.CharField(max_length=255, blank=True)
    size = models.PositiveIntegerField(default=0)
    note = models.CharField(max_length=300, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-uploaded_at", "-id"]

    def __str__(self):
        return self.title or self.original_name


class ResumeAnswer(models.Model):
    """이력서·자기소개서 문항 하나에 내가 써 둔 글. 자주 나오는 문항은 미리 목록에 있고(key), 내가 만든 문항은 key 가 비어 있음."""

    GROUP_CHOICES = [("resume", "이력서 항목"), ("essay", "자기소개서 문항"), ("interview", "면접 준비"), ("custom", "내가 만든 문항")]

    key = models.CharField(max_length=40, blank=True, db_index=True)
    group = models.CharField(max_length=10, choices=GROUP_CHOICES, default="custom")
    title = models.CharField(max_length=200)
    text = models.TextField(blank=True)
    limit = models.PositiveIntegerField(blank=True, null=True)  # 목표 글자 수 (예: 700)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "id"]

    def __str__(self):
        return self.title


# ── 지원처·공고 알림 (관리자만) ─────────────

class JobTarget(models.Model):
    """지원하려는 곳(회사·기관). 예상 공채 시기와 자동으로 모은 공고가 여기 붙음."""

    GRADE_CHOICES = [("S", "S"), ("A", "A"), ("B", "B"), ("C", "C"), ("", "-")]
    STATUS_CHOICES = [
        ("none", "미지원"),
        ("preparing", "준비 중"),
        ("applied", "지원함"),
        ("interview", "면접"),
        ("passed", "합격"),
        ("failed", "불합격"),
        ("skip", "보류"),
    ]
    SOURCE_CHOICES = [
        ("alio", "잡알리오(공공기관)"),
        ("saramin", "사람인"),
        ("manual", "직접 확인"),
    ]

    grade = models.CharField(max_length=1, choices=GRADE_CHOICES, blank=True)
    name = models.CharField(max_length=120)
    role = models.CharField(max_length=200, blank=True)        # 목표 직무
    keywords = models.CharField(max_length=300, blank=True)    # 검색 키워드
    hire_type = models.CharField(max_length=80, blank=True)    # 신입 공채 · 산학 · 연구직 …
    careers_url = models.URLField(blank=True, max_length=500)
    check_note = models.CharField(max_length=300, blank=True)  # 공고에서 확인할 것
    memo = models.TextField(blank=True)
    season_text = models.CharField(max_length=300, blank=True)  # "상반기 3/3~3/18, 하반기 8/31~9/13" — 지난 공고 기준
    aliases = models.CharField(max_length=300, blank=True)      # 공고의 기관·회사 이름과 맞춰 볼 다른 이름 (쉼표)
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, default="manual")
    catalog_key = models.CharField(max_length=40, blank=True, db_index=True)  # 추천 목록에서 담은 곳이면 그 항목
    category = models.CharField(max_length=40, blank=True)                    # 분야 (방산 · 연구소 …)
    watch = models.BooleanField(default=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="none")
    ai_review = models.TextField(blank=True)                    # AI 점검 결과(JSON): 요약 + 더 필요한 것
    ai_reviewed_at = models.DateTimeField(null=True, blank=True)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "id"]

    def __str__(self):
        return self.name


class TargetTodo(models.Model):
    """그 지원처에 지원하려면 갖춰야 할 것 하나. rule 이 있으면 Studio 에 이미 넣어 둔 내 정보(학점·어학·학위)로 저절로 확인."""

    CATEGORY_CHOICES = [
        ("lang", "어학"),
        ("grade", "학점·학위"),
        ("paper", "논문·실적"),
        ("test", "필기·코딩"),
        ("document", "서류"),
        ("etc", "기타"),
    ]

    target = models.ForeignKey(JobTarget, on_delete=models.CASCADE, related_name="todos")
    text = models.CharField(max_length=300)
    category = models.CharField(max_length=10, choices=CATEGORY_CHOICES, default="etc")
    rule = models.CharField(max_length=200, blank=True)  # 자동 확인 규칙(JSON): {"kind": "gpa", "min": 3.0, "scale": 4.5}
    done = models.BooleanField(default=False)
    due = models.DateField(blank=True, null=True)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["order", "id"]

    def __str__(self):
        return self.text


class HiringWindow(models.Model):
    """지난 공고 기준 접수 기간(월·일). 해마다 비슷한 때 열린다고 보고 미리 알림."""

    target = models.ForeignKey(JobTarget, on_delete=models.CASCADE, related_name="windows")
    label = models.CharField(max_length=40, blank=True)
    start_month = models.PositiveSmallIntegerField()
    start_day = models.PositiveSmallIntegerField()
    end_month = models.PositiveSmallIntegerField(blank=True, null=True)
    end_day = models.PositiveSmallIntegerField(blank=True, null=True)
    alerted = models.CharField(max_length=20, blank=True)  # 마지막으로 알린 것: "2027-08-31:14"
    auto = models.BooleanField(default=False)  # 모은 지난 공고에서 저절로 만든 것 (직접 적은 시기는 False)
    basis = models.CharField(max_length=160, blank=True)  # 근거: "2026.09.02 공고 · [ETRI] 2027년 1차 정규직 공개채용"
    basis_url = models.URLField(max_length=600, blank=True)

    class Meta:
        ordering = ["start_month", "start_day", "id"]


class JobPosting(models.Model):
    """자동으로 모은 채용 공고 한 건 (제목·기관·링크·날짜만, 본문은 저장하지 않음)."""

    target = models.ForeignKey(JobTarget, on_delete=models.CASCADE, related_name="postings")
    source = models.CharField(max_length=10)
    external_id = models.CharField(max_length=60)
    title = models.CharField(max_length=300)
    org = models.CharField(max_length=160, blank=True)
    url = models.URLField(max_length=600)
    posted = models.DateField(blank=True, null=True)
    deadline = models.DateField(blank=True, null=True)
    deadline_text = models.CharField(max_length=40, blank=True)
    first_seen = models.DateTimeField(auto_now_add=True)
    is_new = models.BooleanField(default=True)
    hidden = models.BooleanField(default=False)

    class Meta:
        ordering = ["-first_seen", "-id"]
        constraints = [models.UniqueConstraint(fields=["source", "external_id", "target"], name="jobposting_unique_per_target")]

    def __str__(self):
        return self.title


class JobWatchRun(models.Model):
    """공고 확인을 한 번 돌린 기록 (언제·어디서·몇 건·오류)."""

    ran_at = models.DateTimeField(auto_now_add=True, db_index=True)
    source = models.CharField(max_length=10)
    ok = models.BooleanField(default=True)
    found = models.PositiveIntegerField(default=0)
    new = models.PositiveIntegerField(default=0)
    message = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-ran_at", "-id"]
