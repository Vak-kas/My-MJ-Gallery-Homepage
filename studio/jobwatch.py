"""지원처의 채용 공고 확인 (Studio › Profile › Resume › 지원처).

- 잡알리오(job.alio.go.kr, 공공기관 채용정보): 기관 이름으로 지난 3년 공고(등록일·마감일)를 찾음 — 진행 중인 것은 새 공고로,
  끝난 것은 '지난 공고 이력'으로 남기고 그 날짜로 다음 예상 시기를 만듦
- ETRI 채용공고 게시판(etri.re.kr): ETRI 는 잡알리오에 안 올려서 게시판 목록(제목·등록일)을 읽음
- 사람인 공식 API(oapi.saramin.co.kr/job-search): .env 의 SARAMIN_API_KEY 가 있을 때만. 회사 이름으로 찾고 진행 중인 것만
- 회사 채용 사이트(삼성·LG·한화 등)는 화면을 스크립트로 그려서 그냥 읽으면 공고가 안 보임 → 직접 긁지 않음
- 예상 일정: 지난 공고의 접수 기간(월·일)으로 올해·내년 같은 때를 미리 알림 (D-14·D-3·당일)

저장하는 것은 제목·기관·링크·날짜뿐(본문은 안 가져옴). 하루 두 번, 사이트마다 요청 몇 번.
"""

import datetime
import html
import json
import logging
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from notifications.models import Notification
from notifications.service import notify

from . import job_reference
from .models import HiringWindow, JobPosting, JobTarget, JobWatchRun, RoleTodo, TargetRole

logger = logging.getLogger(__name__)

USER_AGENT = "Mozilla/5.0 (compatible; job-watch/1.0)"
ALIO_LIST = "https://job.alio.go.kr/recruit.do"
ALIO_VIEW = "https://job.alio.go.kr/recruitview.do?idx={}"
ALIO_PAGES = 3          # 처음 한 번은 150건(약 3년 치), 그 뒤로는 첫 쪽 50건만
ALIO_YEARS = 3
ETRI_LIST = "https://www.etri.re.kr/kor/bbs/list.etri?b_board_id=ETRI39&nowPage={}"
ETRI_VIEW = "https://www.etri.re.kr/kor/bbs/view.etri?b_board_id=ETRI39&b_idx={}"
ETRI_NAME = "한국전자통신연구원"
OPEN_WITHOUT_DEADLINE_DAYS = 30  # 마감일을 모르는 공고는 등록 뒤 이만큼만 '열려 있음'으로 봄
HISTORY_DAYS = 400               # 지난 공고로 예상 시기를 만들 때 보는 기간 (최근 한 해 남짓)
# 예상 시기·알림에 쓸 공고: 일반 채용만 (기관장 초빙·박사후·인턴·제한경쟁 등은 이력에는 남기되 알리지 않음)
SKIP_TITLE = re.compile(r"원장|소장|초빙|박사후|장애인|청년인턴|체험형|연구연수생|계약직|별정직|위촉|기간제|무기계약|특수사업직|대체인력|육아휴직|부설|학연학생|학·연|학위과정")
WANT_TITLE = re.compile(r"채용|공채|모집|장학생")
SARAMIN_URL = "https://oapi.saramin.co.kr/job-search"
SARAMIN_MAX_CALLS = 60  # 한 번 돌릴 때 (하루 한도 500회)
RUN_EVERY_HOURS = 10
RUN_HOURS = range(8, 23)  # 이 시간대에만
ALERT_DAYS = (14, 3, 0)
PAGE_URL = "/studio/profile/resume/jobs/"

# 줄임말 → 공고에 나오는 정식 이름
KNOWN_ALIASES = {
    "ETRI": "한국전자통신연구원",
    "ADD": "국방과학연구소",
    "KARI": "한국항공우주연구원",
    "NSR": "국가보안기술연구소",
    "KATECH": "한국자동차연구원",
    "KAI": "한국항공우주산업",
    "LIG D&A": "LIG넥스원",
    "SKT": "SK텔레콤",
    "LGU+": "LG유플러스",
}


def _norm(text):
    return re.sub(r"[\s·()（）\[\]㈜]|주식회사|\(주\)", "", str(text or "")).lower()


