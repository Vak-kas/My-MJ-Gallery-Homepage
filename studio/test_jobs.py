"""Profile › Resume › 지원처: 엑셀 가져오기, 공고 모으기(잡알리오·사람인), 예상 일정 알림 — 관리자만."""

import datetime
import io
import json
import urllib.parse
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from notifications.models import Notification
from studio import jobwatch
from studio.models import Certification, Education, JobPosting, JobTarget, JobWatchRun, TargetTodo


TODAY = datetime.date(2026, 11, 30)


def alio_row(idx, title, org, posted, deadline, state="마감"):
    return (f'<tr><td><input name="idxs" value="{idx}"/></td><td>1</td><td class="left"><a href="/recruitview.do?idx={idx}" target="_blank"/>{title}</a></td>'
            f'<td>{org}</td><td> 대전 </td><td> 정규직 </td><td>{posted}</td><td> {deadline}</br><span class="orange">D-2</span></td><td>{state}</td></tr>')


ALIO_PAGE = "<table><tbody>" + "".join([
    alio_row(900, "국방과학연구소 '27년 상반기 임용 공개채용", "국방과학연구소", "2026.11.18", "26.12.02", "진행중"),
    alio_row(901, "국방과학연구소 '26년 하반기 임용 수시 공개채용", "국방과학연구소", "2026.08.12", "26.08.26"),
    alio_row(902, "국방과학연구소 부설 국방신속획득기술연구원장 공개모집 공고", "국방과학연구소", "2026.07.08", "26.07.22"),
    alio_row(903, "국방과학연구소 '26년 상반기 임용 공개채용", "국방과학연구소", "2025.11.10", "25.11.24"),
    alio_row(904, "국방과학연구소 옛 공채", "국방과학연구소", "2024.05.01", "24.05.15"),
    alio_row(905, "국방과학기술 관련 다른 기관 채용", "국방기술진흥연구소", "2026.10.01", "26.10.15"),
]) + "</tbody></table>"


def etri_row(idx, title, posted):
    return (f'<tr><td>1</td><td><a href="/kor/bbs/view.etri;jsessionid=AB12?keyField=&amp;nowPage=1&amp;b_board_id=ETRI39&amp;b_idx={idx}">{title}</a></td>'
            f"<td>첨부파일</td><td>관리자</td><td>{posted}</td><td>100</td></tr>")


ETRI_PAGE = "<table><tr><th>번호</th><th>제목</th></tr>" + "".join([
    etri_row(19846, "[한국전자통신연구원] 2027년 1차 위촉연구원 공개채용 공고", "2026.11.05"),
    etri_row(19845, "[한국전자통신연구원] 2027년 1차 석사후연수연구원 공개채용 공고", "2026.11.05"),
    etri_row(19798, "[한국전자통신연구원] 2027년 1차 정규직 및 실무직 공개채용", "2026.09.02"),
    etri_row(19700, "[한국전자통신연구원] 2026년 2차 정규직 공개채용", "2026.03.10"),
    etri_row(19787, "한국전자통신연구원(ETRI) 부설 국가보안기술연구소(NSR) 소장 초빙 공고", "2026.08.14"),
]) + "</table>"


def saramin_job(job_id, title, company, level=1, active=1, close_code="1"):
    return {"id": job_id, "url": f"https://www.saramin.co.kr/zf_user/jobs/relay/view?rec_idx={job_id}&utm_source=job-search-api", "active": active,
            "company": {"detail": {"name": company}}, "position": {"title": title, "experience-level": {"code": level, "name": "신입"}},
            "posting-timestamp": "1795996800", "expiration-timestamp": "1798675200", "close-type": {"code": close_code, "name": "접수마감일"}}


def site(saramin=None, fail=()):
    """가짜 인터넷: 주소에 따라 잡알리오·ETRI 게시판·사람인 답을 돌려줌. calls 에 부른 주소가 쌓임."""
    calls = []

    def fake(url, headers=None, timeout=25):
        calls.append(url)
        for name in fail:
            if name in url:
                raise OSError("timeout")
        if "alio.go.kr" in url:
            return ALIO_PAGE
        if "etri.re.kr" in url:
            return ETRI_PAGE if "nowPage=1" in url else "<table></table>"
        keyword = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["keywords"][0]
        return json.dumps(saramin if callable(saramin) is False and isinstance(saramin, dict) and "code" in saramin else {"jobs": {"count": 1, "job": (saramin or {}).get(keyword, [])}})

    fake.calls = calls
    return fake


