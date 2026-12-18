"""Memo analysis: local rules (always available) + OpenRouter memo model (KKUDEOK_AI_MODEL).

The AI result is re-validated: allowed values, record index, verbatim contiguous evidence, subject and factuality.
"""
from __future__ import annotations

import re

from .openrouter import MEMO_SCHEMA, TOPIC_STATUS, TOPICS, AIError

TOPIC_LABEL = {
    "fall": "낙상 위험", "walk": "이동·보행", "meal": "식사", "home": "주거 환경(난방·설비)",
    "cost": "비용 부담", "care": "돌봄 공백", "mood": "정서", "medical": "건강·의료", "renew": "장기요양 인정 갱신",
}
STATUS_LABEL = {"new": "새로 확인", "ongoing": "지속", "worse": "악화", "better": "호전", "resolved": "해결", "unknown": "미확인"}

KEYWORDS = {
    "fall": ["넘어", "낙상", "미끄러", "손잡이", "주저앉"],
    "walk": ["보행", "지팡이", "보행기", "휠체어", "거동", "걷기", "걸으", "걷는", "다리에 힘"],
    "meal": ["식사", "끼니", "도시락", "점심", "저녁을", "아침을", "반찬", "거르", "밥을", "드심", "드셨"],
    "home": ["보일러", "난방", "추웠", "추워", "추움", "곰팡이", "수도", "고장", "단열"],
    "cost": ["비용", "생활비", "요금", "부담", "월세", "돈이", "병원비", "약값", "체납"],
    "care": ["방문이 어렵", "돌봐", "돌볼", "돌봄", "혼자 계", "혼자 지내", "보호자", "연락이 안", "해외", "출장"],
    "mood": ["불안", "우울", "외로", "적적", "기분이", "말벗", "눈물", "무섭"],
    "medical": ["병원", "통증", "아프", "아파", "진료", "투석", "수술", "치매", "복용", "약을", "혈압", "당뇨", "시리"],
}
NEG_AFTER = re.compile(r"^(?:[가-힣]{0,3})(?:지\s?않|진\s?않|지\s?는\s?않|지\s?도\s?않)")
HYPO = re.compile(r"(만약|혹시|라면|다면|ㄹ까 봐|할까 봐|경우에는|예를 들어|예시)")
PLANNED = re.compile(r"(예정|계획|하려고|할 생각|할지도)")
CANCELLED = re.compile(r"(취소|안 하기로|않기로|그만두|철회)")
CORRECTED = re.compile(r"(정정|잘못 적|아니었|사실은)")
# "no problem" statements: the topic is mentioned but there is no need (식사를 잘 하세요 / 넘어진 적이 없어요)
NEG_EXPERIENCE = re.compile(r"^[가-힣\s]{0,6}?(?:[적일]이?\s?없|[적일]은\s?없|[적일]도\s?없|지\s?않|진\s?않|지는\s?않|지도\s?않|지\s?않았|진\s?않았)")
GOOD_STATE = re.compile(r"(잘\s?(?!못|안)(?:하|드|드시|드셔|먹|챙기|챙겨|지내|걸으|걷)|문제\s?(?:가|는)?\s?없|이상\s?(?:이|은)?\s?없|불편\s?(?:함|한\s?점)?(?:이|은)?\s?없|규칙적으로\s?(?:드|하))")
RECUR = re.compile(r"(다시|또다시|또|재차|재발|이번에\s?또)\s?[가-힣\s]{0,6}(고장|안\s?되|안\s?돼|넘어|미끄러|아프|아파|문제|새|끊|멈)")
RESOLVED = re.compile(r"(해결|설치했|설치 완료|설치됐|고쳤|수리했|수리 완료|수리됐|괜찮아지|나으셨|다 나음)")
WORSE = re.compile(r"(악화|더 심해|더 자주|점점|심해지)")
BETTER = re.compile(r"(나아지|좋아지|호전|덜 아프)")
NEIGHBOR = re.compile(r"(옆집|이웃|친구분?|아는 분)")
FAMILY_SUBJ = re.compile(r"^(?:\s*)(아들|아드님|딸|따님|며느리|사위|손주|손자|손녀|남편|아내|배우자|할아버지|할머니|자녀)(?:이|가|께서|은|는|분)")

# body/health words whose owner follows the sentence subject (아드님이 허리가 아파서 병원에 다니세요 → 아드님)
PERSONAL_KW = set(KEYWORDS["medical"]) | set(KEYWORDS["mood"]) | set(KEYWORDS["walk"]) | {"넘어", "낙상", "미끄러", "주저앉"}
SPLIT = re.compile(r"(?<=[.!?。])\s*|\n+")
CLAUSE = re.compile(r"(?<=[고며서데만])\s")


def sentences(text: str) -> list[str]:
    parts = [p.strip(" .") for p in SPLIT.split(text or "") if p and p.strip(" .")]
    return parts


