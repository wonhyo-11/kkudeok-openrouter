"""Generic condition parsing/evaluation for ANY program detail text (not a per-program dictionary).

Each condition gets kind (required / any_of / exclusion / exception) and verdict (met / unmet / unknown).
Unrecognised required conditions are never auto-met; they become questions.
"""
from __future__ import annotations

import re

LINE_SPLIT = re.compile(r"\n+|(?:^|\s)[○●◦▶▷■□◆◇※•·\-–]\s+|(?:^|\s)[①-⑳]\s*|(?:^|\s)\d\)\s*|(?:^|\s)[가-하]\.\s+")
CONDITION_HINT = re.compile(r"(대상|자\b|자\s|자,|자$|가구|세\s?이상|세\s?이하|세\s?미만|세\s?초과|거주|소득|수급|등록|진단|제외|해당|어르신|노인|장애|판정|등급|이용 ?중|받는"
                            r"|필수|반드시|확진|소지|보유|투석|유공자|보훈|환자|질환|증명|이어야|여야|에\s?한(?:함|하여|해)|한정|자격|요건)")
# explicit conjunction words split a line into AND segments; a segment with an OR word is an any-of group
AND_SPLIT = re.compile(r"(?:이며|이고|이면서|하면서|하며|면서|그리고|동시에)\s*")
OR_WORD = re.compile(r"(또는|이거나|거나|중\s*하나|중\s*1|어느\s*하나|혹은)")

AGE = re.compile(r"(?:만\s*)?(\d{2,3})\s*세\s*(이상|초과|이하|미만)")
RESIDENCE = re.compile(r"(\d+)\s*(개월|년)\s*이상[^.]{0,6}(?:계속\s*)?(?:거주|주민등록)")
DISTRICT = re.compile(r"([가-힣]{1,4}구)\s*(?:에\s*)?(?:거주|주민등록|관내)")
SIDO = re.compile(r"(서울특별시|서울시|부산광역시|대구광역시|인천광역시|광주광역시|대전광역시|울산광역시|세종특별자치시|경기도|강원[가-힣]*도|충청[남북]도|전라[남북]도|전북특별자치도|경상[남북]도|제주특별자치도)\s*(?:에\s*)?(?:거주|주민등록)")
FACTS = [
    ("basic_livelihood", re.compile(r"(기초생활\s*수급|생계급여|의료급여\s*수급|국민기초생활)")),
    ("near_poverty", re.compile(r"차상위")),
    ("basic_pension", re.compile(r"기초연금\s*수급")),
    ("lives_alone", re.compile(r"(독거|홀로\s*사|혼자\s*사|1인\s*가구)")),
    ("ltc_grade", re.compile(r"장기요양\s*(?:등급|수급자|인정자|급여\s*수급)")),
    ("ltc_none", re.compile(r"(등급\s*외|장기요양\s*(?:등급\s*)?미판정)")),
    ("disability_registered", re.compile(r"(등록\s*장애인|장애인\s*등록|장애의\s*정도|장애\s*정도)")),
    ("dementia_diagnosis", re.compile(r"치매\s*(?:진단|환자|판정)")),
    ("low_income", re.compile(r"(기준\s*중위소득\s*\d+\s*%|저소득)")),
    ("facility_resident", re.compile(r"(시설\s*입소|시설에\s*입소|요양원\s*입소)")),
    ("same_service", re.compile(r"(유사|동일|같은)\s*(?:서비스|사업|급여|지원)")),
    # facts the server cannot know from the profile → always "unknown" (never auto-met)
    ("dialysis", re.compile(r"투석")),
    ("veteran", re.compile(r"(국가유공자|보훈대상|유공자증)")),
    ("parkinson", re.compile(r"파킨슨")),
    ("diagnosis_other", re.compile(r"(확진|진단서|진단을\s*받|질환자|환자)")),
    ("document_required", re.compile(r"(증명서|확인서|소지자|보유자|증\s*소지|필수\s*제출)")),
]
OTHER_PERSON = re.compile(r"(자녀|손자녀|가구원|배우자|부양의무자|보호자)")


def split_lines(text: str) -> list[str]:
    parts = [p.strip(" ,;") for p in LINE_SPLIT.split(text or "") if p and p.strip(" ,;")]
    return [p for p in parts if len(p) >= 4]