class JobTestBase(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_superuser("admin", "a@example.com", "pw")
        self.member = User.objects.create_user("member", "m@example.com", "pw")
        self.client.force_login(self.admin)
        clock = mock.patch.object(jobwatch.timezone, "localdate", return_value=TODAY)   # 오늘 = 2026-11-30
        clock.start()
        self.addCleanup(clock.stop)
        empty = mock.patch.dict(jobwatch.job_reference.REFERENCE, {}, clear=True)   # 코드에 적어 둔 지난 접수 기간은 따로 시험
        empty.start()
        self.addCleanup(empty.stop)

    def add(self, *keys):
        for key in keys:
            self.client.post(reverse("studio:job_catalog_add", args=[key]))

    def season(self, name, text):
        target = JobTarget.objects.get(name=name)
        target.season_text = text
        target.save()
        jobwatch.sync_windows(target)
        return target


class WatchTests(JobTestBase):
    def setUp(self):
        super().setUp()
        self.add("etri", "samsung-network", "hanwha-systems", "lig", "solid", "add", "lg-members", "duksan-navcours")
        self.season("LIG D&A", "상반기 3/3~3/18, 하반기 8/31~9/13")
        self.season("ETRI", "9/2~9/17 접수")
        self.season("한화시스템", "상반기 3/9~3/26, 하반기 9/1~9/21")

    def run_with(self, fake):
        with mock.patch.object(jobwatch, "http_get", side_effect=fake):
            return jobwatch.run()

    def test_alio_history_three_years_open_ones_notify_closed_ones_become_history(self):
        fake = site()
        result = self.run_with(fake)
        alio = [u for u in fake.calls if "alio.go.kr" in u]
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(alio[0]).query)
        self.assertEqual(len(alio), 1)   # 기관마다 한 번 (줄이 50개 안 되면 다음 쪽은 안 읽음)
        self.assertEqual((query["keyword"], query["s_date"], query["e_date"]), (["국방과학연구소"], ["2023.11.30"], ["2026.11.30"]))   # 줄임말 ADD → 정식 이름, 지난 3년
        add = JobTarget.objects.get(name="ADD")
        self.assertEqual(sorted(add.postings.values_list("external_id", flat=True)), ["900", "901", "902", "903", "904"])   # 다른 기관(905)은 빠짐
        opened = add.postings.get(external_id="900")
        self.assertEqual((str(opened.posted), str(opened.deadline), opened.url, opened.is_new), ("2026-11-18", "2026-12-02", "https://job.alio.go.kr/recruitview.do?idx=900", True))
        self.assertFalse(add.postings.exclude(external_id="900").filter(is_new=True).exists())   # 끝난 공고는 이력으로만
        notes = list(Notification.objects.filter(kind="career", title__contains="ADD 새 공고"))
        self.assertEqual(len(notes), 1)
        self.assertIn("'27년 상반기 임용 공개채용", notes[0].title)
        self.assertNotIn("외", notes[0].title)
        run = JobWatchRun.objects.get(source="alio")
        self.assertEqual((run.ok, run.found, run.new), (True, 6, 1))
        self.assertTrue(any(p.external_id == "900" for p in result["new"]))
        # 지난 공고의 등록일~마감일이 예상 시기가 됨 (근거 공고와 함께). 기관장 모집·한 해 넘은 것은 빼고, 3주 안에 겹치는 것은 최근 것만
        windows = [(w.start_month, w.start_day, w.end_month, w.end_day, w.auto, w.label) for w in add.windows.all()]
        self.assertEqual(windows, [(8, 12, 8, 26, True, "'26년 하반기 임용 수시 공개채용"), (11, 18, 12, 2, True, "'27년 상반기 임용 공개채용")])
        window = add.windows.get(start_month=8)
        self.assertEqual((window.basis, window.basis_url), ("2026.08.12~08.26 · 국방과학연구소 '26년 하반기 임용 수시 공개채용", "https://job.alio.go.kr/recruitview.do?idx=901"))
        # 다시 돌려도 같은 공고는 알리지 않고, 두 번째부터는 한 쪽만 읽음
        self.run_with(site())
        self.assertEqual((add.postings.count(), Notification.objects.filter(title__contains="ADD 새 공고").count(), add.windows.count()), (5, 1, 2))

    def test_etri_board_is_read_instead_of_alio_and_only_general_hiring_notifies(self):
        fake = site()
        self.run_with(fake)
        self.assertFalse(any("alio" in u and "%EC%A0%84%EC%9E%90%ED%86%B5%EC%8B%A0" in u for u in fake.calls))   # ETRI 는 잡알리오에 안 물음
        etri = JobTarget.objects.get(name="ETRI")
        self.assertEqual(etri.postings.count(), 5)
        posting = etri.postings.get(external_id="19798")
        self.assertEqual((posting.source, str(posting.posted), posting.deadline, posting.url),
                         ("etri", "2026-09-02", None, "https://www.etri.re.kr/kor/bbs/view.etri?b_board_id=ETRI39&b_idx=19798"))   # 세션 값이 든 주소는 안 씀
        self.assertFalse(Notification.objects.filter(title__contains="ETRI 새 공고").exists())   # 위촉·석사후·소장 초빙은 일반 채용이 아니고, 9월 공고는 이미 지남
        # 직접 적은 9/2~9/17 과 겹치는 9/2 공고는 예상 시기를 또 만들지 않고, 3월 공고만 새로 생김
        self.assertEqual([(w.start_month, w.start_day, w.auto) for w in etri.windows.all()], [(3, 10, True), (9, 2, False)])
        self.assertEqual(etri.windows.get(auto=True).basis, "2026.03.10 등록 · [한국전자통신연구원] 2026년 2차 정규직 공개채용")
        # 이름이 전형을 가리키는 지원처는 그 전형 공고만 알림
        post = JobTarget.objects.create(name="ETRI 석사후연수", source="alio")
        Notification.objects.all().delete()
        self.run_with(site())
        note = Notification.objects.get(title__contains="ETRI 석사후연수 새 공고")
        self.assertIn("석사후연수연구원", note.title)
        self.assertIn("등록 11.05", note.body)
        self.assertEqual([w.label for w in post.windows.all()], ["2027년 1차 석사후연수연구원 공개채용"])

    def test_saramin_only_with_key_and_only_matching_open_entry_level(self):
        fake = site()
        self.run_with(fake)
        self.assertFalse(any("saramin" in u for u in fake.calls))   # 키가 없으면 부르지 않음
        JobPosting.objects.all().delete()
        Notification.objects.all().delete()
        answers = {"한화시스템": [saramin_job(1, "2027 상반기 신입사원 채용", "한화시스템(주)"), saramin_job(2, "경력 채용", "한화시스템(주)", level=2),
                             saramin_job(3, "한화시스템 협력사 채용", "(주)다른회사"), saramin_job(4, "마감된 공고", "한화시스템(주)", active=0)],
                   "삼성전자": [saramin_job(5, "삼성전자 DX 신입 공채", "삼성전자(주)")]}
        fake = site(answers)
        with override_settings(SARAMIN_API_KEY="k-secret"):
            self.run_with(fake)
        calls = [u for u in fake.calls if "saramin" in u]
        self.assertTrue(calls and all("access-key=k-secret" in u and "oapi.saramin.co.kr/job-search" in u for u in calls))
        asked = [urllib.parse.parse_qs(urllib.parse.urlsplit(u).query)["keywords"][0] for u in calls]
        self.assertEqual(sorted(asked), ["LG전자", "LIG넥스원", "덕산넵코어스", "삼성전자", "쏠리드", "한화시스템"])   # 잡알리오·ETRI 로 보는 곳은 안 물음
        self.assertEqual(sorted(JobPosting.objects.filter(source="saramin").values_list("target__name", "external_id")), [("삼성전자 네트워크", "5"), ("한화시스템", "1")])
        hanwha = JobPosting.objects.get(external_id="1")
        self.assertEqual(hanwha.org, "한화시스템(주)")
        self.assertIn("utm_source=job-search-api", hanwha.url)   # 사람인이 준 주소 그대로
        self.assertEqual(Notification.objects.filter(kind="career", title__contains="새 공고").exclude(title__contains="ADD").count(), 2)

    def test_failure_is_recorded_and_other_sources_still_run(self):
        with override_settings(SARAMIN_API_KEY="k-secret"), mock.patch.object(jobwatch, "http_get", side_effect=lambda url, headers=None, timeout=25:
                               (_ for _ in ()).throw(OSError("timeout")) if "alio" in url else ETRI_PAGE if "etri" in url else json.dumps({"code": 4, "message": "daily limit"})):
            jobwatch.run()
        runs = {r.source: r for r in JobWatchRun.objects.all()}
        self.assertEqual((runs["alio"].ok, runs["etri"].ok, runs["saramin"].ok), (False, True, False))
        self.assertIn("사람인 API 오류 4", runs["saramin"].message)
        self.assertTrue(JobPosting.objects.filter(source="etri").exists())
        page = self.client.get(reverse("studio:job_board")).content.decode()
        self.assertIn("실패", page)
        self.assertNotIn("k-secret", page)

    def test_window_alerts_at_14_3_0_days_once(self):
        lig = JobTarget.objects.get(name="LIG D&A")   # 상반기 3/3~3/18
        for day, expect in ((datetime.date(2027, 2, 16), 0), (datetime.date(2027, 2, 17), 1), (datetime.date(2027, 2, 18), 1),
                            (datetime.date(2027, 2, 28), 2), (datetime.date(2027, 3, 3), 3), (datetime.date(2027, 3, 10), 3)):
            jobwatch.send_window_alerts(day)
            jobwatch.send_window_alerts(day)
            self.assertEqual(Notification.objects.filter(kind="career", title__contains="LIG D&A 상반기").count(), expect, day)
        note = Notification.objects.filter(title__contains="LIG D&A 상반기").order_by("id").first()
        self.assertIn("14일 뒤(03/03)", note.title)
        self.assertIn("지난 공고 기준 접수 3/3~3/18", note.body)
        lig.status = "skip"   # 보류한 곳은 알리지 않음
        lig.save()
        Notification.objects.all().delete()
        jobwatch.send_window_alerts(datetime.date(2027, 8, 17))
        self.assertFalse(Notification.objects.filter(title__contains="LIG").exists())

    def test_alert_from_collected_history_names_its_basis(self):
        self.run_with(site())
        Notification.objects.all().delete()
        jobwatch.send_window_alerts(datetime.date(2027, 7, 29))   # ADD 의 8/12 공고 14일 전
        note = Notification.objects.get(title__contains="ADD")
        self.assertIn("14일 뒤(08/12)", note.title)
        self.assertIn("근거: 2026.08.12~08.26", note.body)

    def test_upcoming_order_and_open_now(self):
        self.run_with(site())
        items = jobwatch.upcoming(TODAY)
        by = {(i["target"].name, i["window"].label): i for i in items}
        self.assertTrue(by[("ADD", "'27년 상반기 임용 공개채용")]["open_now"])   # 11/18~12/2 → 오늘(11/30)은 접수 기간
        self.assertEqual(by[("LIG D&A", "상반기")]["days"], 93)
        self.assertEqual([i["start"] for i in items], sorted(i["start"] for i in items))

    def test_reference_rounds_become_history_and_expected_windows(self):
        ref = {"현대모비스": [("하반기 신입", "2026-09-01", "2026-09-15", "링커리어 공고", "https://example.com/mobis-2026h2"),
                           ("연구장학생", None, "2026-09-20", "채용 홈페이지", "https://example.com/mobis-scholar"),
                           ("상반기 신입", "2025-03-04", "2025-03-17", "기사", "https://example.com/old")],
               "없는회사": [("신입", "2026-03-01", "2026-03-10", "x", "https://example.com/x")]}
        with mock.patch.dict(jobwatch.job_reference.REFERENCE, ref, clear=True):
            self.client.post(reverse("studio:job_target_create"), {"name": "현대모비스", "source": "saramin", "watch": "on"})
            self.client.post(reverse("studio:job_target_create"), {"name": "현대모비스 석·박사 연구장학생", "source": "saramin", "watch": "on"})
            self.run_with(site())
            self.run_with(site())   # 여러 번 돌려도 늘지 않음
            page = self.client.get(reverse("studio:job_board")).content.decode()
        mobis, scholar = JobTarget.objects.get(name="현대모비스"), JobTarget.objects.get(name="현대모비스 석·박사 연구장학생")
        self.assertEqual(mobis.postings.filter(source="ref").count(), 3)
        self.assertFalse(mobis.postings.filter(is_new=True).exists())
        # 일반 지원처: 신입 공고만 예상 시기로 (한 해 넘은 2025년 것·장학생은 빼고), 근거에 출처가 붙음
        self.assertEqual([(w.start_month, w.start_day, w.end_month, w.end_day, w.label) for w in mobis.windows.all()], [(9, 1, 9, 15, "2026년 하반기 신입 채용")])
        window = mobis.windows.get()
        self.assertEqual((window.basis, window.basis_url), ("2026.09.01~09.15 · 2026년 하반기 신입 채용 · 출처 링커리어 공고", "https://example.com/mobis-2026h2"))
        # 장학생 지원처: 장학생 공고만, 시작일을 모르면 '마감'으로
        self.assertEqual([(w.start_month, w.start_day, w.end_month, w.label) for w in scholar.windows.all()], [(9, 20, None, "2026년 연구장학생")])
        self.assertIn("2026.09.20 마감", scholar.windows.get().basis)
        self.assertFalse(Notification.objects.filter(title__contains="현대모비스 새 공고").exists())   # 지난 기록은 새 공고로 알리지 않음
        self.assertIn("https://example.com/mobis-2026h2", page)
        self.assertIn("2025.03.04 ~ 03.17", page)   # 이력에는 오래된 것도 보임
        jobwatch.send_window_alerts(datetime.date(2027, 8, 18))
        self.assertIn("출처 링커리어 공고", Notification.objects.get(title__contains="현대모비스 2026년 하반기").body)

    def test_built_in_reference_table_is_well_formed(self):
        self.addCleanup(mock.patch.stopall)
        mock.patch.stopall()   # 진짜 표를 봄
        table = jobwatch.job_reference.REFERENCE
        self.assertGreaterEqual(len(table), 12)
        for company, rounds in table.items():
            self.assertTrue(rounds, company)
            for label, start, end, source_name, url in rounds:
                self.assertTrue(label and source_name and url.startswith("https://") and len(url) <= 600, (company, label))
                last = datetime.date.fromisoformat(end)
                self.assertTrue(datetime.date(2025, 1, 1) <= last <= datetime.date.fromisoformat(jobwatch.job_reference.CHECKED_ON), (company, label))
                if start:
                    self.assertTrue(0 <= (last - datetime.date.fromisoformat(start)).days <= 45, (company, label))   # 접수 기간은 길어야 한 달 반
        target = JobTarget.objects.create(name="현대자동차", source="saramin")
        jobwatch.sync_windows(target)
        self.assertEqual([(w.start_month, w.start_day, w.end_month, w.end_day) for w in target.windows.all()], [(3, 20, 4, 3), (9, 1, 9, 14)])
        hanwha = JobTarget.objects.get(name="한화시스템")   # 직접 적은 3/9~3/26 이 있으면 '3/26 마감' 기록으로 또 만들지 않음
        jobwatch.sync_windows(hanwha)
        self.assertEqual([(w.start_month, w.start_day, w.auto) for w in hanwha.windows.all()], [(3, 9, False), (9, 1, False)])
        self.assertEqual(hanwha.postings.filter(source="ref").count(), 3)   # 이력에는 남음

    def test_due_twice_a_day_and_command(self):
        nine = timezone.make_aware(datetime.datetime(2027, 3, 1, 9, 0))
        self.assertTrue(jobwatch.due(nine))
        self.assertFalse(jobwatch.due(timezone.make_aware(datetime.datetime(2027, 3, 1, 3, 0))))   # 밤에는 안 함
        with mock.patch.object(jobwatch.subprocess, "Popen") as popen:
            jobwatch.start_in_background()
        self.assertIn("job_watch", popen.call_args[0][0])
        self.assertFalse(jobwatch.due(timezone.now() + datetime.timedelta(hours=1)))   # 방금 시작했으면 다시 안 띄움
        with mock.patch.object(jobwatch, "http_get", side_effect=site()):
            call_command("job_watch", stdout=io.StringIO())
        self.assertEqual(JobPosting.objects.count(), 10)
        JobTarget.objects.all().delete()
        self.assertFalse(jobwatch.due(nine))   # 지원처가 없으면 아무 데도 안 물음


