"""Profile › Resume › 지원처: 엑셀 가져오기, 공고 모으기(잡알리오·사람인), 예상 일정 알림 — 관리자만."""

import datetime
import io
import json
import urllib.parse
import zipfile
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from notifications.models import Notification
from studio import jobwatch
from studio.models import HiringWindow, JobPosting, JobTarget, JobWatchRun, TargetRole


def make_xlsx(sheets):
    """{시트: [[칸…]…]} → .xlsx 바이트 (챗봇이 만든 파일처럼 x: 이름공간·빈 칸 건너뛰기 포함)"""
    strings, index = [], {}

    def sid(text):
        if text not in index:
            index[text] = len(strings)
            strings.append(text)
        return index[text]

    def col(n):
        out = ""
        while n:
            n, r = divmod(n - 1, 26)
            out = chr(65 + r) + out
        return out

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        names = "".join(f'<x:sheet name="{name}" sheetId="{i}" r:id="r{i}"/>' for i, name in enumerate(sheets, 1))
        for i, rows in enumerate(sheets.values(), 1):
            body = ""
            for r, row in enumerate(rows, 1):
                cells = "".join(f'<x:c r="{col(c)}{r}" t="s"><x:v>{sid(v)}</x:v></x:c>' for c, v in enumerate(row, 1) if v != "")
                body += f'<x:row r="{r}">{cells}</x:row>'
            z.writestr(f"xl/worksheets/sheet{i}.xml", f'<x:worksheet xmlns:x="m"><x:sheetData>{body}</x:sheetData></x:worksheet>')
        z.writestr("xl/workbook.xml", f'<x:workbook xmlns:x="m" xmlns:r="r"><x:sheets>{names}</x:sheets></x:workbook>')
        z.writestr("xl/sharedStrings.xml", '<x:sst xmlns:x="m">' + "".join(f"<x:si><x:t>{s.replace('&', '&amp;')}</x:t></x:si>" for s in strings) + "</x:sst>")
    return buf.getvalue()


SHEETS = {
    "01 대시보드": [["취업 전략"]],
    "02 지원처": [
        ["지원처 MASTER"],
        ["등급", "기관·기업", "목표 직무", "검색 키워드", "채용 유형", "근거 수준", "채용 사이트 / 링크", "확인 사항", "지원 상태", "메모"],
        ["S", "ETRI", "6G·NTN", "정규 연구직", "석사 신입", "원본", "https://job.alio.go.kr/", "논문 요건", "미지원", ""],
        ["A", "삼성전자 네트워크", "기지국 SW", "RAN", "신입 공채", "후보", "https://www.samsungcareers.com/", "HW 제외", "미지원", ""],
        ["A", "한화시스템", "군·위성통신 SW", "데이터링크", "학·석사 신입", "원본", "https://www.hanwhain.com/", "SW 직무", "미지원", ""],
        ["A", "LIG D&A", "전자전 SW", "통신 알고리즘", "학·석사 신입", "원본", "https://lignex1.recruiter.co.kr/", "", "미지원", ""],
        ["C", "쏠리드", "통신장비 SW", "5G", "확인", "이력", "", "자격 확인", "미지원", ""],   # 링크 칸이 비어 있음
        ["A", "ADD", "전자전·군 통신", "항재밍", "연구직", "원본", "https://job.alio.go.kr/", "학위별 자격", "미지원", ""],
    ],
    "03 산학장학생": [["기업", "프로그램", "목표 직무", "과거 모집", "확인할 자격", "참고 링크", "우선 행동"],
                  ["LG전자", "LGE Members", "IT R&D", "2026 상·하반기", "석사 재학 학기", "https://careers.lg.com/", "3월부터 확인"]],
    "05 로드맵": [["시기", "핵심 목표", "실행 내용", "상태"], ["2027.03~04", "산학장학생", "자격 확인", "미착수"]],
    "원본 지원처": [
        ["구간", "기관·기업", "맞는 직무", "초봉 하한(만원)", "어학 요건", "목표 스펙(권장·추정)", "학위·기타 필수", "전형 절차", "채용 시기(2026년 기준)", "분야", "위치", "초봉 근거", "확인 수준", "출처"],
        ["주력", "LIG D&A (구 LIG넥스원)", "전자전", "5850", "어학 필수", "", "학점 3.0", "서류 → 면접", "상반기 3/3~3/18, 하반기 8/31~9/13. 인턴십은 별도", "방산", "용인", "", "공고 확인", ""],
        ["주력", "한화시스템 방산부문", "통신", "", "", "", "", "", "상반기 3/9~3/26, 하반기 9/1~9/21 (이듬해 1월 입사)", "방산", "", "", "", ""],
        ["상향", "ETRI 정규직 (연구직)", "6G", "4790", "", "", "석사 이상", "서류 → 면접", "9/2~9/17 접수, 이듬해 2/1 임용", "연구소", "대전", "", "", ""],
        ["상향", "삼성전자 DX(네트워크사업부)·삼성리서치", "기지국", "", "OPIc", "", "", "GSAT", "하반기 9/8~9/15, 상반기는 3월 중순", "", "", "", "", ""],
        ["주력", "덕산넵코어스", "GNSS", "", "", "", "", "", "수시(채용 시까지)", "방산", "", "", "", ""],
    ],
    "원본 목표스펙": [["항목", "최소선", "권장선", "근거·메모"], ["TOEIC", "700", "800 이상", ""], ["신원·병역", "병역필", "", ""]],
    "원본 로드맵": [["시기", "할 일", "이유"], ["2026.12~2027.02", "OPIc 첫 응시", "유효기간 2년"], ["2027.08 말~2027.09", "동시 지원", ""]],
}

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

    def import_file(self, data=None, name="전략.xlsx"):
        return self.client.post(reverse("studio:job_import"), {"file": SimpleUploadedFile(name, data or make_xlsx(SHEETS))})


