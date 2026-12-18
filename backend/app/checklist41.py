"""변경 신고와 추가 확인 — fixed 41 items (names & order preserved) and the 25 life-change mapping.

This is a separate rule set for reports/changes/history checks. It never restricts the public program
population that the AI reads.
"""
from __future__ import annotations

import re

from .memo import CANCELLED, CORRECTED, HYPO, NEIGHBOR, PLANNED, sentences

# (no, title, guide, agency)
ITEMS: list[tuple[int, str, str, str]] = [
    (1, "후견인이 도울 수 있는 범위 확인", "후견인 선임·대리권 언급이 있으면 본인 의사와 이번 신청에 관한 권한 범위를 구분하고 센터에서 관련 증명서·결정문을 확인합니다.", "센터"),
    (2, "본인 신청과 가족 연락 방법 확인", "가족이 해외 거주 등으로 연락하기 어려우면 본인이 직접 신청하기 원하는지, 연락 가능한 사람과 기관이 요구하는 서류를 확인합니다.", "센터"),
    (3, "첫 방문 날짜 불일치 확인", "계약서·방문일지·일정표의 첫 방문일이 다르다는 기록 또는 실제 날짜 충돌이 있으면 두 날짜와 출처를 대조합니다. 날짜를 추정해 채우지 않습니다.", "센터"),
    (4, "생명유지장치 전기요금 할인", "본인이 집에서 산소발생기·인공호흡기를 사용하면 고지서 적용 내역과 장치 요건·중복 할인을 한전에 확인합니다. 병원 사용만으로 띄우지 않습니다.", "한국전력공사"),
    (5, "치매치료관리비 지원", "본인의 치매 치료·처방 기록 또는 치료비 지원 미신청 근거가 있으면 기존 지원·본인부담·처방·소득 조건을 치매안심센터에 확인합니다. 검사나 의심만으로 판단하지 않습니다.", "치매안심센터"),
    (6, "보청기 급여·교체 시기", "본인이 보청기를 사용하거나 교체를 문의하면 구입·지원 시점, 고장 여부와 다음 급여 가능 시기를 공단 또는 주민센터에 확인합니다.", "국민건강보험공단·주민센터"),
    (7, "장애인 활동지원 이용 이력 확인", "활동지원·활동보조 문의가 있으면 과거 이용 이력과 장기요양 중복 제한·예외를 주민센터에 확인합니다.", "주민센터"),
    (8, "장애인연금 부가급여 확인", "등록장애인 지원이나 연금을 문의하면 기초연금과 부가급여를 구별하고 장애 정도·소득 기준·기존 지급 내역을 확인합니다.", "주민센터"),
    (9, "장애수당 확인", "등록장애인 지원이나 수당을 문의하면 장애 등록과 해당 급여의 장애 정도·수급·차상위 조건을 주민센터에 확인합니다.", "주민센터"),
    (10, "장기요양 본인부담금 감경", "장기요양 비용 감경 문의가 있으면 급여명세서 적용 내역과 공단의 적용 여부·시점을 대조합니다.", "국민건강보험공단"),
    (11, "국민연금 유족연금 청구", "배우자와 사별했다면 고인의 국민연금 가입·납부·수급 이력과 생계유지 요건을 국민연금공단에 문의할 수 있게 합니다.", "국민연금공단"),
    (12, "기초연금 가구 유형 변경", "사별·혼인·이혼 등 가구 변화가 있으면 현재 기초연금 수급 이력과 가구 유형 반영 여부, 추가 신고 필요를 확인합니다.", "주민센터·국민연금공단"),
    (13, "안심상속 재산조회", "사별 후 본인이 상속 관련 조회를 원하면 정부24 또는 주민센터에 신청 주체와 기한을 확인합니다.", "정부24·주민센터"),
    (14, "에너지바우처 변경·재신청", "주소나 세대원이 바뀌면 기존 에너지바우처 이용 여부, 변경 반영과 재신청 필요를 확인합니다.", "주민센터"),
    (15, "전기요금 복지할인", "전입 후 이전 주소에서 적용됐던 복지할인이 새 전기요금 고지서에도 반영됐는지 대조합니다.", "한국전력공사"),
    (16, "도시가스 요금 감면", "이사 후 가스 공급 회사와 기존 감면 내역, 새 주소에서 재신청할 필요가 있는지 확인합니다.", "도시가스 공급사"),
    (17, "방문요양 기관·일정 변경", "이사·시설 입소 시 기존 방문기관이 계속 방문할 수 있는지와 변경일·서비스 공백을 확인합니다.", "센터"),
    (18, "이사한 지역의 지자체 수당", "전입지와 전출지의 지역 수당, 기존 지급 중단과 새 지역에서의 별도 신청 필요를 확인합니다.", "주민센터"),
    (19, "배우자 본인의 장기요양 인정 신청", "돌보던 배우자도 건강 악화로 도움이 필요한지 살피고 당사자가 희망하면 배우자 본인의 별도 상담으로 안내합니다.", "국민건강보험공단"),
    (20, "주야간보호·단기보호 이용", "가족이 돌보기 어려워진 시간대와 기존 일정, 단기 대체 돌봄 이용 가능 여부를 센터와 확인합니다.", "센터"),
    (21, "장기요양 등급 변경 신청", "골절·수술·퇴원 후 이전보다 일상생활에 더 많은 도움이 필요해졌는지 확인하고 등급 변경을 상담합니다. 유효기간 갱신과 구분합니다.", "국민건강보험공단"),
    (22, "복지용구 구입·대여", "이동·기립 등에서 어려워진 동작과 이미 사용하는 용구를 확인하고 필요한 품목과 급여 가능 여부를 문의합니다.", "국민건강보험공단"),
    (23, "방문간호 이용", "수술·퇴원 뒤 간호 필요 여부와 방문간호 지시서, 이용 절차를 의료진·센터에 확인합니다.", "의료기관·센터"),
    (24, "방문요양 시간·도움 내용 조정", "식사·이동·씻기 등 도움이 필요한 때와 현재 방문 시간·서비스 내용을 대조해 조정 필요를 확인합니다.", "센터"),
    (25, "혼자 지내는 어르신의 응급안전안심서비스", "혼자 지내기 시작했거나 고립 위험이 있으면 비상 연락망과 호출 장비 유무, 지역 서비스 조건을 확인합니다.", "주민센터"),
    (26, "긴급복지 생계·주거 지원", "주 소득 단절·월세 체납·생활비 위기 또는 큰 의료비 부담이 있으면 주민센터에 위기 사유와 지원 기준을 확인합니다.", "주민센터"),
    (27, "재난적의료비 지원", "진료비·수술비 부담 또는 투석 관련 비용 문제가 있으면 진료비 내역·소득·다른 지원금 내역을 공단에 확인합니다.", "국민건강보험공단"),
    (28, "맞춤형 급여 안내 신청", "가구·소득·재산·거주지 변화나 지원 문의가 있으면 복지멤버십 가입 여부와 안내 신청 의사를 확인합니다.", "주민센터"),
    (29, "기초연금 소득·재산 변동 신고", "주택 매각·임대차·재산 변동이 있으면 주민센터에 신고 대상 범위와 기존 반영 여부를 확인합니다.", "주민센터"),
    (30, "응급호출기 이전·재설치", "이사 전 호출 장비가 있었는지 확인하고 새집 설치·작동 상태와 담당 기관의 이전 절차를 확인합니다.", "주민센터"),
    (31, "입원 중 방문요양 일정 확인", "본인이 입원 중이면 입원일과 중단할 방문 일정을 대조합니다. 퇴원일 미정이면 재개일을 만들어 넣지 않습니다.", "센터"),
    (32, "퇴원 후 방문요양 재개", "입원 중에는 재개 계획을 확인하고 실제 퇴원 후에는 퇴원일과 첫 재방문일, 현재 돌봄 시간의 적정성을 확인합니다.", "센터"),
    (33, "시설급여 전환과 입소 일정", "시설 입소 결정·예정·실제 입소를 구별하고 급여 종류, 재가서비스 종료일과 주소 변경 필요를 센터에 확인합니다.", "센터·국민건강보험공단"),
    (34, "대여 중인 복지용구 반납", "시설 입소 시 대여 중인 품목이 있는지 먼저 확인하고 반납·정산 일정을 확인합니다.", "복지용구 사업소"),
    (35, "신장장애 등록 상담", "본인의 정기 투석 기록이 있으면 시작일·지속 여부와 필요한 진단 서류를 의료기관과 주민센터에 확인합니다. 등록을 단정하지 않습니다.", "의료기관·주민센터"),
    (36, "서울 복지콜·이동 지원", "서울 거주자의 정기 투석 등 이동 필요가 있으면 장애 등록, 보행 상태·휠체어 사용, 이용 가능한 이동수단을 구분해 확인합니다.", "서울시"),
    (37, "노인맞춤돌봄 중복 여부", "고립·연락 두절 상황에서 장기요양 등급과 실이용 상태, 유사 돌봄 중복 제한 및 예외를 주민센터에 확인합니다.", "주민센터"),
    (38, "첫 방문요양 계약 확인", "장기요양 첫 판정 시 계약 여부와 실제 첫 방문일을 대조합니다. 개별 복지 신청 의사를 따로 확인합니다.", "센터"),
    (39, "이동통신 요금 감면", "휴대전화 요금 부담·감면 문의가 있으면 본인 회선인지, 적용 중인 할인과 중복 제한이 있는지 통신사에 확인합니다.", "통신사"),
    (40, "서울 중구 어르신 영양더하기", "서울 중구 전입 등 관련 변화가 있으면 현재 거주지·연령·기초연금·기존 바우처 내역과 사업 운영 여부를 동주민센터에 확인합니다.", "동주민센터"),
    (41, "서울 중구 어르신 교통비", "서울 중구 전입 등 관련 변화가 있으면 주민등록지·연령·교통카드 이용과 다른 교통비 지원 중복 여부를 확인합니다.", "동주민센터"),
]
ITEM_BY_NO = {n: (t, g, a) for n, t, g, a in ITEMS}