def target_names(target):
    """공고의 기관·회사 이름과 맞춰 볼 이름들 (긴 것부터). 'ETRI 석사후연수' 처럼 뒤에 말이 붙으면 앞 낱말도 봄."""
    names = [target.name] + [a for a in re.split(r"[,\n]", target.aliases) if a.strip()]
    first = target.name.split()[0] if target.name.split() else ""
    if first and first != target.name:
        names.append(first)
    for name in list(names):
        for short, full in KNOWN_ALIASES.items():
            if _norm(short) == _norm(name) or _norm(name).startswith(_norm(short)):
                names.append(full)
    seen, out = set(), []
    for name in names:
        key = _norm(name)
        if len(key) >= 2 and key not in seen:
            seen.add(key)
            out.append(name.strip())
    return sorted(out, key=lambda n: -len(_norm(n)))


def _match_names(target):
    """맞춰 볼 이름 가운데 믿을 만한 것만: 3글자 이상, 영문 줄임말(ADD·KAI 등 4글자 이하)은 다른 낱말에 섞여 나오므로 뺌."""
    return [n for n in target_names(target) if len(_norm(n)) >= 3 and not (_norm(n).isascii() and len(_norm(n)) <= 4)]


def _matches(target, *texts):
    hay = [_norm(t) for t in texts if t]
    return any(_norm(name) in h for name in _match_names(target) for h in hay)


def http_get(url, headers=None, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "ko", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as res:  # noqa: S310 - 주소는 위의 고정된 두 곳뿐
        return res.read().decode("utf-8", "ignore")


# ── 잡알리오 ─────────────────────────────

def _cell(raw):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", raw))).strip()


def _date(text, short_year=False):
    m = re.search(r"(\d{2,4})\.(\d{1,2})\.(\d{1,2})", text or "")
    if not m:
        return None
    year = int(m.group(1))
    try:
        return datetime.date(year + 2000 if year < 100 else year, int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def parse_alio(page):
    """목록 표의 줄들 → [{id, title, org, posted, deadline, deadline_text}]"""
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", page, flags=re.S):
        m = re.search(r"recruitview\.do\?idx=(\d+)", tr)
        if not m:
            continue
        cells = [_cell(td) for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S)]
        if len(cells) < 8:
            continue
        rows.append({"id": m.group(1), "title": cells[2][:300], "org": cells[3][:160], "posted": _date(cells[6]),
                     "deadline": _date(cells[7]), "deadline_text": cells[7][:40]})
    return rows


def fetch_alio(keyword, pages=1, today=None):
    """기관 이름으로 지난 3년 공고를 찾음 (최근 것부터). 진행 중·마감 모두."""
    today = today or timezone.localdate()
    rows = []
    for page_no in range(1, pages + 1):
        query = {"keyword": keyword, "s_date": f"{today.year - ALIO_YEARS}.{today:%m.%d}", "e_date": f"{today:%Y.%m.%d}", "pageSet": 50, "pageNo": page_no}
        found = parse_alio(http_get(f"{ALIO_LIST}?{urllib.parse.urlencode(query)}"))
        rows += found
        if len(found) < 50:
            break
    return rows


def _korean_name(target):
    """찾을 때 쓸 이름: 정식 한글 이름 가운데 가장 긴 것 ('ETRI' → '한국전자통신연구원')."""
    names = [n for n in _match_names(target) if re.search(r"[가-힣]", n)]
    return names[0] if names else None


def check_alio(targets):
    found, new, cache = 0, [], {}
    for target in targets:
        keyword = _korean_name(target)
        if not keyword or keyword == ETRI_NAME or _norm(keyword).startswith(_norm(ETRI_NAME)):
            continue  # ETRI 는 자체 게시판에서
        if keyword not in cache:
            first_time = not JobPosting.objects.filter(target=target, source="alio").exists()
            cache[keyword] = fetch_alio(keyword, pages=ALIO_PAGES if first_time else 1)
            found += len(cache[keyword])
        for row in cache[keyword]:
            if _matches(target, row["org"], row["title"]):
                new += _save(target, "alio", row["id"], row["title"], row["org"], ALIO_VIEW.format(row["id"]), row["posted"], row["deadline"], row["deadline_text"])
    return found, new


# ── ETRI 채용공고 게시판 ─────────────────────

def parse_etri(page):
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", page, flags=re.S):
        m = re.search(r"b_idx=(\d+)", tr)
        cells = [_cell(td) for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S)]
        if not m or len(cells) < 5:
            continue
        posted = next((d for d in (_date(c) for c in cells[2:]) if d), None)
        rows.append({"id": m.group(1), "title": cells[1][:300], "posted": posted})
    return rows