def _kind(line: str) -> str:
    if re.search(r"(제외|지원\s*불가|대상\s*아님|중복\s*(?:지원|수혜|이용)\s*(?:불가|제한))", line):
        return "exclusion"
    if re.search(r"(다만|단,|예외|그러하지\s*아니)", line):
        return "exception"
    if re.search(r"(또는|이거나|중\s*하나|중\s*1|어느\s*하나)", line):
        return "any_of"
    return "required"


def profile_fact(fact: str, profile: dict, ledger: list[dict]) -> str:
    inc = profile.get("income_class") or "미확인"
    if fact == "basic_livelihood":
        if "기초생활" in inc or "생계급여" in inc or "의료급여" in inc:
            return "met"
        return "unmet" if inc.startswith("일반") else "unknown"
    if fact == "near_poverty":
        if "차상위" in inc:
            return "met"
        return "unmet" if inc.startswith("일반") else "unknown"
    if fact == "basic_pension":
        return "met" if "기초연금" in inc else ("unmet" if inc.startswith("일반") else "unknown")
    if fact == "low_income":
        return "met" if any(x in inc for x in ("기초생활", "차상위", "생계급여", "의료급여")) else "unknown"
    if fact == "lives_alone":
        la = profile.get("lives_alone") or "미확인"
        return "met" if la.startswith("예") else ("unmet" if la.startswith("아니") else "unknown")
    if fact == "ltc_grade":
        g = profile.get("grade") or ""
        return "met" if re.search(r"[1-5]등급|인지지원", g) else ("unmet" if g in ("등급외", "없음") else "unknown")
    if fact == "ltc_none":
        g = profile.get("grade") or ""
        return "unmet" if re.search(r"[1-5]등급", g) else ("met" if g in ("등급외", "없음") else "unknown")
    if fact == "facility_resident":
        return "unmet" if profile.get("in_facility") is False else "unknown"
    return "unknown"


def _facts(seg: str, profile: dict, ledger: list[dict]) -> list[tuple[str, str]]:
    verdicts: list[tuple[str, str]] = []
    age = profile.get("age")
    for m in AGE.finditer(seg):
        n, op = int(m.group(1)), m.group(2)
        if OTHER_PERSON.search(seg[:m.start()][-12:]) or age is None:
            verdicts.append((f"age:{n}{op}", "unknown"))
        else:
            ok = {"이상": age >= n, "초과": age > n, "이하": age <= n, "미만": age < n}[op]
            verdicts.append((f"age:{n}{op}", "met" if ok else "unmet"))
    if RESIDENCE.search(seg):
        verdicts.append(("residence_period", "unknown"))  # never inferred
    for m in SIDO.finditer(seg):
        sd = m.group(1).replace("서울시", "서울특별시")
        verdicts.append(("sido", "met" if (profile.get("sido") or "") == sd else "unmet"))
    for m in DISTRICT.finditer(seg):
        g = m.group(1)
        if g in ("자치구", "해당구"):
            continue
        verdicts.append(("district", "met" if (profile.get("sigungu") or "") == g else "unmet"))
    for fact, pat in FACTS:
        if pat.search(seg):
            if fact in ("same_service", "dialysis", "veteran", "parkinson", "diagnosis_other", "document_required"):
                if fact == "diagnosis_other" and any(f in ("dementia_diagnosis", "parkinson") for f, _ in verdicts):
                    continue
                verdicts.append((fact, "unknown"))
            else:
                verdicts.append((fact, profile_fact(fact, profile, ledger)))
    return verdicts


def _all_of(vs: list[str]) -> str:
    return "unmet" if "unmet" in vs else ("unknown" if "unknown" in vs else "met")


def _any_of(vs: list[str]) -> str:
    return "met" if "met" in vs else ("unmet" if vs and all(v == "unmet" for v in vs) else "unknown")