# 25 life changes → item order (first two = 먼저 확인할 항목)
CHANGES: list[tuple[str, str, list[int]]] = [
    ("bereavement", "배우자와 사별", [11, 12, 13, 14]),
    ("moved", "이사·전입", [14, 15, 17, 18, 16, 30, 40, 41, 28]),
    ("spouse_care_difficulty", "배우자의 돌봄 어려움", [19, 20, 24]),
    ("fracture_surgery", "골절·수술 후 생활 변화", [21, 22, 23, 24]),
    ("discharged", "퇴원 후 생활", [32, 23, 24, 22, 21]),
    ("hospitalized", "입원 중 돌봄 일정", [31, 32]),
    ("property_change", "주택 매각·재산 변동", [29, 28]),
    ("facility_admission", "시설 입소 준비", [33, 34, 17]),
    ("dialysis", "투석과 정기 이동", [35, 36, 27]),
    ("isolation", "연락 두절·고립 위험", [25, 37, 24]),
    ("first_ltc", "장기요양 첫 판정", [38, 24]),
    ("telecom_cost", "통신비 부담", [39, 28]),
    ("marriage_divorce", "혼인·이혼", [12, 14, 28]),
    ("living_alone", "혼자 지내기 시작함", [25, 24, 14, 28]),
    ("income_crisis", "소득 감소·생활비 위기", [26, 28]),
    ("medical_cost", "의료비 부담", [27, 26]),
    ("home_ventilator", "집에서 산소발생기·인공호흡기 사용", [4]),
    ("dementia_cost", "치매 치료비 확인", [5]),
    ("guardian", "후견인 관련 기록", [1]),
    ("family_abroad", "가족이 해외에 거주", [2]),
    ("first_visit_mismatch", "첫 방문일 대조", [3]),
    ("hearing_aid", "보청기 사용·교체", [6]),
    ("activity_support", "활동지원 문의", [7]),
    ("disability_support", "등록장애인 지원 문의", [8, 9]),
    ("ltc_cost", "장기요양 비용 확인", [10]),
]
CHANGE_BY_KEY = {k: (label, items) for k, label, items in CHANGES}