def check_etri(targets):
    targets = [t for t in targets if any(_norm(n) == _norm(ETRI_NAME) for n in _match_names(t))]
    if not targets:
        return 0, []
    first_time = not JobPosting.objects.filter(source="etri").exists()
    rows = []
    for page_no in range(1, (3 if first_time else 1) + 1):
        found = parse_etri(http_get(ETRI_LIST.format(page_no)))
        rows += found
        if len(found) < 10:
            break
    new = []
    for row in rows:
        for target in targets:
            new += _save(target, "etri", row["id"], row["title"], ETRI_NAME, ETRI_VIEW.format(row["id"]), row["posted"], None, "")
    return len(rows), new


# ── 사람인 (공식 API) ─────────────────────

def _ts(value):
    try:
        return datetime.datetime.fromtimestamp(int(value), tz=datetime.timezone.utc).astimezone(timezone.get_current_timezone()).date()
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def parse_saramin(data):
    jobs = ((data or {}).get("jobs") or {}).get("job") or []
    out = []
    for job in jobs if isinstance(jobs, list) else [jobs]:
        if not isinstance(job, dict) or str(job.get("active", "1")) != "1" or not job.get("id") or not job.get("url"):
            continue
        position = job.get("position") or {}
        company = ((job.get("company") or {}).get("detail") or {}).get("name") or ""
        close = (job.get("close-type") or {}).get("name") or ""
        deadline = _ts(job.get("expiration-timestamp")) if str((job.get("close-type") or {}).get("code")) == "1" else None
        out.append({"id": str(job["id"]), "title": str(position.get("title") or "")[:300], "org": str(company)[:160], "url": str(job["url"])[:600],
                    "posted": _ts(job.get("posting-timestamp")), "deadline": deadline,
                    "deadline_text": deadline.strftime("%y.%m.%d") if deadline else str(close)[:40],
                    "level": str((position.get("experience-level") or {}).get("code", ""))})
    return out


def check_saramin(targets):
    found, new, cache = 0, [], {}
    for target in targets:
        names = _match_names(target)
        if not names:
            continue
        keyword = names[-1]  # 가장 짧은 이름으로 찾음 ('삼성전자 네트워크' → '삼성전자'): 같은 회사는 한 번만 부름
        if keyword not in cache:
            if len(cache) >= SARAMIN_MAX_CALLS:
                break
            query = urllib.parse.urlencode({"access-key": settings.SARAMIN_API_KEY, "keywords": keyword, "sort": "pd", "count": 40})
            data = json.loads(http_get(f"{SARAMIN_URL}?{query}", headers={"Accept": "application/json"}))
            if isinstance(data, dict) and data.get("code") and "jobs" not in data:
                raise RuntimeError(f"사람인 API 오류 {data.get('code')}: {str(data.get('message'))[:120]}")
            cache[keyword] = parse_saramin(data)
            found += len(cache[keyword])
        for job in cache[keyword]:
            if job["level"] == "2":  # 경력만 뽑는 공고는 뺌
                continue
            if _matches(target, job["org"]):
                new += _save(target, "saramin", job["id"], job["title"], job["org"], job["url"], job["posted"], job["deadline"], job["deadline_text"])
    return found, new


def is_open(posting, today=None):
    today = today or timezone.localdate()
    if posting.deadline:
        return posting.deadline >= today
    if posting.posted:
        return (today - posting.posted).days <= OPEN_WITHOUT_DEADLINE_DAYS
    return (timezone.now() - posting.first_seen).days <= OPEN_WITHOUT_DEADLINE_DAYS if posting.first_seen else True


def relevant(target, title):
    """이 지원처에서 알릴 만한 공고인지: 일반 채용만. 지원처 이름이 'ETRI 석사후연수'·'삼성전자 산학장학생' 처럼 전형을 가리키면 그 전형 공고만."""
    kinds = [w for w in ("석사후", "박사후", "장학생", "인턴", "위촉") if w in target.name]
    if kinds:
        return any(w in title for w in kinds)
    if "장학생" in title:
        return False
    return bool(WANT_TITLE.search(title)) and not SKIP_TITLE.search(title) and "석사후" not in title


