"""'준비할 서류 및 지참 사항' + '보호자에게 안내하기'.

Principles
- Documents come only from (a) a curated guide with a named official source (장기요양 인정 갱신) or
  (b) verbatim sentences/forms of the official public-data detail of THAT program. Nothing is invented;
  the AI is never asked to produce documents. Anything without an official basis is "담당 기관 확인 필요".
- The app never collects ID photos, resident registration numbers or the documents themselves — only a status per item.
- Guardian texts are deterministic templates filled with confirmed facts (no external AI call). Nothing is sent
  automatically; the caregiver reviews, edits and chooses to share. Health details are excluded unless the elder
  allowed the 'health' scope.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

DOC_STATES = ("need", "ready", "na", "check")
DOC_STATE_LABEL = {"need": "준비 필요", "ready": "준비 완료", "na": "해당 없음", "check": "기관 확인 필요"}
REQ_LABEL = {"required": "필수(공식 안내)", "conditional": "상황에 따라", "official_text": "공식 안내 원문에 있음", "check": "기관 확인 필요"}
WHO_LABEL = {"self": "본인", "guardian": "보호자", "proxy": "대리 신청 시", "situational": "상황별 추가"}
SCOPES = ("basic", "docs", "health")
RELATIONS = ("자녀", "배우자", "형제·자매", "손자녀", "친척", "기타")

HOW_TO_CHECK = [
    "담당 기관(읍·면·동 주민센터 또는 사업 담당 부서)에 전화해 사업명과 함께 '필요 서류'를 물어보세요.",
    "보건복지상담센터 ☎129 (평일 09~18시)에서 복지 서비스 신청 방법을 안내받을 수 있어요.",
    "복지로(www.bokjiro.go.kr)에서 사업명을 검색해 '신청 방법'과 '구비 서류'를 확인하세요.",
]

# Curated from the NHIS 노인장기요양보험 안내 (longtermcare.or.kr) and the 노인장기요양보험법 시행령 §8 (갱신 신청 기간).
# Items the guide does not settle are marked "check" (기관 확인 필요), never "required".
RENEW_GUIDE = {
    "title": "장기요양 인정 갱신",
    "eligibility": "장기요양 인정 유효기간이 끝나기 전에 계속 급여를 받으려는 수급자 본인(대리 신청 가능).",
    "period_rule": "유효기간 만료 90일 전부터 30일 전까지 갱신 신청",
    "agency": "국민건강보험공단 관할 지사(노인장기요양보험 운영센터)",
    "method": "공단 지사 방문, 우편·팩스, 또는 노인장기요양보험 누리집(인터넷) 신청. 신청 후 공단 직원의 방문 조사가 있어요.",
    "contact": "국민건강보험공단 고객센터 ☎1577-1000",
    "sources": [{"name": "국민건강보험공단 노인장기요양보험", "url": "https://www.longtermcare.or.kr"},
                {"name": "노인장기요양보험법 시행령 제8조(장기요양인정의 갱신)", "url": "https://www.law.go.kr"}],
    "info_date": "2026-12-19",
    "info_note": "앱에 내장된 안내 기준일입니다. 서식·제출 서류는 바뀔 수 있으니 신청 전에 공단에 한 번 확인하세요.",
    "documents": [
        {"id": "renew_form", "name": "장기요양인정 갱신 신청서", "who": "self", "requirement": "required", "original": "원본(공단 서식)",
         "issuer": "국민건강보험공단 지사·누리집 서식", "basis": "공단 갱신 신청 안내"},
        {"id": "id_card", "name": "신청인 신분증", "who": "self", "requirement": "required", "original": "원본 지참(본인 확인용 · 앱에서 촬영·수집하지 않음)",
         "issuer": "본인 소지", "basis": "공단 방문 신청 시 본인 확인"},
        {"id": "doctor_opinion", "name": "의사소견서", "who": "self", "requirement": "check", "original": "원본",
         "issuer": "의료기관(공단이 발급 의뢰서를 보내는 경우가 있음)", "basis": "제출 대상·시기가 개인별로 달라 공단 안내를 따라야 함"},
        {"id": "proxy_id", "name": "대리인 신분증", "who": "proxy", "requirement": "conditional", "original": "원본 지참",
         "issuer": "대리인 소지", "basis": "가족 등 대리인이 신청하는 경우"},
        {"id": "proxy_relation", "name": "대리인 관계 확인 서류(가족관계증명서 등) 또는 위임장", "who": "proxy", "requirement": "check",
         "original": "확인 필요", "issuer": "주민센터·정부24(가족관계증명서)", "basis": "대리인 유형에 따라 필요한 서류가 달라 공단 확인 필요"},
    ],
    "before_visit": ["현재 인정 유효기간 만료일을 장기요양인정서로 확인", "방문 조사 때 함께 있을 보호자 일정 확인",
                     "최근 병원 진료·복용 약 목록을 미리 정리(조사 때 질문받을 수 있음)"],
}

DOC_HINT = re.compile(r"(서류|제출|지참|증명서|확인서|신청서|사본|원본|등본|신분증|통장|소견서|진단서)")
SENT_SPLIT = re.compile(r"(?<=[.。!?])\s+|\n+|(?:^|\s)[○●◦▶▷■□◆◇※•·\-–]\s+")


def renew_period(expiry: str | None, today: date) -> dict:
    if not expiry:
        return {"known": False, "text": "등록된 인정 만료일이 없어요. 센터에 만료일 확인을 요청하세요.", "d_day": None}
    exp = date.fromisoformat(expiry)
    start, end = exp - timedelta(days=90), exp - timedelta(days=30)
    d = (exp - today).days
    if today < start:
        state = f"아직 신청 기간 전이에요. {start.isoformat()}부터 신청할 수 있어요."
    elif today <= end:
        state = f"지금 신청할 수 있어요. 신청 마감 권장일은 {end.isoformat()}예요(만료 30일 전)."
    elif today <= exp:
        state = "권장 신청 기간(만료 30일 전)이 지났어요. 서둘러 공단에 문의하세요."
    else:
        state = "인정 유효기간이 지났어요. 공단에 바로 문의하세요."
    return {"known": True, "expiry": expiry, "apply_from": start.isoformat(), "apply_until": end.isoformat(), "d_day": d,
            "text": f"{RENEW_GUIDE['period_rule']} — 만료일 {expiry}(D-{d})" if d >= 0 else f"만료일 {expiry}이 지났어요", "state": state}


def _doc_sentences(*texts: str) -> list[str]:
    out = []
    for t in texts:
        for s in SENT_SPLIT.split(t or ""):
            s = s.strip(" ,;")
            if 4 <= len(s) <= 160 and DOC_HINT.search(s) and s not in out:
                out.append(s)
    return out[:8]


def _doc_id(prefix: str, text: str) -> str:
    import hashlib
    return prefix + "_" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:10]


def program_guide(item: dict, det: dict) -> dict:
    """item: {source, code, name}; det: PublicData.get_detail(...) result. Only official text is used."""
    ok = det.get("status") == "ok"
    d = det.get("detail") or {}
    if ok and d.get("code") and d.get("code") != item.get("code"):
        ok = False  # detail points elsewhere → do not use it
    docs, unknowns = [], []
    if ok:
        for f in d.get("forms") or []:
            docs.append({"id": _doc_id("form", f), "name": f, "who": "self", "requirement": "official_text", "original": "확인 필요",
                         "issuer": d.get("org") or d.get("dept") or "담당 기관", "basis": "공공데이터 상세 '서식·자료' 목록"})
        for s in _doc_sentences(d.get("apply_method") or "", d.get("criteria") or "", d.get("target") or "", d.get("benefit") or ""):
            docs.append({"id": _doc_id("txt", s), "name": s, "who": "situational" if re.search(r"(경우|해당|대상자만|따라)", s) else "self",
                         "requirement": "official_text", "original": "원본" if "원본" in s else ("사본" if "사본" in s else "확인 필요"),
                         "issuer": d.get("org") or d.get("dept") or "담당 기관", "basis": "공공데이터 상세 원문 인용"})
    if not docs:
        unknowns.append("공식 자료에 필요 서류가 나와 있지 않아요. 담당 기관 확인이 필요해요.")
        docs.append({"id": "agency_check", "name": "필요 서류 목록(담당 기관 확인 필요)", "who": "self", "requirement": "check",
                     "original": "확인 필요", "issuer": (d.get("org") or d.get("dept") or "담당 기관") if ok else "담당 기관",
                     "basis": "공식 근거 없음 — 임의로 만들지 않음"})
    period = "확인 필요"
    if ok and (d.get("start") or d.get("end")):
        period = f"{d.get('start') or '?'} ~ {d.get('end') or '?'}"
    if ok and not d.get("end"):
        unknowns.append("신청 마감일이 공식 자료에 없어요.")
    if not ok:
        unknowns.append({"no_key": "공공데이터 연결이 설정되지 않아 상세 안내를 불러오지 못했어요.",
                         "missing": "공공데이터에 이 사업의 상세 자료가 없어요."}.get(det.get("status"), "상세 자료를 지금 불러오지 못했어요."))
    return {
        "kind": "program", "title": item.get("name") or "복지 사업", "code": item.get("code"), "source": item.get("source"),
        "eligibility": (d.get("target") or "확인 필요")[:400] if ok else "확인 필요",
        "period": period, "deadline": d.get("end") or None if ok else None,
        "agency": (d.get("org") or d.get("dept") or "담당 기관 확인 필요") if ok else "담당 기관 확인 필요",
        "method": (d.get("apply_method") or "확인 필요")[:400] if ok else "확인 필요",
        "contact": (d.get("contact") or "확인 필요")[:200] if ok else "확인 필요",
        "sources": ([{"name": "공공데이터포털 복지서비스 정보(한국사회보장정보원)", "url": d.get("link") or "https://www.bokjiro.go.kr"}] if ok else
                    [{"name": "복지로", "url": "https://www.bokjiro.go.kr"}]),
        "info_date": (det.get("fetched_at") or "")[:10] or None, "verified": ok,
        "info_note": "공공데이터 상세 원문에서 그대로 가져온 내용입니다." if ok else "공식 상세 자료를 확인하지 못했습니다.",
        "documents": docs, "before_visit": ["신청 장소의 운영 시간과 방문 예약 필요 여부 확인", "본인 신분증 원본 지참 여부 확인"],
        "unknowns": unknowns, "how_to_check": HOW_TO_CHECK,
    }


def help_guide(help_item: str) -> dict:
    return {"kind": "help", "title": help_item, "code": None, "source": None, "eligibility": "연결된 공공 사업이 아직 정해지지 않았어요.",
            "period": "확인 필요", "deadline": None, "agency": "담당 기관 확인 필요", "method": "센터가 맞는 사업을 찾은 뒤 안내해요.",
            "contact": "보건복지상담센터 ☎129", "sources": [{"name": "복지로", "url": "https://www.bokjiro.go.kr"}], "info_date": None,
            "verified": False, "info_note": "사업이 정해지지 않아 서류를 정할 수 없어요.",
            "documents": [{"id": "agency_check", "name": "필요 서류 목록(담당 기관 확인 필요)", "who": "self", "requirement": "check",
                           "original": "확인 필요", "issuer": "담당 기관", "basis": "공식 근거 없음 — 임의로 만들지 않음"}],
            "before_visit": ["센터에 어떤 사업으로 신청할지 먼저 확인"], "unknowns": ["어떤 사업으로 신청할지 정해지지 않았어요."],
            "how_to_check": HOW_TO_CHECK}


def renew_guide(expiry: str | None, today: date) -> dict:
    g = RENEW_GUIDE
    per = renew_period(expiry, today)
    return {"kind": "renew", "title": g["title"], "code": None, "source": "nhis", "eligibility": g["eligibility"],
            "period": per["text"], "period_state": per.get("state"), "deadline": per.get("apply_until"), "d_day": per.get("d_day"),
            "agency": g["agency"], "method": g["method"], "contact": g["contact"], "sources": g["sources"],
            "info_date": g["info_date"], "verified": True, "info_note": g["info_note"],
            "documents": [dict(x) for x in g["documents"]], "before_visit": g["before_visit"],
            "unknowns": [] if per["known"] else [per["text"]], "how_to_check": HOW_TO_CHECK}


def decorate(guide: dict, states: dict[str, dict]) -> dict:
    """Attach saved states. Default state: 'check' for items without an official requirement, else 'need'."""
    counts = {k: 0 for k in DOC_STATES}
    for doc in guide["documents"]:
        st = states.get(doc["id"])
        doc["state"] = st["state"] if st else ("check" if doc["requirement"] == "check" else "need")
        doc["state_label"] = DOC_STATE_LABEL[doc["state"]]
        doc["requirement_label"] = REQ_LABEL[doc["requirement"]]
        doc["who_label"] = WHO_LABEL.get(doc["who"], doc["who"])
        doc["updated_at"] = st["updated_at"] if st else None
        counts[doc["state"]] += 1
    guide["progress"] = {**counts, "total": len(guide["documents"]),
                         "pending": counts["need"] + counts["check"],
                         "label": f"준비 완료 {counts['ready']}/{len(guide['documents']) - counts['na']}"}
    return guide


# ---------------------------------------------------------------- guardian notice
def guardian_texts(guide: dict, client: dict, consent: dict, reason: str | None) -> dict:
    """Four deterministic variants. Only confirmed facts; unknowns are said to be unknown."""
    title = guide["title"]
    scope = consent.get("scope") or "basic"
    elder = "어르신"
    docs = [d for d in guide["documents"] if d["state"] != "na"]
    ready = [d for d in docs if d["state"] == "ready"]
    todo = [d for d in docs if d["state"] in ("need",)]
    check = [d for d in docs if d["state"] == "check"]
    short_name = lambda d: d["name"] if len(d["name"]) <= 40 else d["name"][:38] + "…"  # noqa: E731
    why = ""
    if guide["kind"] == "renew":
        dd = guide.get("d_day")
        why = (f"{elder}의 장기요양 인정 유효기간이 {dd}일 남아 갱신 준비가 필요합니다." if isinstance(dd, int) and dd >= 0
               else f"{elder}의 장기요양 인정 유효기간 확인이 필요합니다.")
    else:
        why = f"{elder}께 도움이 될 수 있는 '{title}' 신청을 확인하고 있습니다."
        if scope == "health" and reason:
            why += f" (확인된 사유: {reason[:60]})"
    deadline = guide.get("deadline")
    deadline_txt = f"신청 권장 마감일은 {deadline}입니다." if deadline else "신청 마감일은 아직 확인되지 않았습니다."
    who_help = "서류 준비와 신청 기관 방문(또는 전화 문의)을 도와주시면 좋겠습니다."
    if guide["kind"] == "renew":
        who_help = "갱신 신청서 제출과 공단 직원의 방문 조사 때 함께 계셔 주시면 큰 도움이 됩니다."
    lines_docs = [f"- {short_name(d)} ({d['state_label']})" for d in docs] if scope in ("docs", "health") else \
                 [f"- 준비할 서류 {len(docs)}가지 중 {len(ready)}가지 준비 완료"]
    unknown_txt = [f"- {u}" for u in guide.get("unknowns") or [] if isinstance(u, str)] + [f"- {short_name(d)}: 기관 확인 필요" for d in check]
    next_step = ("다음 방문 때 준비 상황을 다시 확인하겠습니다." if todo or check else "준비가 끝났습니다. 신청 일정을 함께 정해 주세요.")
    read_aloud = " ".join(x for x in [
        "안녕하세요. 방문요양 담당 요양보호사입니다.", why, deadline_txt,
        f"준비할 서류는 {len(docs)}가지이고 지금 {len(ready)}가지가 준비됐습니다." if docs else "",
        who_help, f"문의는 {guide['agency']}({guide['contact']})로 하시면 됩니다.", next_step] if x)
    message = "\n".join(x for x in [
        f"[{title} 안내]", why, deadline_txt,
        f"준비 현황: {len(ready)}/{len(docs)} 완료" + (f", 확인 필요 {len(check)}건" if check else ""),
        f"문의: {guide['agency']} {guide['contact']}", next_step] if x)
    detailed = "\n".join(x for x in [
        f"■ {title}", why, "",
        "■ 신청 기한", guide.get("period") or "확인 필요", deadline_txt, "",
        "■ 신청 장소·방법", f"{guide['agency']}", guide.get("method") or "확인 필요", "",
        "■ 준비 서류", *lines_docs, "",
        "■ 보호자께 부탁드릴 일", who_help, "",
        *(["■ 아직 확인되지 않은 사항", *unknown_txt, ""] if unknown_txt else []),
        "■ 문의처", guide["contact"],
        f"■ 정보 출처: {', '.join(s['name'] for s in guide['sources'])}" + (f" (확인일 {guide['info_date']})" if guide.get("info_date") else ""),
        "", "■ 다음에 할 일", next_step] if x is not None)
    internal = "\n".join([
        f"[내부 확인] {client.get('name', '')}({client.get('client_no', '')}) · {title}",
        f"보호자 공유 허락: {'예' if consent.get('share_allowed') else '아니오'} · 관계: {consent.get('relation') or '-'} · 범위: {scope}",
        f"서류: 준비 완료 {len(ready)} / 준비 필요 {len(todo)} / 기관 확인 필요 {len(check)}",
        *(f"- 확인 필요: {short_name(d)} — {d['basis']}" for d in check),
        f"기한: {guide.get('period') or '확인 필요'}",
        "외부 발송은 요양보호사가 직접 공유를 선택한 경우에만 됩니다. 자동 발송 없음.",
    ])
    return {"read_aloud": read_aloud[:700], "message": message[:500], "detailed": detailed[:2500], "internal": internal[:1500]}