QUESTIONS = {
    1: "후견인이 정해져 있나요? 이번 일에 대해 후견인이 도울 수 있는 범위를 아시나요?",
    2: "가족과 연락이 어려우면 본인이 직접 신청하길 원하시나요? 연락 가능한 분이 계신가요?",
    3: "계약서와 방문일지의 첫 방문일이 서로 다릅니다. 센터에서 대조해도 될까요?",
    4: "집에서 산소발생기나 인공호흡기를 쓰시나요? 전기요금 고지서에 할인이 적용돼 있나요?",
    5: "치매 치료비 지원을 받고 계신가요, 아직 신청 전인가요?",
    6: "보청기를 언제 받으셨고, 지금 고장이 났나요?",
    7: "예전에 장애인 활동지원을 이용하신 적이 있나요?",
    8: "장애인 등록이 되어 있나요? 기초연금 외에 장애인연금을 받으시나요?",
    9: "장애인 등록이 되어 있나요? 장애수당을 받고 계신가요?",
    10: "장기요양 본인부담금 감경이 명세서에 적용돼 있나요?",
    11: "돌아가신 배우자분이 국민연금에 가입하셨었나요?",
    12: "기초연금 가구 유형 변경을 신고하셨나요?",
    13: "상속 관련 재산 조회를 원하시나요?",
    14: "에너지바우처를 쓰고 계셨나요? 주소·세대원 변경을 반영하셨나요?",
    15: "새 주소의 전기요금 고지서에도 복지할인이 적용됐나요?",
    16: "새 주소의 도시가스 요금 감면을 다시 신청하셨나요?",
    17: "지금 방문기관이 새 주소에서도 계속 방문할 수 있나요?",
    18: "새로 이사한 지역의 지자체 수당을 신청하셨나요?",
    19: "배우자분도 도움이 필요해 보이나요? 따로 상담을 원하시나요?",
    20: "가족이 돌보기 어려운 시간대가 있나요?",
    21: "다친 뒤로 예전보다 도움이 더 필요해지셨나요?",
    22: "일어서거나 이동할 때 어려운 동작이 있나요? 이미 쓰는 용구가 있나요?",
    23: "수술·퇴원 뒤 간호가 필요하다고 들으셨나요?",
    24: "도움이 필요한 시간과 지금 방문 시간이 맞나요?",
    25: "급할 때 연락할 분이나 호출 장비가 있나요?",
    26: "생활비나 월세가 갑자기 어려워지셨나요?",
    27: "진료비·수술비 부담이 크신가요?",
    28: "복지멤버십(맞춤형 급여 안내)을 신청하셨나요?",
    29: "집을 팔거나 재산이 바뀐 것을 신고하셨나요?",
    30: "예전 집에 응급호출기가 있었나요? 새집에 설치됐나요?",
    31: "언제 입원하셨나요? 중단할 방문 일정을 센터에 알렸나요?",
    32: "퇴원 날짜와 다음 방문 날짜가 정해졌나요?",
    33: "시설 입소가 결정됐나요, 예정인가요, 이미 들어가셨나요?",
    34: "대여 중인 복지용구가 있나요?",
    35: "정기적으로 투석을 받으시나요? 언제부터인가요?",
    36: "병원에 다닐 때 어떤 교통수단을 쓰시나요? 휠체어를 쓰시나요?",
    37: "노인맞춤돌봄 서비스를 받고 계신가요?",
    38: "첫 판정 뒤 방문요양 계약을 하셨나요? 실제 첫 방문일은 언제였나요?",
    39: "휴대전화가 본인 명의인가요? 요금 할인이 적용돼 있나요?",
    40: "중구에 전입하셨나요? 영양 관련 바우처를 받고 계신가요?",
    41: "중구에 주민등록이 되어 있나요? 교통비 지원을 받고 계신가요?",
}