def evaluate(detail: dict, profile: dict, ledger: list[dict]) -> list[dict]:
    """Each line → AND over segments split by explicit conjunctions (이며/이고/이면서…);
    a segment containing an OR word (또는/이거나/중 하나…) is an any-of group.
    e.g. '만 85세 이상이며 독거 또는 기초생활수급 중 하나 이상' = age≥85 AND (독거 OR 수급)."""
    text_target = detail.get("target") or ""
    text_crit = detail.get("criteria") or ""
    lines = split_lines(text_target) + split_lines(text_crit)
    out: list[dict] = []
    for line in lines:
        if not CONDITION_HINT.search(line):
            continue
        kind = _kind(line)
        segs = [x for x in AND_SPLIT.split(line) if x.strip()] or [line]
        seg_results: list[tuple[str, list[tuple[str, str]], bool]] = []
        for seg in segs:
            fs = _facts(seg, profile, ledger)
            is_or = bool(OR_WORD.search(seg))
            if not fs:
                if kind in ("required", "any_of") and CONDITION_HINT.search(seg) and len(segs) > 1:
                    seg_results.append(("unknown", [], is_or))  # an un-parsed conjunct is never auto-met
                continue
            vs = [v for _, v in fs]
            if kind == "exclusion" and not is_or:
                seg_results.append((_any_of(vs), fs, is_or))  # '시설 입소자, 수급자 제외' = either excluded
            else:
                seg_results.append((_any_of(vs) if is_or else _all_of(vs), fs, is_or))
        facts = [f for _, fs, _ in seg_results for f in fs]
        if not seg_results:
            if kind in ("required", "any_of"):
                out.append({"kind": "required" if kind == "required" else kind, "text": line[:160], "verdict": "unknown",
                            "basis": "해석할 수 없는 조건 — 확인 필요", "facts": []})
            elif kind == "exclusion":
                out.append({"kind": kind, "text": line[:160], "verdict": "unknown", "basis": "제외 조건 해당 여부 확인 필요", "facts": []})
            elif kind == "exception":
                out.append({"kind": kind, "text": line[:160], "verdict": "unknown", "basis": "예외 조건 확인 필요", "facts": []})
            continue
        seg_vs = [v for v, _, _ in seg_results]
        verdict = _all_of(seg_vs)  # segments are always AND-ed (exclusion: the excluded group is the conjunction)
        if kind == "any_of" and len(seg_results) > 1:
            kind = "required"  # mixed AND/OR line — the whole line must hold
        out.append({"kind": kind, "text": line[:160], "verdict": verdict, "facts": [f for f, _ in facts],
                    "basis": " AND ".join(("(" + " OR ".join(f"{f}={v}" for f, v in fs) + ")") if is_or else ", ".join(f"{f}={v}" for f, v in fs)
                                          for _, fs, is_or in seg_results if fs) or "확인 필요"})
    return out


def classify(conds: list[dict]) -> tuple[str, list[str]]:
    """→ (category, questions). category: candidate | extra_check | mismatch"""
    questions: list[str] = []
    mismatch = False
    unknown = False
    for c in conds:
        k, v = c["kind"], c["verdict"]
        if k in ("required", "any_of"):
            if v == "unmet":
                mismatch = True
            elif v == "unknown":
                unknown = True
                questions.append(f"확인 필요: {c['text']}")
        elif k == "exclusion":
            if v == "met":
                mismatch = True
            elif v == "unknown":
                unknown = True
                questions.append(f"제외 대상인지 확인: {c['text']}")
        elif k == "exception":
            if v == "unmet" and c.get("facts"):
                continue  # the exception clearly does not apply to this person
            unknown = True
            questions.append(f"예외 조건 확인: {c['text']}")
    if mismatch:
        return "mismatch", questions
    if unknown:
        return "extra_check", questions
    return "candidate", questions


def apply_condition_review(review: dict, detail: dict, profile: dict, ledger: list[dict]) -> list[dict]:
    """Model-interpreted conditions (separate step). Server verifies quote ∈ source text and decides verdicts itself."""
    src = " ".join([detail.get("target") or "", detail.get("criteria") or "", detail.get("benefit") or ""])
    fact_map = {"age_65": ("age", 65), "age_70": ("age", 70), "age_75": ("age", 75), "age_80": ("age", 80)}
    out = []
    for c in review.get("conditions", []) if isinstance(review, dict) else []:
        q = (c.get("quote") or "").strip()
        if not q or q not in src or c.get("kind") not in ("required", "any_of", "exclusion", "exception"):
            continue  # unverifiable model interpretation is ignored
        f = c.get("fact")
        if f in fact_map:
            age = profile.get("age")
            v = "unknown" if age is None else ("met" if age >= fact_map[f][1] else "unmet")
        elif f in ("seoul_resident",):
            v = "met" if (profile.get("sido") or "").startswith("서울") else "unmet"
        elif f == "district_resident":
            v = "unknown"
        elif f in ("basic_livelihood", "near_poverty", "basic_pension", "lives_alone", "ltc_grade", "low_income"):
            v = profile_fact(f, profile, ledger)
        else:
            v = "unknown"
        out.append({"kind": c["kind"], "text": q[:160], "verdict": v, "facts": [f], "basis": f"모델 해석(인용 확인됨) · 판정은 서버: {f}={v}"})
    return out