def apply_reference(target):
    """코드에 적어 둔 '회사별 지난 접수 기간'(출처 있음)을 이름이 맞는 지원처의 지난 공고 이력으로."""
    added = 0
    for company, rounds in job_reference.REFERENCE.items():
        if not _matches(target, company):
            continue
        for label, start, end, source_name, url in rounds:
            first = datetime.date.fromisoformat(start or end)
            title = ("" if re.match(r"\d{4}년", label) else f"{first.year}년 ") + label + ("" if re.search(r"채용|공채|모집|장학생", label) else " 채용")
            _, created = JobPosting.objects.get_or_create(
                source="ref", external_id=f"{_norm(company)}-{start or ''}-{end or ''}"[:60], target=target,
                defaults={"title": f"{title} · 출처 {source_name}"[:300], "org": company, "url": url,
                          "posted": datetime.date.fromisoformat(start) if start else None, "deadline": datetime.date.fromisoformat(end) if end else None,
                          "deadline_text": "", "is_new": False})
            added += created
    return added


def _save(target, source, external_id, title, org, url, posted, deadline, deadline_text):
    posting, created = JobPosting.objects.get_or_create(
        source=source, external_id=external_id, target=target,
        defaults={"title": title, "org": org, "url": url, "posted": posted, "deadline": deadline, "deadline_text": deadline_text},
    )
    if not created and (posting.deadline != deadline or posting.title != title):
        posting.deadline, posting.deadline_text, posting.title = deadline, deadline_text, title
        posting.save(update_fields=["deadline", "deadline_text", "title"])
    if created and not is_open(posting):  # 이미 끝난 공고는 이력으로만 (새 공고 알림 없음)
        posting.is_new = False
        posting.save(update_fields=["is_new"])
        return []
    return [posting] if created else []


# ── 예상 일정 ─────────────────────────────

SEASON_RE = re.compile(r"(\d{1,2})\s*/\s*(\d{1,2})\s*[~\-–]\s*(?:(\d{1,2})\s*/\s*)?(\d{1,2})|[~]\s*(\d{1,2})\s*/\s*(\d{1,2})")


def parse_season(text):
    """'상반기 3/3~3/18, 하반기 8/31~9/13' → [(이름, 시작월, 시작일, 끝월, 끝일)].
    접수 기간(3/3~3/18)과 '~9/20'(그날까지)만 봄 — '2/1 임용' 같은 날짜 하나는 접수 기간이 아니라서 뺌."""
    out = []
    for part in re.split(r"[,;.]\s+|,", text or ""):
        m = SEASON_RE.search(part)
        if not m:
            continue
        if m.group(5):  # '~9/20': 마감만 앎
            sm, sd, em, ed = int(m.group(5)), int(m.group(6)), None, None
        else:
            sm, sd = int(m.group(1)), int(m.group(2))
            em, ed = int(m.group(3)) if m.group(3) else sm, int(m.group(4))
        if not (1 <= sm <= 12 and 1 <= sd <= 31) or (em and not (1 <= em <= 12 and 1 <= ed <= 31)):
            continue
        label = re.sub(r"^\s*\d{4}년?\s*", "", re.sub(r"[\s:·(（]+$", "", part[:m.start()])).strip(" ~")[-40:]
        out.append((label, sm, sd, em, ed))
    return out


def _yday(month, day):
    return (datetime.date(2001, month, min(day, 28)) - datetime.date(2001, 1, 1)).days


def _near(a, b, days):
    gap = abs(_yday(*a) - _yday(*b))
    return min(gap, 365 - gap) <= days


def sync_windows(target):
    """직접 적은 '지난 접수 시기'를 예상 시기로 (바뀌었을 때만 다시 만듦), 그다음 모은 지난 공고로 빈 곳을 채움."""
    wanted = parse_season(target.season_text)
    manual = [w for w in target.windows.all() if not w.auto]
    if wanted != [(w.label, w.start_month, w.start_day, w.end_month, w.end_day) for w in manual]:
        target.windows.filter(auto=False).delete()
        HiringWindow.objects.bulk_create([HiringWindow(target=target, label=l, start_month=sm, start_day=sd, end_month=em, end_day=ed,
                                                       basis="직접 적은 지난 접수 시기") for l, sm, sd, em, ed in wanted])
    apply_reference(target)
    rebuild_auto_windows(target)


def _short_title(title):
    title = re.sub(r"\s*·\s*출처 .*$", "", title)
    title = re.sub(r"^\s*(\[[^\]]*\]|\([^)]*\))\s*", "", title)
    title = re.sub(r"한국전자통신연구원|국방과학연구소|한국항공우주연구원|한국자동차연구원", "", title)
    return re.sub(r"\s+", " ", re.sub(r"채용\s*공고|공개채용\s*공고|공고$", lambda m: m.group(0).replace(" 공고", "").replace("공고", ""), title)).strip()[:40]