class CatalogTests(JobTestBase):
    def test_catalog_is_well_formed(self):
        from studio import job_catalog
        keys = [item["key"] for item in job_catalog.CATALOG]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertGreaterEqual(len(keys), 35)
        for item in job_catalog.CATALOG:
            self.assertRegex(item["key"], r"^[a-z0-9-]+$")
            self.assertTrue(item["name"] and item["category"] and item["role"] and item["process"], item["key"])
            self.assertTrue(item["url"] == "" or item["url"].startswith("https://"), item["key"])
            for category, text, rule in job_catalog.todos_for(item):
                self.assertIn(category, dict(TargetTodo.CATEGORY_CHOICES), item["key"])
                self.assertTrue(text and len(text) <= 300 and len(rule) <= 200, item["key"])

    def test_pick_from_list_makes_target_with_todos_and_only_once(self):
        page = self.client.get(reverse("studio:job_board")).content.decode()
        for text in ("추천 목록", "LIG D&amp;A", "삼성리서치", "ETRI", "담기", "아직 담은 곳이 없어요"):
            self.assertIn(text, page)
        for gone in ("관리자만 볼 수 있어요", "엑셀", "SARAMIN_API_KEY", "공고 자동 확인"):
            self.assertNotIn(gone, page)
        self.add("lig", "lig")
        target = JobTarget.objects.get()
        self.assertEqual((target.name, target.catalog_key, target.category, target.aliases, target.source), ("LIG D&A", "lig", "방산", "LIG넥스원", "saramin"))
        self.assertIn("코딩테스트", target.memo)
        todos = list(target.todos.values_list("category", "text"))
        self.assertEqual(todos[0], ("grade", "최종 학위 평점 3.0/4.5 이상"))
        self.assertEqual(todos[1], ("lang", "공인어학성적 보유 (최저점은 공고에 없음)"))
        self.assertEqual(len(todos), 6)   # 그 곳의 요건 4 + 어디에나 들어가는 것 2
        page = self.client.get(reverse("studio:job_board")).content.decode()
        self.assertIn("✓ 담음", page)
        self.assertEqual(self.client.post(reverse("studio:job_catalog_add", args=["nope"])).status_code, 302)
        self.assertEqual(JobTarget.objects.count(), 1)

    def test_todos_are_checked_from_what_i_already_entered(self):
        self.add("lig", "kari", "samsung-network", "etri")
        lig = JobTarget.objects.get(name="LIG D&A")
        get = lambda: self.client.get(reverse("studio:job_board")).content.decode()
        page = get()
        self.assertIn("Career 의 학력에 학점을 넣으면 저절로 확인돼요", page)
        self.assertIn("Certifications 에 OPIc 나 토익스피킹 성적을 넣으면 저절로 확인돼요", page)
        self.assertIn(">0 / 6<", page)
        # 학점·학위를 넣으면 저절로 체크
        Education.objects.create(school_name="한밭대학교", major="정보통신", degree="none", status="graduated", gpa="4.098 / 4.5")
        Education.objects.create(school_name="한밭대학교 대학원", major="정보통신", degree="master", status="enrolled", gpa="4.3/4.5")
        page = get()
        self.assertIn("✓ 내 학점 한밭대학교 대학원 4.3/4.5", page)
        self.assertIn("한밭대학교 대학원 석사 재학중 (졸업예정으로 지원)", page)
        self.assertIn(">1 / 6<", page)
        # 어학: 점수가 기준에 못 미치면 안 됨, 넘으면 됨
        cert = Certification.objects.create(name="TOEIC", score="650")
        page = get()
        self.assertIn("으로는 기준에 못 미쳐요", page)        # KARI: TOEIC 700
        self.assertIn("✓ 내 어학: TOEIC 650", page)             # LIG: 성적만 있으면 됨
        cert.score = "850점"
        cert.save()
        Certification.objects.create(name="OPIc", score="IM2")
        page = get()
        self.assertIn("✓ 내 어학: OPIc IM2, TOEIC 850점", page)   # KARI
        self.assertIn("✓ 내 어학: OPIc IM2<", page)               # 삼성: 말하기 시험만
        self.assertIn(">2 / 6<", page)
        # 논문은 편수만 보여 주고 체크는 내가
        self.assertIn("Publications 에 논문을 넣으면 여기에 편수가 보여요", page)
        # 직접 체크·더하기·빼기
        manual = lig.todos.get(text__startswith="SW 직무면")
        res = self.client.post(reverse("studio:job_todo_toggle", args=[manual.id])).json()
        self.assertEqual((res["done"], res["target_done"], res["target_total"]), (True, 3, 6))
        self.client.post(reverse("studio:job_todo_create", args=[lig.id]), {"text": "TOEIC 900", "category": "lang", "due": "2027-02-01"})
        self.client.post(reverse("studio:job_todo_create", args=[lig.id]), {"text": " "})
        added = lig.todos.get(text="TOEIC 900")
        self.assertEqual((added.category, str(added.due), lig.todos.count()), ("lang", "2027-02-01", 7))
        self.client.post(reverse("studio:job_todo_delete", args=[added.id]))
        self.assertEqual(lig.todos.count(), 6)

    def test_level_parsing(self):
        from studio import job_catalog
        Certification.objects.create(name="토익스피킹", score="Level 6 (IM3) 140점")
        Certification.objects.create(name="정보처리기사", score="")
        spec = job_catalog.my_spec()
        self.assertEqual((spec["lang"]["toss"]["level"], spec["lang"]["toss"]["score"], list(spec["lang"])), ("IM3", 140, ["toss"]))
        self.assertEqual(job_catalog.check('{"kind": "lang", "toss": "IM2", "toeic": 700}', spec)[0], True)
        self.assertEqual(job_catalog.check('{"kind": "lang", "toss": "IH"}', spec)[0], False)
        self.assertEqual(job_catalog.check("", spec), (None, ""))
        self.assertEqual(job_catalog.check("not json", spec), (None, ""))


