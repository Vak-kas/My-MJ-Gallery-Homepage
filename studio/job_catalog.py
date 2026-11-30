"""지원처 추천 목록 (무선통신·보안 연구개발 쪽) 과, 담으면 생기는 '갖춰야 할 것' 목록.

화면에서 골라 담으면 지원처가 만들어지고 그 곳의 요건이 할 일로 들어간다. 요건 가운데 학점·어학·학위처럼
Studio 에 이미 넣어 둔 내 정보로 알 수 있는 것은 rule 로 적어 두어 저절로 확인된다(my_spec).

요건은 2026년 공고를 정리한 자료 기준이라 해마다 달라질 수 있다 — 지원 전에 공고 원문을 꼭 확인.
여기에는 누구에게나 공개된 사실(회사·직무·공고 요건)만 적는다. 내 우선순위·메모·지원 상태는 DB 에만 있다.
"""

import json
import re

from .models import Certification, Education, Publication

OPIC = ["NL", "NM", "NH", "IL", "IM1", "IM2", "IM3", "IH", "AL"]
TOSS = ["NL", "NM", "NH", "IL", "IM1", "IM2", "IM3", "IH", "AL", "AM", "AH"]

GPA = lambda low, scale=4.5: {"kind": "gpa", "min": low, "scale": scale}
LANG_ANY = {"kind": "lang_any"}
SPEAKING = {"kind": "speaking"}
MASTER = {"kind": "degree", "min": "master"}
PAPER = {"kind": "paper"}

# 어디에나 들어가는 것
COMMON = [
    ("document", "이력서·자기소개서 문항 써 두기 (Resume 의 문항 답변)", None),
    ("document", "공고 원문에서 모집 분야·자격·제출 서류 확인", None),
]
MILITARY = ("etc", "병역필(또는 면제)·해외여행 결격 없음", None)