class WatchTests(JobTestBase):
    def setUp(self):
        super().setUp()
        self.import_file()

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


class BoardTests(JobTestBase):
    def test_page_crud_and_status(self):
        self.client.post(reverse("studio:job_target_create"), {"name": "한화시스템", "grade": "A", "role": "통신 SW", "season_text": "상반기 3/9~3/26", "source": "saramin",
                                                               "careers_url": "javascript:alert(1)", "watch": "on"})
        target = JobTarget.objects.get()
        self.assertEqual((target.grade, target.careers_url, target.watch, target.windows.count()), ("A", "", True, 1))
        posting = JobPosting.objects.create(target=target, source="saramin", external_id="1", title="신입 공채", org="한화시스템", url="https://example.com/1")
        old = JobPosting.objects.create(target=target, source="saramin", external_id="2", title="옛날에마감된것", org="한화시스템", url="https://example.com/2", deadline=datetime.date(2020, 1, 1))
        page = self.client.get(reverse("studio:job_board")).content.decode()
        for text in ("한화시스템", "신입 공채", "예상 일정만", "아직 꺼져 있어요", "SARAMIN_API_KEY", "상반기 3/9~3/26", "관리자만 볼 수 있어요"):
            self.assertIn(text, page)
        self.assertNotIn("옛날에마감된것", page.split('id="postings"')[1].split("📅 다가오는")[0])   # 마감 지난 공고는 '모은 공고'에서 빠지고
        self.assertIn("옛날에마감된것", page.split("🗂 지난 공고 이력")[1])                                 # 지원처의 '지난 공고 이력'에는 남음   # 마감 지난 공고는 목록에서 빠짐
        with override_settings(SARAMIN_API_KEY="k"):
            self.assertIn("자동 확인</span>", self.client.get(reverse("studio:job_board")).content.decode())
        res = self.client.post(reverse("studio:job_target_status", args=[target.id]), {"status": "applied"})
        self.assertEqual(res.json()["label"], "지원함")
        self.assertEqual(self.client.post(reverse("studio:job_target_status", args=[target.id]), {"status": "x"}).status_code, 400)
        self.client.post(reverse("studio:job_target_update", args=[target.id]), {"name": "한화시스템", "season_text": "하반기 9/1~9/21", "status": "applied", "source": "manual"})
        target.refresh_from_db()
        self.assertEqual(([w.label for w in target.windows.all()], target.watch, target.status), (["하반기"], False, "applied"))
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
        self.assertEqual((JobTarget.objects.count(), JobPosting.objects.count()), (0, 0))
        del old

    def test_only_superuser_and_never_cached(self):
        target = JobTarget.objects.create(name="비밀지원처-가나다", memo="비밀메모-라마바")
        posting = JobPosting.objects.create(target=target, source="alio", external_id="1", title="t", url="https://example.com")
        res = self.client.get(reverse("studio:job_board"))
        self.assertIn("no-store", res["Cache-Control"])
        self.assertIn("noindex", res["X-Robots-Tag"])
        posts = [reverse("studio:job_import"), reverse("studio:job_check_now"), reverse("studio:job_postings_seen"), reverse("studio:job_target_create"),
                 reverse("studio:job_target_update", args=[target.id]), reverse("studio:job_target_status", args=[target.id]),
                 reverse("studio:job_target_delete", args=[target.id]), reverse("studio:job_posting_hide", args=[posting.id])]
        for user in (None, self.member):
            self.client.logout()
            if user:
                self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("studio:job_board")).status_code, 302)
            with mock.patch.object(jobwatch.subprocess, "Popen") as popen:
                for url in posts:
                    res = self.client.post(url, {"name": "x", "status": "applied"})
                    self.assertEqual(res.status_code, 302, url)
                    self.assertIn("/login", res["Location"])
                popen.assert_not_called()
        target.refresh_from_db()
        self.assertEqual((target.name, target.status, JobTarget.objects.count(), JobPosting.objects.get().hidden), ("비밀지원처-가나다", "none", 1, False))
        self.client.logout()
        for path in ("/", "/sitemap.xml"):
            self.assertNotIn("비밀지원처-가나다", self.client.get(path).content.decode(errors="ignore"))