SPOUSE = r"(남편|아내|배우자|할아버지|할머니|영감|부인)"
PATTERNS: dict[str, list[str]] = {
    "bereavement": [SPOUSE + r"[^.]{0,10}(돌아가|사망|별세|여의|떠나보내)", r"(사별|상을 당)"],
    "moved": [r"(이사|전입|이사를 오|새집|새 집|이사 오)"],
    "spouse_care_difficulty": [SPOUSE + r"[^.]{0,15}(돌보기 힘|돌보기 어렵|돌봄이 힘|건강이 나빠|입원|쓰러)"],
    "fracture_surgery": [r"(골절|뼈가 부러|수술을? 받|수술하)"],
    "discharged": [r"(퇴원)"],
    "hospitalized": [r"(입원 중|입원하셔|입원해 계|입원하심|입원했)"],
    "property_change": [r"(집을 팔|주택을? 매각|매도|전세 계약|월세 계약|재산이 바뀌|상속받)"],
    "facility_admission": [r"(요양원|시설)[^.]{0,8}(입소|들어가)"],
    "dialysis": [r"투석"],
    "isolation": [r"(연락이 두절|연락이 안 닿|연락이 끊|고립|아무도 찾아오지|외부 출입을 안)"],
    "first_ltc": [r"(첫 판정|처음 등급|등급을 처음|신규 판정)"],
    "telecom_cost": [r"(휴대폰|휴대전화|핸드폰|통신)[^.]{0,8}(요금|비용|부담)"],
    "marriage_divorce": [r"(재혼|혼인|이혼)"],
    "living_alone": [r"(혼자 지내기 시작|혼자 사시게|혼자 살게|독거가 되)"],
    "income_crisis": [r"(생활비|월세)[^.]{0,8}(밀리|체납|부족|어렵|못 내)", r"(소득이 끊|일자리를 잃|수입이 없)"],
    "medical_cost": [r"(병원비|진료비|수술비|의료비|약값)[^.]{0,8}(부담|많이|비싸|못 내|걱정)"],
    "home_ventilator": [r"(산소발생기|인공호흡기|산소 ?치료기)"],
    "dementia_cost": [r"치매[^.]{0,10}(치료|약|처방)[^.]{0,10}(비용|지원|신청)", r"치매[^.]{0,6}(약을? 드|처방)"],
    "guardian": [r"(후견인|후견 ?개시|대리권)"],
    "family_abroad": [r"(해외|외국)[^.]{0,10}(거주|살|출장|나가)"],
    "hearing_aid": [r"보청기"],
    "activity_support": [r"(활동지원|활동보조)"],
    "disability_support": [r"(장애인 ?등록|장애인연금|장애수당|등록장애)"],
    "ltc_cost": [r"(본인부담금|본인 부담금|장기요양 비용|감경)"],
}
CHILD_SUBJ = re.compile(r"^\s*(아들|아드님|딸|따님|며느리|사위|손주|손자|손녀)(?:이|가|께서|은|는)")