# (분류, 할 일, 자동 확인 규칙)
CATALOG = [
    # ── 표준·연구 ──
    {"key": "lg-cto", "name": "LG전자 CTO", "category": "대기업 · 통신 표준", "role": "통신 표준·프로토콜 (Radio Protocol / Security Standard)", "hire_type": "신입·산학",
     "url": "https://careers.lg.com/", "aliases": "LG전자", "process": "서류 → 인적성/AI면접 → 1차 면접 → 2차 면접 → 채용검진",
     "todos": [("test", "LG 인적성검사·AI면접 준비", None), ("paper", "표준·프로토콜 관련 연구 실적 정리 (3GPP·IEEE 802.11)", PAPER)]},
    {"key": "samsung-research", "name": "삼성리서치", "category": "대기업 · 통신 표준", "role": "6G·통신 표준 (3GPP, NTN, Wi-Fi)", "hire_type": "신입 공채",
     "url": "https://www.samsungcareers.com/", "aliases": "삼성전자", "process": "지원서 → 직무적합성평가 → GSAT → 면접 → 건강검진",
     "todos": [("lang", "OPIc 또는 토익스피킹 성적 (삼성은 이 두 시험만 인정, 최소 등급은 직무별)", SPEAKING), ("test", "GSAT 준비", None),
               ("paper", "표준·논문 실적 (삼성리서치는 사실상 필요)", PAPER)]},
    {"key": "samsung-network", "name": "삼성전자 네트워크", "category": "대기업 · 통신 표준", "role": "기지국 SW (RAN, MAC/RRC)", "hire_type": "신입 공채",
     "url": "https://www.samsungcareers.com/", "aliases": "삼성전자", "process": "지원서 → 직무적합성평가 → GSAT → 면접 → 건강검진",
     "todos": [("lang", "OPIc 또는 토익스피킹 성적 (삼성은 이 두 시험만 인정)", SPEAKING), ("test", "GSAT 준비", None), ("test", "SW 역량테스트(코딩) 준비", None)]},
    {"key": "samsung-mx", "name": "삼성전자 MX", "category": "대기업 · 통신 표준", "role": "단말 통신 SW (Wi-Fi, LTE/NR)", "hire_type": "신입 공채",
     "url": "https://www.samsungcareers.com/", "aliases": "삼성전자", "process": "지원서 → 직무적합성평가 → GSAT → 면접 → 건강검진",
     "todos": [("lang", "OPIc 또는 토익스피킹 성적 (삼성은 이 두 시험만 인정)", SPEAKING), ("test", "GSAT 준비", None), ("test", "SW 역량테스트(코딩) 준비", None)]},
    {"key": "samsung-lsi", "name": "삼성전자 System LSI", "category": "대기업 · 통신 표준", "role": "모뎀 Protocol SW (3GPP 프로토콜 구현)", "hire_type": "신입 공채",
     "url": "https://www.samsungcareers.com/", "aliases": "삼성전자", "process": "지원서 → 직무적합성평가 → GSAT → 면접 → 건강검진",
     "todos": [("lang", "OPIc 또는 토익스피킹 성적 (삼성은 이 두 시험만 인정)", SPEAKING), ("test", "GSAT 준비", None), ("test", "SW 역량테스트(코딩) 준비", None)]},
    {"key": "lg-members", "name": "LG전자 산학장학생 (LGE Members)", "category": "산학·연구장학생", "role": "IT/Communication R&D", "hire_type": "산학장학생",
     "url": "https://careers.lg.com/", "aliases": "LG전자", "process": "서류 → 면접 (석·박사 재학 중 선발)",
     "todos": [("grade", "석사 재학 학기·졸업 시점이 모집 조건에 맞는지 확인", MASTER), ("paper", "연구 실적·연구 계획 정리", PAPER)]},
    {"key": "mobis-scholar", "name": "현대모비스 석·박사 연구장학생", "category": "산학·연구장학생", "role": "차량 통신·보안", "hire_type": "연구장학생",
     "url": "https://careers.mobis.com/", "aliases": "현대모비스", "process": "서류 → 면접",
     "todos": [("grade", "석사 1~3학기 조건이 그대로인지 확인", MASTER), ("paper", "연구 실적·연구 계획 정리", PAPER)]},
    {"key": "samsung-scholar", "name": "삼성전자 산학장학생", "category": "산학·연구장학생", "role": "차세대 통신·모뎀 SW", "hire_type": "산학장학생",
     "url": "https://www.samsungcareers.com/", "aliases": "삼성전자", "process": "대학 연계 선발 사례가 많음",
     "todos": [("etc", "우리 학교 학생이 공개 지원할 수 있는지 확인", None), ("lang", "OPIc 또는 토익스피킹 성적", SPEAKING)]},
    # ── 연구소 ──
    {"key": "etri", "name": "ETRI", "category": "연구소", "role": "6G·NTN·정보보호 (정규 연구직)", "hire_type": "석사 신입", "source": "alio",
     "url": "https://www.etri.re.kr/kor/bbs/list.etri?b_board_id=ETRI39", "process": "서류 → 전공면접 → 종합면접(인성검사 포함). 필기 없음",
     "todos": [("grade", "석사 이상 (졸업예정 포함)", MASTER),
               ("paper", "최근 5년 내 ① SCIE 1편(제1·교신저자) ② 인정 국제학술대회 1건 ③ 국제특허 등록 1건 중 하나", PAPER),
               ("paper", "내 학회가 ETRI 인정 학술대회 목록에 있는지 확인 (공고 첨부)", None), ("test", "전공면접 준비 (모집 분야와 연구 주제 맞추기)", None)]},
    {"key": "etri-postmaster", "name": "ETRI 석사후연수", "category": "연구소", "role": "연구과제 참여 (6G/NTN, 계약직)", "hire_type": "석사후연수연구원", "source": "alio",
     "url": "https://www.etri.re.kr/kor/bbs/list.etri?b_board_id=ETRI39", "process": "서류(3배수) → 전공(업적평가)면접 → 임용",
     "todos": [("grade", "석사 학위 (졸업예정 포함)", MASTER), ("paper", "주저자 실적 정리 + 모집 분야와 맞는지 확인", PAPER)]},
    {"key": "nsr", "name": "국가보안기술연구소", "category": "연구소", "role": "통신·임베디드 보안 취약점 연구", "hire_type": "석사 신입", "source": "alio",
     "url": "https://job.alio.go.kr/", "process": "서류(70점 이상, 5배수) → 전공면접(5분 발표) → 온라인 인성검사 → 종합면접 → 신원조사",
     "todos": [("grade", "석사 이상 (졸업예정 포함)", MASTER), ("etc", "대한민국 단일 국적·병역필", None),
               ("paper", "SCI(E) 제1저자·교신 실적 (우대 항목)", PAPER), ("etc", "무선통신 분야를 뽑는지 확인 (없으면 임베디드 펌웨어 분석 쪽 보강)", None),
               ("test", "전공면접 5분 발표 준비", None), ("lang", "어학 성적 (최저점 없음, 최근 2년 것만 인정)", LANG_ANY)]},
    {"key": "add", "name": "ADD", "category": "연구소", "role": "전자전·군 통신 (항재밍, 통신 SW)", "hire_type": "연구직", "source": "alio",
     "url": "https://job.alio.go.kr/", "process": "블라인드 채용 (분야별 학위 요건은 공고 확인)",
     "todos": [("lang", "공인영어 기준 점수 이상 (점수는 공고문 표에서 확인)", LANG_ANY), ("grade", "지원 분야의 학위 요건 확인", MASTER), MILITARY]},
    {"key": "kari", "name": "KARI", "category": "연구소", "role": "위성항법·통신 검증 (GNSS, KPS)", "hire_type": "연구직", "source": "alio",
     "url": "https://job.alio.go.kr/", "process": "서류(5배수) → 온라인 인성검사 → 1차 면접(발표) → 2차 면접",
     "todos": [("grade", "석사 이상 (졸업예정 포함)", MASTER),
               ("lang", "TOEIC 700 / 토익스피킹 IM2 / OPIc IM2 / New TEPS 268 / TOEFL 72 중 하나 (최근 2년, 연구직은 조건 없다는 문구도 있어 확인)",
                {"kind": "lang", "toeic": 700, "toss": "IM2", "opic": "IM2", "teps": 268, "toefl": 72}),
               ("test", "발표 면접 준비", None)]},
    {"key": "katech", "name": "한국자동차연구원", "category": "연구소", "role": "차량 보안·통신 (V2X, 사이버보안)", "hire_type": "정규직", "source": "alio",
     "url": "https://job.alio.go.kr/", "process": "공고마다 다름",
     "todos": [("grade", "석사 이상 (2026 하반기 정규직 기준)", MASTER), ("paper", "무선 보안 주저자 실적 정리", PAPER)]},
    # ── 방산 ──
    {"key": "hanwha-systems", "name": "한화시스템", "category": "방산", "role": "군·위성통신 SW (데이터링크, 통신 알고리즘)", "hire_type": "학·석사 신입",
     "url": "https://www.hanwhain.com/", "process": "서류 → 온라인 전형 → 1차 면접 → 2차 면접. 공고에 어학·학점 요건 없음",
     "todos": [MILITARY, ("document", "재밍·SDR·위성 링크 프로젝트를 지원 직무(통신/SE/SW)와 이어 정리", None)]},
    {"key": "lig", "name": "LIG D&A", "category": "방산", "role": "전자전·항재밍 SW (통신 알고리즘, 보안)", "hire_type": "학·석사 신입",
     "url": "https://lignex1.recruiter.co.kr/", "aliases": "LIG넥스원", "process": "서류 + 역량검사 → (SW 직무만 코딩테스트) → 실무진 면접 → 리더 면접",
     "todos": [("grade", "최종 학위 평점 3.0/4.5 이상", GPA(3.0)), ("lang", "공인어학성적 보유 (최저점은 공고에 없음)", LANG_ANY), MILITARY,
               ("test", "SW 직무면 코딩테스트 준비", None)]},
    {"key": "kai", "name": "KAI", "category": "방산", "role": "항공 통신 SW (항법 탑재체)", "hire_type": "신입",
     "url": "", "aliases": "한국항공우주산업", "process": "공고마다 다름", "todos": []},
    {"key": "duksan-navcours", "name": "덕산넵코어스", "category": "방산", "role": "항법 SW (GNSS·항재밍)", "hire_type": "수시",
     "url": "", "process": "서류 → 인적성검사 → 1차 면접 → 2차 면접 → 방산업체 신원조회", "todos": [("test", "인적성검사 준비", None), ("etc", "방산업체 신원조회", None)]},
    {"key": "huneed", "name": "휴니드", "category": "방산", "role": "군 통신 SW (전술통신)", "hire_type": "수시", "url": "", "aliases": "휴니드테크놀러지스", "process": "수시 채용", "todos": []},
    # ── 차량 보안 ──
    {"key": "hyundai", "name": "현대자동차", "category": "차량 보안", "role": "차량 사이버보안 (Mobility Security Engineer)", "hire_type": "신입",
     "url": "https://talent.hyundai.com/", "process": "직무·공고마다 다름 (상시·수시로 뽑음)", "todos": []},
    {"key": "mobis", "name": "현대모비스", "category": "차량 보안", "role": "차량 통신·보안 (차량 보안 평가)", "hire_type": "신입",
     "url": "https://careers.mobis.com/", "process": "직무·공고마다 다름", "todos": []},
    {"key": "autoever", "name": "현대오토에버", "category": "차량 보안", "role": "차량 보안진단 (임베디드 보안)", "hire_type": "신입 (분기별)",
     "url": "https://career.hyundai-autoever.com/", "process": "서류 → ACT(온라인) → 과제테스트(보안 직무) → 1차 면접 → 2차 면접",
     "todos": [("test", "ACT(온라인 역량검사) 준비", None), ("test", "보안 직무 과제테스트 대비 (무선·임베디드 취약점 분석 연습)", None), MILITARY]},
    {"key": "telechips", "name": "텔레칩스", "category": "차량 보안", "role": "임베디드 SW (차량 통신)", "hire_type": "수시", "url": "", "process": "수시 채용", "todos": []},
    # ── 우주·위성 ──
    {"key": "satrec", "name": "쎄트렉아이", "category": "우주·위성", "role": "지상국 SW (위성 제어)", "hire_type": "학·석사 신입",
     "url": "https://www.satreci.com/", "process": "모집 분야가 학사/석사로 나뉨 (석사 분야가 적음)",
     "todos": [("etc", "석사 모집 분야가 있는지, 학사 분야에 지원할 수 있는지 확인", None), ("etc", "방산 신원조회 결격 없음·병역필", None)]},
    {"key": "kt-sat", "name": "KT SAT", "category": "우주·위성", "role": "위성망 설계 (네트워크·정보보안)", "hire_type": "신입",
     "url": "https://www.ktsat.com/", "process": "서류 → 온라인역량검사 → 직무역량면접 → 인성면접 → 채용검진",
     "todos": [("test", "온라인 역량검사 준비", None), MILITARY, ("document", "링크버짓·NTN 지식을 위성망 설계 직무와 이어 정리", None)]},
    {"key": "ap-sat", "name": "AP위성", "category": "우주·위성", "role": "위성 단말 SW (모뎀·NTN)", "hire_type": "수시", "url": "", "process": "수시 채용", "todos": []},
    {"key": "intellian", "name": "인텔리안테크", "category": "우주·위성", "role": "위성통신 단말 SW", "hire_type": "수시", "url": "", "process": "수시 채용", "todos": []},
    # ── 통신장비·계측 ──
    {"key": "lig-accuver", "name": "LIG아큐버", "category": "통신장비 · 계측", "role": "통신 계측 SW (LTE/5G 프로토콜 분석)", "hire_type": "수시", "url": "", "process": "수시 채용",
     "todos": [("etc", "연구개발 조직이 석사 신입을 뽑는지 확인", None)]},
    {"key": "solid", "name": "쏠리드", "category": "통신장비 · 계측", "role": "통신장비 SW (5G/O-RAN)", "hire_type": "수시", "url": "", "process": "수시 채용",
     "todos": [("etc", "연구개발 조직이 석사 신입을 뽑는지 확인", None)]},
    {"key": "qualcomm", "name": "퀄컴코리아", "category": "통신장비 · 계측", "role": "모뎀 SW (Wireless Systems)", "hire_type": "수시", "url": "https://careers.qualcomm.com/", "process": "수시 채용 (영문 이력서)",
     "todos": [("document", "영문 이력서(CV)", None)]},
    {"key": "contela", "name": "콘텔라", "category": "통신장비 · 계측", "role": "기지국 SW (스몰셀)", "hire_type": "수시", "url": "", "process": "수시 채용", "todos": []},
    {"key": "am-telecom", "name": "에이엠텔레콤", "category": "통신장비 · 계측", "role": "모뎀 SW (LTE/5G)", "hire_type": "수시", "url": "", "process": "수시 채용", "todos": []},
    {"key": "ucast", "name": "유캐스트", "category": "통신장비 · 계측", "role": "기지국 SW (스몰셀)", "hire_type": "수시", "url": "", "process": "수시 채용", "todos": []},
    {"key": "anritsu", "name": "안리쓰코퍼레이션", "category": "통신장비 · 계측", "role": "프로토콜 시험 (Protocol Technology)", "hire_type": "수시", "url": "", "process": "수시 채용", "todos": []},
    {"key": "keysight", "name": "키사이트코리아", "category": "통신장비 · 계측", "role": "통신 시험 SW (5G/6G)", "hire_type": "수시", "url": "https://jobs.keysight.com/", "process": "수시 채용", "todos": [("document", "영문 이력서(CV)", None)]},
    {"key": "rohde-schwarz", "name": "로데슈바르즈코리아", "category": "통신장비 · 계측", "role": "프로토콜 검증 (무선 계측)", "hire_type": "수시", "url": "", "process": "수시 채용", "todos": [("document", "영문 이력서(CV)", None)]},
    {"key": "ericsson", "name": "에릭슨 국내 법인", "category": "통신장비 · 계측", "role": "RAN SW (5G)", "hire_type": "수시", "url": "https://jobs.ericsson.com/", "aliases": "에릭슨", "process": "수시 채용", "todos": [("document", "영문 이력서(CV)", None)]},
    {"key": "nokia", "name": "노키아코리아", "category": "통신장비 · 계측", "role": "RAN SW (Mobile Networks)", "hire_type": "수시", "url": "https://www.nokia.com/careers/", "process": "수시 채용", "todos": [("document", "영문 이력서(CV)", None)]},
    # ── 통신사 ──
    {"key": "skt", "name": "SK텔레콤", "category": "통신사", "role": "통신망 SW·보안 (네트워크 R&D)", "hire_type": "신입 (Junior Talent)", "url": "https://careers.sktelecom.com/", "process": "공고마다 다름", "todos": [("test", "필기 전형(인적성·코딩)이 있는지 공고에서 확인", None)]},
    {"key": "kt", "name": "KT", "category": "통신사", "role": "통신망 SW·보안 (네트워크 R&D)", "hire_type": "신입 공채", "url": "https://recruit.kt.com/", "process": "공고마다 다름", "todos": [("test", "필기 전형(인적성)이 있는지 공고에서 확인", None)]},
    {"key": "lgu", "name": "LG유플러스", "category": "통신사", "role": "통신망 SW·보안 (네트워크 R&D)", "hire_type": "신입", "url": "", "process": "공고마다 다름", "todos": [("test", "필기 전형(인적성)이 있는지 공고에서 확인", None)]},
]
BY_KEY = {item["key"]: item for item in CATALOG}
BASIS = "요건·전형은 2026년 공고를 정리한 자료 기준이에요. 해마다 달라지니 지원 전에 공고 원문을 확인하세요."


