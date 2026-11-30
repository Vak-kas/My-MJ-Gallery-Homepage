"""Profile › Resume › 지원처: 엑셀 가져오기, 공고 모으기(잡알리오·사람인), 예상 일정 알림 — 관리자만."""

import datetime
import io
import json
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

ALIO_PAGE = """<table><thead><tr><th>번호</th></tr></thead><tbody>
<tr><td><input name="idxs" value="900"/></td><td>3</td><td class="left"><a href="/recruitview.do?idx=900" target="_blank"/>2027년 제1차 정규직(연구직) 채용 공고</a></td>
 <td>한국전자통신연구원</td><td> 대전 </td><td> 정규직 </td><td>2026.11.27</td><td> 26.12.14</br><span class="orange">D-13</span></td><td>진행중</td></tr>
<tr><td><input name="idxs" value="901"/></td><td>2</td><td class="left"><a href="/recruitview.do?idx=901"/>국립공원지킴이 채용</a></td>
 <td>국립공원공단</td><td>전남</td><td>비정규직</td><td>2026.11.30</td><td>26.12.10</td><td>진행중</td></tr>
<tr><td><input name="idxs" value="902"/></td><td>1</td><td class="left"><a href="/recruitview.do?idx=902"/>[한국전자통신연구원 부설] 국가보안기술연구소 연구직 공채</a></td>
 <td>기타 부설기관</td><td>대전</td><td>정규직</td><td>2026.11.20</td><td>26.12.05</td><td>진행중</td></tr>
</tbody></table>"""


def saramin_job(job_id, title, company, level=1, active=1, close_code="1"):
    return {"id": job_id, "url": f"https://www.saramin.co.kr/zf_user/jobs/relay/view?rec_idx={job_id}&utm_source=job-search-api", "active": active,
            "company": {"detail": {"name": company}}, "position": {"title": title, "experience-level": {"code": level, "name": "신입"}},
            "posting-timestamp": "1795996800", "expiration-timestamp": "1798675200", "close-type": {"code": close_code, "name": "접수마감일"}}