class BoardTests(JobTestBase):
    def test_manual_target_status_edit_and_postings(self):
        self.client.post(reverse("studio:job_target_create"), {"name": "어떤회사", "role": "통신 SW", "source": "saramin", "careers_url": "javascript:alert(1)", "watch": "on"})
        target = JobTarget.objects.get()
        self.assertEqual((target.careers_url, target.watch, target.todos.count()), ("", True, 2))
        posting = JobPosting.objects.create(target=target, source="saramin", external_id="1", title="신입 공채", org="어떤회사", url="https://example.com/1", deadline=datetime.date(2026, 12, 20))
        JobPosting.objects.create(target=target, source="saramin", external_id="2", title="옛날에마감된것", org="어떤회사", url="https://example.com/2", deadline=datetime.date(2020, 1, 1))
        page = self.client.get(reverse("studio:job_board")).content.decode()
        self.assertIn("신입 공채", page.split('id="postings"')[1].split("🎯 내가 담은 곳")[0])
        self.assertNotIn("옛날에마감된것", page.split('id="postings"')[1].split("🎯 내가 담은 곳")[0])   # 마감 지난 공고는 '열린 공고'에서 빠지고
        self.assertIn("옛날에마감된것", page.split("🗂 지난 공고")[1])                                 # 그 곳의 '지난 공고'에는 남음
        res = self.client.post(reverse("studio:job_target_status", args=[target.id]), {"status": "applied"})
        self.assertEqual(res.json()["label"], "지원함")
        self.assertEqual(self.client.post(reverse("studio:job_target_status", args=[target.id]), {"status": "x"}).status_code, 400)
        self.client.post(reverse("studio:job_target_update", args=[target.id]), {"name": "어떤회사", "season_text": "하반기 9/1~9/21", "status": "applied", "source": "saramin"})
        target.refresh_from_db()
        self.assertEqual(([w.label for w in target.windows.filter(auto=False)], target.watch, target.status), (["하반기"], False, "applied"))
        self.client.post(reverse("studio:job_postings_seen"))
        self.client.post(reverse("studio:job_posting_hide", args=[posting.id]))
        posting.refresh_from_db()
        self.assertTrue(posting.hidden and not posting.is_new)
        with mock.patch.object(jobwatch.subprocess, "Popen") as popen:
            self.client.post(reverse("studio:job_check_now"))   # 알림을 꺼 둔 곳뿐이면 안 돌림
            popen.assert_not_called()
            JobTarget.objects.update(watch=True)
            self.client.post(reverse("studio:job_check_now"))
            self.client.post(reverse("studio:job_check_now"))   # 연달아 누르면 한 번만
            self.assertEqual(popen.call_count, 1)
        self.client.post(reverse("studio:job_target_delete", args=[target.id]))
        self.assertEqual((JobTarget.objects.count(), JobPosting.objects.count(), TargetTodo.objects.count()), (0, 0, 0))

    def test_only_superuser_and_never_cached(self):
        self.add("lig")
        target = JobTarget.objects.get()
        target.memo = "비밀메모-라마바"
        target.save()
        todo = target.todos.first()
        posting = JobPosting.objects.create(target=target, source="alio", external_id="1", title="t", url="https://example.com")
        res = self.client.get(reverse("studio:job_board"))
        self.assertIn("no-store", res["Cache-Control"])
        self.assertIn("noindex", res["X-Robots-Tag"])
        posts = [reverse("studio:job_check_now"), reverse("studio:job_postings_seen"), reverse("studio:job_target_create"), reverse("studio:job_catalog_add", args=["etri"]),
                 reverse("studio:job_target_update", args=[target.id]), reverse("studio:job_target_status", args=[target.id]),
                 reverse("studio:job_target_delete", args=[target.id]), reverse("studio:job_posting_hide", args=[posting.id]),
                 reverse("studio:job_todo_create", args=[target.id]), reverse("studio:job_todo_toggle", args=[todo.id]), reverse("studio:job_todo_delete", args=[todo.id])]
        for user in (None, self.member):
            self.client.logout()
            if user:
                self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("studio:job_board")).status_code, 302)
            with mock.patch.object(jobwatch.subprocess, "Popen") as popen:
                for url in posts:
                    res = self.client.post(url, {"name": "x", "status": "applied", "text": "x"})
                    self.assertEqual(res.status_code, 302, url)
                    self.assertIn("/login", res["Location"])
                popen.assert_not_called()
        target.refresh_from_db()
        self.assertEqual((target.name, target.status, JobTarget.objects.count(), target.todos.count(), JobPosting.objects.get().hidden, target.todos.filter(done=True).count()),
                         ("LIG D&A", "none", 1, 6, False, 0))
        self.client.logout()
        for path in ("/", "/sitemap.xml"):
            self.assertNotIn("비밀메모-라마바", self.client.get(path).content.decode(errors="ignore"))