def rebuild_auto_windows(target, today=None):
    """모은 지난 공고(최근 한 해 남짓)의 등록일~마감일을 예상 시기로. 직접 적은 시기와 2주 안쪽으로 겹치면 만들지 않음."""
    today = today or timezone.localdate()
    manual = [(w.start_month, w.start_day) for w in target.windows.all() if not w.auto]
    manual_ends = [(w.end_month, w.end_day) for w in target.windows.all() if not w.auto and w.end_month and w.end_day]
    keep = {(w.start_month, w.start_day, w.end_month, w.end_day, w.label): w for w in target.windows.all() if w.auto}
    wanted = {}
    since = today - datetime.timedelta(days=HISTORY_DAYS)
    recent = [p for p in target.postings.all() if (p.posted or p.deadline) and (p.posted or p.deadline) >= since]
    for posting in sorted(recent, key=lambda p: (p.posted or p.deadline, p.id), reverse=True):
        if not relevant(target, posting.title):
            continue
        first = posting.posted or posting.deadline  # 등록일을 모르면 마감일만
        start = (first.month, first.day)
        if any(_near(start, m, 14) for m in manual) or any(_near(start, (k[0], k[1]), 20) for k in wanted):
            continue
        if not posting.posted and (any(_near(start, e, 5) for e in manual_ends) or any(k[2] and _near(start, (k[2], k[3]), 5) for k in wanted)):
            continue  # 마감일만 아는 기록이 이미 잡힌 접수 기간의 마감과 같은 때
        end = (posting.deadline.month, posting.deadline.day) if posting.posted and posting.deadline and posting.deadline >= posting.posted else (None, None)
        period = f"{first:%Y.%m.%d}" + (f"~{posting.deadline:%m.%d}" if end[0] else (" 등록" if posting.posted else " 마감"))
        wanted[(start[0], start[1], end[0], end[1], _short_title(posting.title))] = (f"{period} · {posting.title}"[:160], posting.url)
    for key, window in keep.items():
        if key not in wanted:
            window.delete()
    for key, (basis, url) in wanted.items():
        if key in keep:
            if keep[key].basis != basis:
                HiringWindow.objects.filter(pk=keep[key].pk).update(basis=basis, basis_url=url)
            continue
        HiringWindow.objects.create(target=target, label=key[4], start_month=key[0], start_day=key[1], end_month=key[2], end_day=key[3], auto=True, basis=basis, basis_url=url)


def _on(year, month, day):
    while day > 27:
        try:
            return datetime.date(year, month, day)
        except ValueError:
            day -= 1
    return datetime.date(year, month, day)


def next_occurrence(window, today):
    """(시작, 끝, 지금 접수 기간인지) — 지난 공고의 월·일을 올해나 내년에 놓음."""
    for year in (today.year, today.year + 1):
        start = _on(year, window.start_month, window.start_day)
        end = _on(year + (1 if window.end_month and window.end_month < window.start_month else 0), window.end_month, window.end_day) if window.end_month and window.end_day else start
        if end >= today:
            return start, end, start <= today <= end
    return start, end, False


def upcoming(today=None, days=400):
    today = today or timezone.localdate()
    items = []
    for window in HiringWindow.objects.select_related("target").filter(target__watch=True).exclude(target__status__in=("skip", "failed", "passed")):
        start, end, open_now = next_occurrence(window, today)
        if (start - today).days <= days:
            items.append({"window": window, "target": window.target, "start": start, "end": end, "open_now": open_now, "days": (start - today).days})
    return sorted(items, key=lambda x: (x["start"], x["target"].order))


def send_window_alerts(today=None):
    today = today or timezone.localdate()
    sent = 0
    for item in upcoming(today, days=max(ALERT_DAYS)):
        days, window, target = item["days"], item["window"], item["target"]
        if days not in ALERT_DAYS:
            continue
        mark = f"{item['start'].isoformat()}:{days}"
        if window.alerted == mark:
            continue
        window.alerted = mark
        window.save(update_fields=["alerted"])
        when = "오늘부터일 수 있어요" if days == 0 else f"{days}일 뒤({item['start']:%m/%d})쯤"
        if window.end_month and window.end_day:
            period = f"접수 {window.start_month}/{window.start_day}~{window.end_month}/{window.end_day}"
        else:  # 마감 날짜만 아는 경우
            period = f"마감 {window.start_month}/{window.start_day}"
            when = "오늘이 마감일 수 있어요" if days == 0 else f"마감이 {days}일 뒤({item['start']:%m/%d})쯤"
        basis = f" (근거: {window.basis})" if window.auto and window.basis else ""
        notify(Notification.KIND_CAREER, f"📅 {target.name} {window.label or '채용'} — {when}",
               f"지난 공고 기준 {period}{basis}. 확정 일정이 아니니 채용 사이트에서 공고를 확인하세요."[:300], PAGE_URL)
        sent += 1
    return sent