def todos_for(item):
    """[(분류, 글, 규칙 JSON)] — 그 곳의 요건 + 어디에나 들어가는 것."""
    rows = list(item.get("todos") or []) + COMMON
    return [(category, text, json.dumps(rule, ensure_ascii=False) if rule else "") for category, text, rule in rows]


# ── 내 정보 (Studio 에 이미 넣어 둔 것) ─────────────

def _level(text, scale):
    text = re.sub(r"\b(IM)\s+([123])\b", r"\1\2", text.upper())  # "IM 2" → "IM2"
    found = [lv for lv in scale if re.search(rf"(?<![A-Z]){lv}(?![A-Z0-9])", text)]
    return max(found, key=scale.index) if found else None


def my_spec():
    """Career·Certifications·Publications 에서 학점·학위·어학·논문을 읽음."""
    spec = {"gpa": [], "degree": None, "lang": {}, "papers": {"total": 0, "international": 0, "journal": 0, "published": 0}}
    rank = {"none": 0, "bachelor": 1, "master": 2, "phd": 3}
    best = 0
    for edu in Education.objects.all():
        level = rank.get(edu.degree, 0) or (1 if edu.status == "graduated" else 0)  # 학위를 안 고른 졸업은 학부로 봄
        if level >= best and level:
            best = level
            spec["degree"] = {"level": {1: "bachelor", 2: "master", 3: "phd"}[level], "status": edu.status, "label": f"{edu.school_name} {edu.get_degree_display() if edu.degree != 'none' else '학부'} {edu.get_status_display()}"}
        m = re.match(r"\s*(\d+(?:\.\d+)?)\s*(?:/\s*(\d+(?:\.\d+)?))?", edu.gpa or "")
        if m:
            score, scale = float(m.group(1)), float(m.group(2) or 4.5)
            if 0 < score <= scale:
                spec["gpa"].append({"score": score, "scale": scale, "level": level, "label": f"{edu.school_name} {score:g}/{scale:g}"})
    spec["gpa"].sort(key=lambda g: -g["level"])
    for cert in Certification.objects.all():
        name, text = cert.name.upper(), f"{cert.name} {cert.score}"
        number = re.search(r"(\d{2,3})\s*점?", cert.score or "")
        if re.search(r"SPEAKING|스피킹|토스(?!트)", name):
            spec["lang"]["toss"] = {"level": _level(text, TOSS), "score": int(number.group(1)) if number else None, "label": f"{cert.name} {cert.score}".strip()}
        elif "OPIC" in name or "오픽" in cert.name:
            spec["lang"]["opic"] = {"level": _level(text, OPIC), "label": f"{cert.name} {cert.score}".strip()}
        elif "TEPS" in name or "텝스" in cert.name:
            spec["lang"]["teps"] = {"score": int(number.group(1)) if number else None, "label": f"{cert.name} {cert.score}".strip()}
        elif "TOEFL" in name or "토플" in cert.name:
            spec["lang"]["toefl"] = {"score": int(number.group(1)) if number else None, "label": f"{cert.name} {cert.score}".strip()}
        elif "TOEIC" in name or "토익" in cert.name:
            spec["lang"]["toeic"] = {"score": int(number.group(1)) if number else None, "label": f"{cert.name} {cert.score}".strip()}
    for pub in Publication.objects.all():
        papers = spec["papers"]
        papers["total"] += 1
        papers["international"] += pub.publication_type == "international"
        papers["journal"] += pub.publication_kind == "journal"
        papers["published"] += pub.status in ("published", "accepted")
    return spec