def _fact_ok(s: str, key: str) -> bool:
    if NEIGHBOR.search(s):
        return False
    if CANCELLED.search(s) or CORRECTED.search(s) or HYPO.search(s):
        return False
    if key in ("moved", "facility_admission") and PLANNED.search(s):
        return False  # plan-only moves/admissions are not occurrences
    if CHILD_SUBJ.match(s) and key not in ("family_abroad",):
        return False  # child's event is not the elder's change
    if key == "home_ventilator" and re.search(r"병원에서", s):
        return False
    return True


def detect_changes(records: list[dict]) -> dict[str, list[dict]]:
    """records: [{record, date, text}] → {change_key: [{visit_date, quote, record}]}"""
    out: dict[str, list[dict]] = {}
    for rec in records:
        for s in sentences(rec["text"]):
            for key, pats in PATTERNS.items():
                if any(re.search(p, s) for p in pats) and _fact_ok(s, key):
                    out.setdefault(key, []).append({"visit_date": rec.get("date"), "quote": s[:70], "record": rec["record"]})
    return out


def region_allows(no: int, profile: dict) -> bool:
    sido, sgg, age = profile.get("sido") or "", profile.get("sigungu") or "", profile.get("age") or 0
    if no == 36:
        return sido.startswith("서울")
    if no in (40, 41):
        return sido.startswith("서울") and sgg == "중구" and age >= 65
    return True