# ── 한 번 돌리기 ─────────────────────────────

def run(notify_new=True):
    """모든 출처를 한 번 확인. 새 공고는 지원처별로 알림 하나."""
    targets = list(JobTarget.objects.filter(watch=True))
    result = {"new": [], "runs": []}
    jobs = [("alio", lambda: check_alio([t for t in targets if t.source == "alio"])), ("etri", lambda: check_etri(targets))]
    if settings.SARAMIN_API_KEY:
        jobs.append(("saramin", lambda: check_saramin([t for t in targets if t.source != "alio"])))
    for source, job in jobs if targets else []:
        try:
            found, new = job()
            row = JobWatchRun.objects.create(source=source, ok=True, found=found, new=len(new))
            result["new"] += new
        except (OSError, ValueError, RuntimeError, urllib.error.URLError) as exc:
            logger.warning("공고 확인 실패 (%s)", source, exc_info=True)
            row = JobWatchRun.objects.create(source=source, ok=False, message=str(exc)[:300])
        result["runs"].append(row)
    for target in targets:  # 모은 지난 공고(와 적어 둔 지난 접수 기간)로 예상 시기를 다시 맞춤
        apply_reference(target)
        rebuild_auto_windows(target)
    if notify_new:
        by_target, told = {}, set()
        for posting in result["new"]:
            if not relevant(posting.target, posting.title):
                posting.is_new = False
                posting.save(update_fields=["is_new"])
                continue
            if (posting.source, posting.external_id) in told:  # 같은 공고가 같은 회사의 여러 지원처에 걸리면 한 번만 알림
                continue
            told.add((posting.source, posting.external_id))
            by_target.setdefault(posting.target, []).append(posting)
        for target, postings in by_target.items():
            first = postings[0]
            more = f" 외 {len(postings) - 1}건" if len(postings) > 1 else ""
            notify(Notification.KIND_CAREER, f"💼 {target.name} 새 공고: {first.title[:80]}{more}",
                   f"{first.org} · " + (f"마감 {first.deadline_text}" if first.deadline_text else f"등록 {first.posted:%m.%d}" if first.posted else "마감은 공고 확인"), PAGE_URL)
    result["alerts"] = send_window_alerts()
    JobWatchRun.objects.filter(ran_at__lt=timezone.now() - datetime.timedelta(days=60)).delete()
    return result


def due(now):
    if timezone.localtime(now).hour not in RUN_HOURS or not JobTarget.objects.filter(watch=True).exists():
        return False
    last = JobWatchRun.objects.first()
    return last is None or (now - last.ran_at).total_seconds() >= RUN_EVERY_HOURS * 3600