def sentence_meta(s: str, kw: str) -> dict:
    idx = s.find(kw)
    after = s[idx + len(kw): idx + len(kw) + 8] if idx >= 0 else ""
    clause = next((c for c in CLAUSE.split(s) if kw in c), s)
    subject = "self"
    if NEIGHBOR.search(clause):
        subject = "neighbor"
    else:
        m = FAMILY_SUBJ.match(clause)
        if not m and clause != s and kw in PERSONAL_KW and not re.search(r"[가-힣]+(?:이|가|께서|도|은|는)\s", clause):
            first = CLAUSE.split(s)[0]
            if kw not in first:
                m = FAMILY_SUBJ.match(first)
            if m and NEIGHBOR.search(first):
                subject = "neighbor"
        if m:
            w = m.group(1)
            subject = "spouse" if w in ("남편", "아내", "배우자", "할아버지", "할머니") else "child"
    fact = "actual"
    if CANCELLED.search(s):
        fact = "cancelled"
    elif CORRECTED.search(s):
        fact = "corrected"
    elif HYPO.search(s):
        fact = "hypothetical"
    elif PLANNED.search(s):
        fact = "planned"
    elif NEG_AFTER.match(after) or NEG_EXPERIENCE.match(s[idx + len(kw): idx + len(kw) + 14] if idx >= 0 else ""):
        fact = "negated"
    elif GOOD_STATE.search(clause):
        fact = "negated"  # the topic is mentioned as fine — never an automatic need
    return {"subject": subject, "factuality": fact}


def local_topics(records: list[dict], prior: dict[str, dict]) -> list[dict]:
    """records: [{record:int, text}] (de-identified or raw – same text the evidence must come from)."""
    found: dict[str, dict] = {}
    for rec in records:
        for s in sentences(rec["text"]):
            for topic, kws in KEYWORDS.items():
                kw = next((k for k in kws if k in s), None)
                if not kw:
                    continue
                meta = sentence_meta(s, kw)
                if topic == "care" and meta["subject"] in ("child", "spouse"):
                    meta["subject"] = "self"  # a family member being unavailable is the elder's care gap
                status = "new"
                res_m = [x.end() for x in RESOLVED.finditer(s)]
                rec_m = [x.start() for x in RECUR.finditer(s)]
                if res_m and rec_m and max(rec_m) > max(res_m):
                    status = "new"  # fixed, then broke again → a new need (보일러 수리 완료 후 오늘 다시 고장)
                elif res_m:
                    status = "resolved"
                elif WORSE.search(s):
                    status = "worse"
                elif BETTER.search(s):
                    status = "better"
                elif topic in prior and prior[topic]["status"] not in ("resolved",):
                    status = "ongoing"
                ev = s if len(s) <= 70 else s[:70]
                item = {"topic": topic, "status": status, "record": rec["record"], "evidence": ev, **meta, "source": "local_rules"}
                cur = found.get(topic)
                # prefer today's record (0), then actual/self facts
                if cur is None or (rec["record"] < cur["record"]) or (
                        rec["record"] == cur["record"] and cur["factuality"] != "actual" and meta["factuality"] == "actual"):
                    found[topic] = item
    return list(found.values())


def validate_ai_topics(raw: dict, records: list[dict]) -> tuple[list[dict], list[str]]:
    by_rec = {r["record"]: r["text"] for r in records}
    ok, rejected = [], []
    for t in raw.get("topics", []) if isinstance(raw.get("topics"), list) else []:
        if not isinstance(t, dict):
            rejected.append("type")
            continue
        if t.get("topic") not in TOPICS or t.get("status") not in TOPIC_STATUS:
            rejected.append("enum")
            continue
        rec = t.get("record")
        ev = t.get("evidence") or ""
        if not isinstance(rec, int) or isinstance(rec, bool) or rec not in by_rec:
            rejected.append("record")
            continue
        if not (3 <= len(ev) <= 120) or ev not in by_rec[rec]:
            rejected.append("evidence")
            continue
        subject, fact, status = t.get("subject", "self"), t.get("factuality", "actual"), t["status"]
        # server re-checks the quoted sentence: negations, "no problem" statements, family/neighbour subjects and
        # resolved→recurred order are decided by rules, never by the model alone
        sent = next((x for x in sentences(by_rec[rec]) if ev in x or x in ev), ev)
        kw = next((k for k in KEYWORDS.get(t["topic"], []) if k in sent), None)
        if kw:
            meta = sentence_meta(sent, kw)
            if meta["factuality"] != "actual":
                fact = meta["factuality"]
            if meta["subject"] != "self" and not (t["topic"] == "care" and meta["subject"] in ("child", "spouse")):
                subject = meta["subject"]
            res_m = [x.end() for x in RESOLVED.finditer(sent)]
            rec_m = [x.start() for x in RECUR.finditer(sent)]
            if res_m and rec_m and max(rec_m) > max(res_m) and status == "resolved":
                status = "new"
        ok.append({"topic": t["topic"], "status": status, "record": rec, "evidence": ev,
                   "subject": subject, "factuality": fact, "source": "ai"})
    return ok, rejected


