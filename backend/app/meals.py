"""Meal-day set arithmetic: overlap = existing ∩ candidate, fillable = (needed − existing) ∩ candidate."""
from __future__ import annotations

import re

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
KO = {"월": "mon", "화": "tue", "수": "wed", "목": "thu", "금": "fri", "토": "sat", "일": "sun"}
KO_LABEL = {v: k for k, v in KO.items()}

ALL = re.compile(r"(주\s*7\s*(?:회|일)|매일|연\s*365\s*일|365일|연중무휴|휴일\s*없이)")
WEEKEND = re.compile(r"(주말|토[·,\s]*일요일|토요일과 일요일|토요일, 일요일|토·일|토,일)")
WEEKDAY = re.compile(r"(평일|주중|월\s*[~\-]\s*금)")
EXPLICIT = re.compile(r"((?:[월화수목금토일](?:요일)?\s*[·,/、\s]\s*){1,6}[월화수목금토일](?:요일)?)")
SINGLE = re.compile(r"([월화수목금토일])요일")
COUNT_ONLY = re.compile(r"주\s*([1-6])\s*회")
SKIP = re.compile(r"(거르|굶|못 드|안 드|드시지 못|비어|공백|안 와|안 오|오지 않|차려 드리기 힘|혼자 드시기 어렵|대충 드)")
HOLIDAY_EXCL = re.compile(r"(공휴일\s*제외|주말\s*제외|평일만|토·?일\s*제외|휴무)")
MEAL_TYPE = [("lunchbox", re.compile(r"도시락")), ("side_dish", re.compile(r"밑반찬|반찬")),
             ("senior_restaurant", re.compile(r"경로식당|무료급식|급식소")), ("substitute", re.compile(r"대체식|간편식")),
             ("delivery", re.compile(r"배달|배송|가정\s*방문"))]


RANGE = re.compile(r"([월화수목금토일])(?:요일)?\s*(?:부터|~|∼|-|–|에서)\s*([월화수목금토일])(?:요일)?(?:\s*까지)?")
OFF_WORD = re.compile(r"(휴무|쉼|쉬는|쉽니다|쉬어|제외|미운영|운영\s*안|운영하지\s*않|배달\s*(?:없|안)|없음|빼고)")
CLAUSE_SPLIT = re.compile(r"[,，;()（）\n]|(?:하되|이되|지만|는데|다만|단,|단\s)")


def _days_in(c: str) -> set[str]:
    days: set[str] = set()
    if ALL.search(c):
        return set(DAYS)
    for m in RANGE.finditer(c):
        a, b = DAYS.index(KO[m.group(1)]), DAYS.index(KO[m.group(2)])
        days |= set(DAYS[a:b + 1]) if a <= b else set(DAYS[a:] + DAYS[:b + 1])
    c = RANGE.sub(" ", c)
    if WEEKEND.search(c):
        days |= {"sat", "sun"}
    if WEEKDAY.search(c):
        days |= {"mon", "tue", "wed", "thu", "fri"}
    for m in EXPLICIT.finditer(c):
        for ch in re.findall(r"[월화수목금토일]", m.group(1)):
            days.add(KO[ch])
    for m in SINGLE.finditer(c):
        days.add(KO[m.group(1)])
    return days


def parse_days(text: str) -> set[str] | None:
    """Days explicitly stated, after ranges (화~목, 월요일부터 금요일까지) and closed/excluded days
    (토요일 휴무, 주말 제외) are applied. None = not determinable (e.g. count only)."""
    if not text:
        return None
    on: set[str] = set()
    off: set[str] = set()
    for c in CLAUSE_SPLIT.split(text):
        if not c or not c.strip():
            continue
        d = _days_in(c)
        if not d:
            continue
        if OFF_WORD.search(c) and not re.search(r"평일만|주중만", c):
            # '매일' inside an off-clause ('매일 배달 없음') is not a closing rule for every day
            off |= d if not ALL.search(c) else set()
        else:
            on |= d
    if not on:
        return None
    return on - off


def needed_days(sentences: list[str]) -> set[str]:
    out: set[str] = set()
    for s in sentences:
        if not SKIP.search(s):
            continue
        # only the clause that talks about skipping
        clauses = re.split(r"(?:는데|지만|고)\s", s)
        for c in clauses:
            if SKIP.search(c):
                d = parse_days(c)
                if d:
                    out |= d
    return out


def reported_existing(sentences: list[str]) -> set[str]:
    out: set[str] = set()
    for s in sentences:
        for c in re.split(r"(?:는데|지만)\s", s):
            if re.search(r"(도시락|반찬|식사)", c) and re.search(r"(오|받|배달)", c) and not SKIP.search(c):
                d = parse_days(c)
                if d:
                    out |= d
    return out


def meal_types(text: str) -> list[str]:
    return [k for k, p in MEAL_TYPE if p.search(text or "")]


def compute(existing: set[str], needed: set[str], candidate: set[str] | None) -> dict:
    order = lambda s: [d for d in DAYS if d in s]  # noqa: E731
    res = {"existing": order(existing), "needed": order(needed),
           "candidate": order(candidate) if candidate is not None else None,
           "overlap": order(existing & candidate) if candidate is not None else None,
           "fillable": order((needed - existing) & candidate) if candidate is not None else None,
           "confirmed": False, "note": "담당자가 실제 제공을 확인하기 전에는 요일을 확정하지 않습니다."}
    if candidate is None:
        res["note"] = "사업 원문에 지원 요일이 없어 요일을 정하지 않았습니다(횟수만으로 요일을 만들지 않음)."
    return res


def label(days: list[str] | None) -> str:
    if days is None:
        return "확인 필요"
    return "·".join(KO_LABEL[d] for d in days) if days else "없음"