def check(rule_text, spec):
    """(충족 여부, 근거 한 줄). 충족 여부가 None 이면 저절로 알 수 없어 직접 확인해야 하는 것(근거는 참고)."""
    try:
        rule = json.loads(rule_text) if rule_text else None
    except ValueError:
        rule = None
    if not rule:
        return None, ""
    kind = rule.get("kind")
    lang = spec["lang"]
    if kind == "gpa":
        if not spec["gpa"]:
            return False, "Career 의 학력에 학점을 넣으면 저절로 확인돼요"
        top = spec["gpa"][0]
        ok = top["score"] / top["scale"] >= rule["min"] / rule.get("scale", 4.5)
        return ok, f"내 학점 {top['label']}" + ("" if ok else f" — {rule['min']:g}/{rule.get('scale', 4.5):g} 에 못 미쳐요")
    if kind == "degree":
        degree = spec["degree"]
        if not degree:
            return False, "Career 의 학력을 넣으면 저절로 확인돼요"
        ok = {"bachelor": 1, "master": 2, "phd": 3}[degree["level"]] >= {"bachelor": 1, "master": 2, "phd": 3}[rule.get("min", "master")]
        return ok, degree["label"] + (" (졸업예정으로 지원)" if ok and degree["status"] != "graduated" else "")
    if kind == "lang_any":
        if lang:
            return True, "내 어학: " + ", ".join(v["label"] for v in lang.values())
        return False, "Certifications 에 어학 성적(TOEIC·OPIc·토익스피킹 등)을 넣으면 저절로 확인돼요"
    if kind == "speaking":
        have = [lang[k]["label"] for k in ("opic", "toss") if k in lang]
        return (True, "내 어학: " + ", ".join(have)) if have else (False, "Certifications 에 OPIc 나 토익스피킹 성적을 넣으면 저절로 확인돼요")
    if kind == "lang":
        passed = []
        for key, scale in (("opic", OPIC), ("toss", TOSS)):
            if key in rule and key in lang and lang[key].get("level") and scale.index(lang[key]["level"]) >= scale.index(rule[key]):
                passed.append(lang[key]["label"])
        for key in ("toeic", "teps", "toefl"):
            if key in rule and key in lang and (lang[key].get("score") or 0) >= rule[key]:
                passed.append(lang[key]["label"])
        if passed:
            return True, "내 어학: " + ", ".join(passed)
        if lang:
            return False, "내 어학(" + ", ".join(v["label"] for v in lang.values()) + ")으로는 기준에 못 미쳐요"
        return False, "Certifications 에 어학 성적을 넣으면 저절로 확인돼요"
    if kind == "paper":
        papers = spec["papers"]
        if not papers["total"]:
            return None, "Publications 에 논문을 넣으면 여기에 편수가 보여요"
        return None, f"내 논문 {papers['total']}편 (국제 {papers['international']} · 저널 {papers['journal']} · 게재·확정 {papers['published']}) — 주저자·SCIE 여부는 직접 확인"
    return None, ""