def build(records: list[dict], profile: dict, ledger: list[dict], first_visit_logged: str | None,
          states: dict[tuple[int, str], str]) -> dict:
    """Return {first, also, done} lists. states: {(item_no, evidence_key): state}."""
    changes = detect_changes(records)
    # ledger-based evidence
    for lg in ledger:
        if lg.get("category") == "dementia_treatment" and lg.get("status") == "not_applied":
            others = [x for x in ledger if x.get("category") == "dementia_treatment" and x is not lg and
                      x.get("status") in ("applying", "approved", "providing", "rejected", "receipt_check", "visit_answered", "staff_confirmed")]
            if not others:
                changes.setdefault("dementia_cost", []).append({"ledger": f"원장: {lg['program_name']} — 미신청 기록", "record": None})
    cfv = profile.get("contract_first_visit")
    if cfv and first_visit_logged and cfv != first_visit_logged:
        changes.setdefault("first_visit_mismatch", []).append(
            {"ledger": f"계약서 첫 방문일 {cfv} ↔ 방문일지 첫 기록 {first_visit_logged}", "record": None})
    merged: dict[int, dict] = {}
    for key, evs in changes.items():
        label, items = CHANGE_BY_KEY[key]
        for pos, no in enumerate(items):
            if not region_allows(no, profile):
                continue
            m = merged.setdefault(no, {"no": no, "changes": [], "evidence": [], "priority": False})
            if label not in m["changes"]:
                m["changes"].append(label)
            for e in evs:
                if e not in m["evidence"]:
                    m["evidence"].append(e)
            if pos < 2:
                m["priority"] = True
    first, also, done = [], [], []
    for no in sorted(merged):
        m = merged[no]
        title, guide, agency = ITEM_BY_NO[no]
        ek = evidence_key(m["evidence"])
        st = states.get((no, ek))
        item = {"no": no, "title": title, "change": ", ".join(m["changes"]), "evidence": m["evidence"], "evidence_key": ek,
                "reason": guide, "question": QUESTIONS[no], "method": guide, "agency": agency,
                "official_source": None, "official_source_note": "확인 필요", "state": st or "open"}
        if st in ("done", "not_applicable"):
            done.append(item)
        elif m["priority"]:
            first.append(item)
        else:
            also.append(item)
    return {"first": first, "also": also, "done": done}


def evidence_key(evs: list[dict]) -> str:
    import hashlib
    raw = "|".join(sorted((e.get("quote") or e.get("ledger") or "") for e in evs))
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def search(q: str, profile: dict) -> list[dict]:
    q = (q or "").strip()
    out = []
    for no, title, guide, agency in ITEMS:
        if not region_allows(no, profile):
            continue
        if not q or q in title or q in guide:
            out.append({"no": no, "title": title, "reason": guide, "question": QUESTIONS[no], "agency": agency,
                        "official_source": None, "official_source_note": "확인 필요", "evidence": [], "state": "open"})
    return out