@override_settings(ANTHROPIC_API_KEY="test-key")
class ReadinessTests(JobTestBase):
    """요건 미리 보기 · 먼저 챙길 것 · AI 점검."""

    def test_catalog_shows_each_requirement_checked_before_adding(self):
        Education.objects.create(school_name="한밭대학교", degree="master", status="enrolled", gpa="4.1/4.5")
        res = self.client.get(reverse("studio:job_board"))
        picks = {item["key"]: item for _, items in res.context["catalog"] for item in items}
        lig = {r["text"]: r["ok"] for r in picks["lig"]["reqs"]}
        self.assertIs(lig["최종 학위 평점 3.0/4.5 이상"], True)
        self.assertIs(lig["공인어학성적 보유 (최저점은 공고에 없음)"], False)
        self.assertEqual((picks["lig"]["met"], picks["lig"]["lack"]), (1, 1))
        self.assertNotIn("이력서·자기소개서 문항 써 두기 (Resume 의 문항 답변)", lig)   # 어디에나 들어가는 것은 미리 보기에서 뺌
        self.assertEqual(picks["ucast"]["reqs"], [])
        # 담은 곳이 없으면 추천 목록 전체 기준: 삼성 여러 곳의 말하기 시험이 한 줄로, 모자란 것이 먼저
        ahead = res.context["ahead"]
        self.assertTrue(ahead[0]["lack"])
        speaking = next(row for row in ahead if row["text"] == "OPIc 또는 토익스피킹 성적")
        self.assertGreaterEqual(len(speaking["places"]), 4)
        self.assertIn("삼성전자 MX", speaking["places"])
        self.assertContains(res, "먼저 챙길 것")
        self.assertContains(res, "모자람")

    def test_ahead_uses_only_my_targets_and_drops_what_is_done(self):
        for key in ("samsung-mx", "samsung-network", "kari"):
            self.client.post(reverse("studio:job_catalog_add", args=[key]))
        ahead = self.client.get(reverse("studio:job_board")).context["ahead"]
        speaking = next(row for row in ahead if "토익스피킹 성적" in row["text"] and "삼성" in row["text"])
        self.assertEqual(sorted(speaking["places"]), ["삼성전자 MX", "삼성전자 네트워크"])
        self.assertTrue(speaking["lack"])
        self.assertFalse(any("LIG" in place for row in ahead for place in row["places"]))
        Certification.objects.create(name="OPIc", score="IH")
        ahead = self.client.get(reverse("studio:job_board")).context["ahead"]
        self.assertFalse(any("토익스피킹 성적" in row["text"] for row in ahead))   # 충족하면 빠짐
        self.assertEqual([row["text"] for row in ahead if row["lack"]], ["석사 이상 (졸업예정 포함)"])   # 학력을 안 넣어 남은 것 (KARI)

    def test_ai_review_sends_requirements_and_career_then_saves_and_shows(self):
        Education.objects.create(school_name="한밭대학교", degree="master", status="enrolled", gpa="4.1/4.5")
        self.client.post(reverse("studio:job_catalog_add", args=["samsung-mx"]))
        target = JobTarget.objects.get()
        existing = target.todos.first().text
        answer = {"content": [{"type": "tool_use", "input": {"summary": "요건 3개 가운데 0개 충족.", "items": [
            {"text": "C/C++ 프로젝트 한 건을 저장소로 정리", "category": "document", "source": "process", "basis": "전형에 SW 역량테스트가 있음", "priority": "mid"},
            {"text": "OPIc IM2 이상 취득", "category": "lang", "source": "requirement", "basis": "말하기 성적 없음", "priority": "high"},
            {"text": existing, "category": "lang", "source": "requirement", "basis": "겹침", "priority": "high"},
            {"text": "이상한 값", "category": "weird", "source": "nope", "basis": "", "priority": "?"}, {"text": " "}, "x"]}}],
            "usage": {"input_tokens": 100, "output_tokens": 50}}
        with mock.patch("tools.ai._post", return_value=answer) as post:
            res = self.client.post(reverse("studio:job_target_review", args=[target.id]))
        self.assertEqual(res.status_code, 200)
        self.assertIn("no-store", res["Cache-Control"])
        body = post.call_args[0][0]
        sent = body["messages"][0]["content"]
        for text in ("삼성전자 MX", "GSAT", "[미충족]", "한밭대학교", "학점 4.1/4.5"):
            self.assertIn(text, sent)
        for secret in ("a@example.com", "admin"):   # 계정·연락처는 안 보냄
            self.assertNotIn(secret, sent)
        self.assertIn("객관적", body["system"])
        target.refresh_from_db()
        saved = json.loads(target.ai_review)
        self.assertEqual([i["text"] for i in saved["items"]], ["OPIc IM2 이상 취득", "C/C++ 프로젝트 한 건을 저장소로 정리", "이상한 값"])   # 급한 순, 겹치는 것·빈 것 빠짐
        self.assertEqual((saved["items"][2]["category"], saved["items"][2]["source"], saved["items"][2]["priority"]), ("etc", "general", "mid"))
        self.assertIsNotNone(target.ai_reviewed_at)
        page = self.client.get(reverse("studio:job_board"))
        self.assertContains(page, "요건 3개 가운데 0개 충족.")
        self.assertContains(page, "할 일에 더하기")
        self.client.post(reverse("studio:job_todo_create", args=[target.id]), {"text": "OPIc IM2 이상 취득", "category": "lang"})
        review = self.client.get(reverse("studio:job_board")).context["targets"][0].review
        self.assertEqual([i["added"] for i in review["items"]], [True, False, False])

    def test_ai_failure_keeps_the_old_review(self):
        self.client.post(reverse("studio:job_catalog_add", args=["kari"]))
        target = JobTarget.objects.get()
        JobTarget.objects.filter(id=target.id).update(ai_review='{"summary": "전 결과", "items": []}')
        with mock.patch("tools.ai._post", side_effect=OSError("down")):
            res = self.client.post(reverse("studio:job_target_review", args=[target.id]))
        self.assertEqual(res.status_code, 502)
        self.assertIn("error", res.json())
        with override_settings(ANTHROPIC_API_KEY=""):
            self.assertEqual(self.client.post(reverse("studio:job_target_review", args=[target.id])).status_code, 503)
            self.assertContains(self.client.get(reverse("studio:job_board")), "AI 키가 설정되지 않았어요")
        target.refresh_from_db()
        self.assertIn("전 결과", target.ai_review)
        self.client.logout()
        self.assertEqual(self.client.post(reverse("studio:job_target_review", args=[target.id])).status_code, 302)