def is_need(t: dict) -> bool:
    return t.get("subject") == "self" and t.get("factuality") in ("actual",) and t.get("status") not in ("resolved",)


FOLLOWUPS = {
    "fall": "넘어질 뻔한 곳이 화장실 말고도 있나요?",
    "meal": "식사를 거르시는 요일이나 끼니가 정해져 있나요?",
    "home": "난방이 언제부터 안 됐고, 수리 연락은 하셨나요?",
    "care": "가족 말고 연락하거나 도와줄 분이 계신가요?",
    "walk": "집 안에서 이동할 때 잡고 다니는 물건이나 보조기구가 있나요?",
    "cost": "어떤 비용이 가장 부담된다고 하셨나요?",
    "mood": "불안하거나 외롭다고 느끼시는 때가 언제인가요?",
    "medical": "최근 병원 진료나 약 복용에 바뀐 것이 있나요?",
}
NEXT_NOTES = {
    "fall": "화장실 등 이동할 때 낙상에 주의하세요.",
    "meal": "식사량과 거르는 끼니를 다시 확인하세요.",
    "home": "난방·설비 상태를 다시 확인하세요.",
    "care": "가족 방문 공백 기간에 도움받을 분이 있는지 확인하세요.",
    "walk": "보행 상태를 확인하세요.",
    "cost": "비용 부담 내용을 확인하세요.",
    "mood": "기분과 불안감을 살펴 주세요.",
    "medical": "통증·복약 상태를 확인하세요.",
}


def compose(topics: list[dict], today_text: str) -> dict:
    """Deterministic composition from (possibly user-edited) topic statuses."""
    active = [t for t in topics if t.get("status") != "unknown"]
    parts = []
    for t in active:
        lab = TOPIC_LABEL.get(t["topic"], t["topic"])
        parts.append(f"{lab}({STATUS_LABEL.get(t['status'], t['status'])})")
    summary = ("오늘 확인: " + ", ".join(parts)) if parts else "오늘 새로 확인된 특이사항이 없습니다."
    prio = ["fall", "meal", "home", "care", "walk", "medical", "cost", "mood"]
    need_topics = sorted({t["topic"] for t in topics if is_need(t)}, key=lambda x: prio.index(x) if x in prio else 99)
    followups = [FOLLOWUPS[x] for x in need_topics if x in FOLLOWUPS][:2]
    notes = [NEXT_NOTES[x] for x in need_topics if x in NEXT_NOTES][:3]
    today_ev = [t["evidence"] for t in topics if t.get("record") == 0 and t.get("factuality") == "actual" and t.get("status") != "unknown"]
    note = " / ".join(dict.fromkeys(today_ev))
    if not note:
        note = (today_text or "").strip()
    return {"summary": summary[:200], "followup_questions": followups, "next_visit_notes": notes, "special_note_draft": note[:180]}


MEMO_SYSTEM = (
    "당신은 방문요양 기록을 정리하는 보조자입니다. 기록(record 0은 오늘, 1 이상은 과거)에서 주제(fall, walk, meal, home, cost, care, mood, medical)를 찾아 "
    "근거 구절(해당 record에 실제로 있는 연속 구절, 그대로 복사)과 상태(new, ongoing, worse, better, resolved, unknown)를 구조화하세요. "
    "확인된 주제는 빠뜨리지 마세요. 당사자(self/spouse/child/family/neighbor/other)와 사실성(actual/hypothetical/negated/planned/cancelled/corrected)을 구분하세요. "
    "가족의 질환을 본인 것으로 옮기지 마세요. 후속 질문은 최대 2개, 다음 방문 주의사항 최대 3개, 특이사항(special_note)은 오늘(record 0) 사실만 180자 이내로 쓰세요. "
    "장기요양 갱신은 판단하지 마세요."
)


def ai_analyze(ai, model: str, records: list[dict], known_unresolved: list[dict]) -> dict:
    payload = {"records": records, "known_unresolved": known_unresolved}
    return ai.chat_json(purpose="memo", model=model, system=MEMO_SYSTEM, payload=payload,
                        schema_name="memo_analysis", schema=MEMO_SCHEMA)


def merge_topics(ai_topics: list[dict], rule_topics: list[dict]) -> list[dict]:
    by = {t["topic"]: t for t in rule_topics}
    for t in ai_topics:
        by[t["topic"]] = t
    order = TOPICS
    return [by[k] for k in order if k in by]


__all__ = ["local_topics", "validate_ai_topics", "compose", "ai_analyze", "merge_topics", "is_need", "sentences",
           "TOPIC_LABEL", "STATUS_LABEL", "AIError"]