class JobTestBase(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_superuser("admin", "a@example.com", "pw")
        self.member = User.objects.create_user("member", "m@example.com", "pw")
        self.client.force_login(self.admin)

    def import_file(self, data=None, name="전략.xlsx"):
        return self.client.post(reverse("studio:job_import"), {"file": SimpleUploadedFile(name, data or make_xlsx(SHEETS))})


class ImportTests(JobTestBase):
    def test_import_makes_targets_windows_and_todos_and_is_repeatable(self):
        self.import_file()
        names = list(JobTarget.objects.values_list("name", flat=True))
        self.assertEqual(names, ["ETRI", "삼성전자 네트워크", "한화시스템", "LIG D&A", "쏠리드", "LG전자 LGE Members", "덕산넵코어스"])
        etri, samsung, lig, solid = (JobTarget.objects.get(name=n) for n in ("ETRI", "삼성전자 네트워크", "LIG D&A", "쏠리드"))
        self.assertEqual((etri.grade, etri.source, etri.role, etri.careers_url), ("S", "alio", "6G·NTN", "https://job.alio.go.kr/"))
        self.assertEqual((solid.grade, solid.careers_url, solid.check_note, solid.source), ("C", "", "자격 확인", "saramin"))   # 빈 칸을 건너뛰어도 칸이 안 밀림
        self.assertEqual([(w.label, w.start_month, w.start_day, w.end_month, w.end_day) for w in lig.windows.all()], [("상반기", 3, 3, 3, 18), ("하반기", 8, 31, 9, 13)])
        self.assertEqual([(w.start_month, w.start_day, w.end_day) for w in etri.windows.all()], [(9, 2, 17)])   # '2/1 임용'은 접수 기간이 아님
        self.assertEqual(samsung.season_text, "하반기 9/8~9/15, 상반기는 3월 중순")   # 같은 회사의 다른 부서도 그 시기를 따름
        self.assertIn("전형: 서류 → 면접", lig.memo)
        self.assertFalse(JobTarget.objects.get(name="덕산넵코어스").windows.exists())
        roadmap = TargetRole.objects.get(title="취업 로드맵")
        self.assertEqual([(t.text, str(t.due)) for t in roadmap.todos.order_by("id")], [("[2026.12~2027.02] OPIc 첫 응시", "2027-02-28"), ("[2027.08 말~2027.09] 동시 지원", "2027-09-30")])
        self.assertEqual(list(TargetRole.objects.get(title="목표 스펙").todos.values_list("text", "category")), [("TOEIC: 최소 700 / 권장 800 이상", "cert")])
        # 상태를 바꾼 뒤 다시 올려도 늘지 않고 내 상태는 그대로
        self.client.post(reverse("studio:job_target_status", args=[lig.id]), {"status": "applied"})
        res = self.import_file()
        self.assertEqual((JobTarget.objects.count(), HiringWindow.objects.count(), roadmap.todos.count()), (7, 6, 2))
        self.assertEqual(JobTarget.objects.get(name="LIG D&A").status, "applied")
        self.assertEqual(res.status_code, 302)

    def test_bad_files_are_refused(self):
        for data, name in ((b"not a zip", "a.xlsx"), (make_xlsx(SHEETS), "a.xls"), (make_xlsx({"메모": [["아무 표"]]}), "a.xlsx")):
            self.import_file(data, name)
        self.assertFalse(JobTarget.objects.exists())


class WatchTests(JobTestBase):
    def setUp(self):
        super().setUp()
        self.import_file()

    def test_alio_matches_by_institution_name_and_notifies_once(self):
        with mock.patch.object(jobwatch, "http_get", return_value=ALIO_PAGE) as get:
            result = jobwatch.run()
        self.assertEqual(get.call_count, 1)   # 줄이 적으면 다음 쪽은 안 읽음
        self.assertIn("job.alio.go.kr/recruit.do", get.call_args[0][0])
        self.assertEqual(JobPosting.objects.count(), 2)   # 부설 연구소 공고(제목에 기관 이름)도 같이 걸림
        posting = JobPosting.objects.get(external_id="900")
        self.assertEqual((posting.target.name, posting.source, posting.external_id, posting.org, str(posting.posted), str(posting.deadline), posting.url),
                         ("ETRI", "alio", "900", "한국전자통신연구원", "2026-11-27", "2026-12-14", "https://job.alio.go.kr/recruitview.do?idx=900"))
        note = Notification.objects.get(kind="career")
        self.assertIn("ETRI 새 공고: 2027년 제1차 정규직(연구직) 채용 공고", note.title)
        self.assertIn("외 1건", note.title)   # 지원처마다 알림 하나로 묶음
        self.assertEqual(note.url, "/studio/profile/resume/jobs/")
        run = JobWatchRun.objects.get(source="alio")
        self.assertEqual((run.ok, run.found, run.new, len(result["new"])), (True, 3, 2, 2))
        with mock.patch.object(jobwatch, "http_get", return_value=ALIO_PAGE):   # 다시 돌려도 같은 공고는 알리지 않음
            jobwatch.run()
        self.assertEqual((JobPosting.objects.count(), Notification.objects.filter(kind="career").count()), (2, 1))

    def test_alias_lets_a_target_match_title(self):
        JobTarget.objects.create(name="NSR", aliases="국가보안기술연구소", source="alio")
        with mock.patch.object(jobwatch, "http_get", return_value=ALIO_PAGE):
            jobwatch.run()
        self.assertEqual(sorted(JobPosting.objects.values_list("target__name", "external_id")), [("ETRI", "900"), ("ETRI", "902"), ("NSR", "902")])

    def test_saramin_only_with_key_and_only_matching_open_entry_level(self):
        with mock.patch.object(jobwatch, "http_get", return_value=ALIO_PAGE) as get:
            jobwatch.run()
        self.assertFalse(any("saramin" in c[0][0] for c in get.call_args_list))   # 키가 없으면 부르지 않음
        JobPosting.objects.all().delete()
        Notification.objects.all().delete()
        answers = {"한화시스템": [saramin_job(1, "2027 상반기 신입사원 채용", "한화시스템(주)"), saramin_job(2, "경력 채용", "한화시스템(주)", level=2),
                             saramin_job(3, "한화시스템 협력사 채용", "(주)다른회사"), saramin_job(4, "마감된 공고", "한화시스템(주)", active=0)],
                   "삼성전자": [saramin_job(5, "삼성전자 DX 신입 공채", "삼성전자(주)")]}
        calls = []

        def fake(url, headers=None, timeout=25):
            if "alio" in url:
                return "<table></table>"
            calls.append(url)
            self.assertEqual(headers, {"Accept": "application/json"})
            keyword = next(k for k in list(answers) + ["LIG", "쏠리드", "LG전자", "덕산넵코어스"] if __import__("urllib.parse").parse.quote(k) in url or k in url)
            return json.dumps({"jobs": {"count": 1, "job": answers.get(keyword, [])}})

        with override_settings(SARAMIN_API_KEY="k-secret"), mock.patch.object(jobwatch, "http_get", side_effect=fake):
            jobwatch.run()
        self.assertTrue(all("access-key=k-secret" in u and "oapi.saramin.co.kr/job-search" in u for u in calls))
        self.assertFalse(any("ETRI" in u for u in calls))   # 잡알리오로 보는 곳은 사람인에 안 물음
        self.assertEqual(sorted(JobPosting.objects.values_list("target__name", "external_id")), [("삼성전자 네트워크", "5"), ("한화시스템", "1")])
        hanwha = JobPosting.objects.get(external_id="1")
        self.assertEqual((hanwha.org, hanwha.source), ("한화시스템(주)", "saramin"))
        self.assertIn("utm_source=job-search-api", hanwha.url)   # 사람인이 준 주소 그대로
        self.assertEqual(Notification.objects.filter(kind="career").count(), 2)

    def test_failure_is_recorded_and_other_source_still_runs(self):
        def fake(url, headers=None, timeout=25):
            if "alio" in url:
                raise OSError("timeout")
            return json.dumps({"code": 4, "message": "daily limit"})

        with override_settings(SARAMIN_API_KEY="k"), mock.patch.object(jobwatch, "http_get", side_effect=fake):
            jobwatch.run()
        runs = {r.source: r for r in JobWatchRun.objects.all()}
        self.assertEqual((runs["alio"].ok, runs["saramin"].ok), (False, False))
        self.assertIn("사람인 API 오류 4", runs["saramin"].message)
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
        self.assertTrue(Notification.objects.filter(title__contains="ETRI").exists() is False)   # ETRI 는 9/2 → 8/17 은 16일 전

    def test_upcoming_order_and_open_now(self):
        items = jobwatch.upcoming(datetime.date(2027, 3, 10))
        first = {(i["target"].name, i["window"].label): i for i in items}
        self.assertTrue(first[("LIG D&A", "상반기")]["open_now"])
        self.assertTrue(first[("한화시스템", "상반기")]["open_now"])
        self.assertEqual(first[("LIG D&A", "하반기")]["days"], 174)
        self.assertEqual([i["start"] for i in items], sorted(i["start"] for i in items))

    def test_due_twice_a_day_and_command(self):
        nine = timezone.make_aware(datetime.datetime(2027, 3, 1, 9, 0))
        self.assertTrue(jobwatch.due(nine))
        self.assertFalse(jobwatch.due(timezone.make_aware(datetime.datetime(2027, 3, 1, 3, 0))))   # 밤에는 안 함
        with mock.patch.object(jobwatch.subprocess, "Popen") as popen:
            jobwatch.start_in_background()
        self.assertIn("job_watch", popen.call_args[0][0])
        self.assertFalse(jobwatch.due(timezone.now() + datetime.timedelta(hours=1)) and timezone.localtime().hour in jobwatch.RUN_HOURS)
        with mock.patch.object(jobwatch, "http_get", return_value=ALIO_PAGE):
            call_command("job_watch", stdout=io.StringIO())
        self.assertEqual(JobPosting.objects.count(), 2)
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
        self.assertNotIn("옛날에마감된것", page)   # 마감 지난 공고는 목록에서 빠짐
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