def start_in_background():
    """cron 을 붙잡지 않도록 manage.py job_watch 를 따로 띄움. 겹쳐 뜨지 않게 '시작함' 한 줄을 먼저 남김."""
    JobWatchRun.objects.create(source="start", ok=True, message="확인 시작")
    subprocess.Popen([sys.executable, str(Path(settings.BASE_DIR) / "manage.py"), "job_watch"],  # noqa: S603
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


# ── 엑셀(.xlsx) 가져오기 ─────────────────────

def read_xlsx(file):
    """{시트 이름: [[칸, …], …]} — 값만 (표준 라이브러리로, 빈 칸은 '')."""
    with zipfile.ZipFile(file) as z:
        names = set(z.namelist())
        if sum(i.file_size for i in z.infolist()) > 30 * 1024 * 1024:
            raise ValueError("파일이 너무 커요.")
        strip = lambda raw: re.sub(r"<(/?)[A-Za-z0-9]+:", r"<\1", raw.decode("utf-8", "ignore"))  # 이름공간 접두사(x:) 떼기
        shared = []
        if "xl/sharedStrings.xml" in names:
            for si in re.findall(r"<si>(.*?)</si>", strip(z.read("xl/sharedStrings.xml")), flags=re.S):
                shared.append(html.unescape("".join(re.findall(r"<t[^>]*>(.*?)</t>", si, flags=re.S))))
        titles = [html.unescape(t) for t in re.findall(r'<sheet [^>]*?name="([^"]+)"', strip(z.read("xl/workbook.xml")))]
        sheets = {}
        for index, title in enumerate(titles, 1):
            path = f"xl/worksheets/sheet{index}.xml"
            if path not in names:
                continue
            rows = []
            for row in re.findall(r"<row[^>]*>(.*?)</row>", strip(z.read(path)), flags=re.S):
                cells = {}
                for attrs, body in re.findall(r"<c ([^>]*?)(?:/>|>(.*?)</c>)", row, flags=re.S):
                    ref = re.search(r'r="([A-Z]+)\d+"', attrs)
                    if not ref:
                        continue
                    col = 0
                    for ch in ref.group(1):
                        col = col * 26 + ord(ch) - 64
                    value = re.search(r"<v>(.*?)</v>", body or "", flags=re.S)
                    if value:
                        text = shared[int(value.group(1))] if 't="s"' in attrs and value.group(1).isdigit() and int(value.group(1)) < len(shared) else html.unescape(value.group(1))
                    else:
                        text = html.unescape("".join(re.findall(r"<t[^>]*>(.*?)</t>", body or "", flags=re.S)))
                    cells[col] = text.strip()
                if cells:
                    rows.append([cells.get(i, "") for i in range(1, max(cells) + 1)])
            sheets[title] = rows
    return sheets


def _table(rows, *must):
    """머리줄(must 낱말이 모두 있는 줄)을 찾아 [{머리글: 값}] 로."""
    for index, row in enumerate(rows):
        if all(any(word in cell for cell in row) for word in must):
            header = row
            return [{header[i]: (r[i] if i < len(r) else "") for i in range(len(header)) if header[i]} for r in rows[index + 1:] if any(r)]
    return []


def _pick(row, *words):
    for key, value in row.items():
        if any(word in key for word in words):
            return value.strip()
    return ""


def _sheet(sheets, *words, exclude=()):
    for title, rows in sheets.items():
        if all(w in title for w in words) and not any(x in title for x in exclude):
            return rows
    return []


def _period_end(text):
    """'2027.03~04' · '2027.08 말~2027.09' · '2028.02' → 그 기간의 마지막 달 말일"""
    found = re.findall(r"(?:(\d{4})\.)?(\d{1,2})(?!\d)", text or "")
    year = None
    last = None
    for y, m in found:
        year = int(y) if y else year
        if year and 1 <= int(m) <= 12:
            last = (year, int(m))
    if not last:
        return None
    return _on(last[0], last[1], 31)


def import_strategy(sheets):
    """취업 전략 엑셀 → 지원처·예상 일정·할 일. 다시 올리면 이름이 같은 것은 고치고 새 것만 더함."""
    stats = {"targets": 0, "updated": 0, "windows": 0, "todos": 0}
    order = JobTarget.objects.count()

    def upsert(name, **fields):
        nonlocal order
        name = name.strip()[:120]
        if not name:
            return None
        target = next((t for t in JobTarget.objects.all() if _norm(t.name) == _norm(name)), None)
        if target is None:
            target = JobTarget(name=name, order=order)
            order += 1
            stats["targets"] += 1
        else:
            stats["updated"] += 1
        for key, value in fields.items():
            if value:
                setattr(target, key, value)
        if "alio.go.kr" in (target.careers_url or ""):
            target.source = "alio"
        elif not target.pk:
            target.source = "saramin"
        target.save()
        return target

    for row in _table(_sheet(sheets, "지원처", exclude=("원본",)), "기관", "직무"):
        url = _pick(row, "링크", "사이트")
        upsert(_pick(row, "기관", "기업"), grade=_pick(row, "등급")[:1].upper() if _pick(row, "등급")[:1].upper() in "SABC" else "",
               role=_pick(row, "직무")[:200], keywords=_pick(row, "키워드")[:300], hire_type=_pick(row, "채용 유형", "유형")[:80],
               careers_url=url[:500] if url.startswith("http") else "", check_note=_pick(row, "확인 사항", "확인")[:300], memo=_pick(row, "메모"))

    for row in _table(_sheet(sheets, "산학"), "프로그램"):
        url = _pick(row, "링크")
        memo = " · ".join(x for x in (f"과거 모집 {_pick(row, '과거')}" if _pick(row, "과거") else "", _pick(row, "우선 행동", "행동")) if x)
        upsert(f"{_pick(row, '기업')} {_pick(row, '프로그램')}".strip(), role=_pick(row, "직무")[:200], hire_type="산학·연구장학생",
               careers_url=url[:500] if url.startswith("http") else "", check_note=_pick(row, "자격")[:300], memo=memo)

    # 원본 지원처: 지난 공고의 접수 시기·전형·요건을 이름이 맞는 지원처에 붙임
    originals = _table(_sheet(sheets, "원본", "지원처"), "기관", "채용 시기")
    targets = list(JobTarget.objects.all())
    leftovers = []
    for row in originals:
        name, season = _pick(row, "기관", "기업"), _pick(row, "채용 시기")
        detail = "\n".join(f"{label}: {value}" for label, value in (
            ("전형", _pick(row, "전형")), ("어학", _pick(row, "어학")), ("학위·필수", _pick(row, "학위", "필수")), ("목표 스펙", _pick(row, "목표 스펙", "스펙")),
            ("위치", _pick(row, "위치")), ("초봉 하한(만원)", _pick(row, "초봉 하한")), ("근거", _pick(row, "확인 수준"))) if value and value != "미확인")
        contained = [t for t in targets if len(_norm(t.name)) >= 2 and _norm(t.name) in _norm(name)]
        best = [t for t in contained if len(_norm(t.name)) == max(len(_norm(c.name)) for c in contained)] if contained else []
        first = _norm(name.split()[0]) if name.split() else ""
        if not best and any(len(first) >= 2 and _norm(t.name).startswith(first) for t in targets):
            leftovers.append((name, season))  # 같은 회사의 부서들이 이미 있음 → 새로 만들지 않고 아래에서 시기만 나눠 줌
            continue
        if not best:
            created = upsert(name, role=_pick(row, "직무")[:200], hire_type=_pick(row, "구간")[:80])
            if created:
                targets.append(created)
                best = [created]
        for target in best:
            if season and season != "미확인" and parse_season(season):
                target.season_text = season[:300]
            if detail and detail not in target.memo:
                target.memo = (target.memo + "\n" + detail).strip()
            target.save()
        leftovers.append((name, season))
    for target in JobTarget.objects.filter(season_text=""):  # 같은 회사의 다른 부서: 첫 낱말이 같으면 그 시기를 따름
        first = _norm(target.name.split()[0])
        for name, season in leftovers:
            if len(first) >= 2 and _norm(name).startswith(first) and parse_season(season):
                target.season_text = season[:300]
                target.save()
                break
    for target in JobTarget.objects.all():
        sync_windows(target)
    stats["windows"] = HiringWindow.objects.count()

    def todos(role_title, note, items):
        if not items:
            return
        role, _ = TargetRole.objects.get_or_create(title=role_title, defaults={"fit_note": note, "status": "preparing", "order": TargetRole.objects.count()})
        have = set(role.todos.values_list("text", flat=True))
        for text, category, due in items:
            text = text.strip()[:300]
            if text and text not in have:
                RoleTodo.objects.create(role=role, text=text, category=category, due=due, order=len(have))
                have.add(text)
                stats["todos"] += 1

    roadmap = _table(_sheet(sheets, "원본", "로드맵"), "시기", "할 일") or _table(_sheet(sheets, "로드맵"), "시기")
    todos("취업 로드맵", "엑셀의 로드맵에서 가져온 할 일 (예상 일정 기준)", [
        (f"[{_pick(r, '시기')}] " + " — ".join(x for x in (_pick(r, "할 일", "핵심 목표"), _pick(r, "실행 내용")) if x), "etc", _period_end(_pick(r, "시기")))
        for r in roadmap if _pick(r, "시기")])
    spec_category = {"논문": "experience", "학회": "experience", "영어": "cert", "TOEIC": "cert", "학점": "etc", "포트폴리오": "document", "표준": "skill", "코딩": "skill"}
    todos("목표 스펙", "엑셀의 목표 스펙에서 가져온 것 (권장선은 추정)", [
        (f"{_pick(r, '항목')}: 최소 {_pick(r, '최소')}" + (f" / 권장 {_pick(r, '권장')}" if _pick(r, "권장") else ""),
         next((cat for word, cat in spec_category.items() if word in _pick(r, "항목")), "etc"), None)
        for r in _table(_sheet(sheets, "목표스펙") or _sheet(sheets, "목표", "스펙"), "항목", "최소") if _pick(r, "항목") and "신원" not in _pick(r, "항목")])
    return stats
