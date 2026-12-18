"""AI welfare-program discovery pipeline (requirements §6-1 A–G).

C: full public population → pre-filter with reasons
D: KKUDEOK_RECOMMEND_MODEL selects from ALL remaining programs, in batches (every program sent ≥ once)
E: server re-verifies code/name/record/quote/context/relevance/duplicates, then source detail + conditions
F: five result categories (candidate ≤5, extra_check, mismatch, statement_check, detail_unverified)
G: distinct statuses + diagnostics (no raw text, no PII, no keys)
"""
from __future__ import annotations

import hashlib
import re
import secrets
from datetime import date

from . import conditions as cond
from . import meals
from .memo import CANCELLED, CORRECTED, FAMILY_SUBJ, HYPO, KEYWORDS, NEG_AFTER, NEIGHBOR, PLANNED, RESOLVED, sentences
from .openrouter import CONDITION_SCHEMA, RECOMMEND_RULES, RECOMMEND_SCHEMA, AIError

PROGRAM_TOPICS = {
    "fall": ["낙상", "손잡이", "미끄럼", "안전바", "안전 손잡이", "안전손잡이", "주거환경 개선", "주거환경개선"],
    "walk": ["보행", "이동", "보조기기", "보장구", "휠체어", "지팡이", "복지용구", "교통", "외출", "보행기"],
    "meal": ["식사", "도시락", "급식", "반찬", "경로식당", "영양", "대체식", "끼니", "식품", "푸드"],
    "home": ["난방", "에너지", "주거", "집수리", "보일러", "연료", "연탄", "냉난방", "개보수", "주택", "손잡이"],
    "cost": ["생활비", "생계", "긴급", "요금", "감면", "수당", "지원금", "경제", "소득", "바우처"],
    "care": ["돌봄", "안부", "방문", "응급안전", "독거", "홀로", "보호", "요양", "가사", "안심", "케어"],
    "mood": ["말벗", "정서", "우울", "상담", "안부", "여가", "고독", "외로", "심리", "친구"],
    "medical": ["의료", "진료", "병원", "치료", "건강", "검진", "약제", "의료비", "치매", "재활", "간호"],
}
STATEMENT_HINT = re.compile(r"(감면|할인|감경|바우처)")
STATEMENT_ASK = re.compile(r"(적용됐|적용되|적용이|고지서|명세서|받고 있는지|빠졌)")
OTHER_GU = re.compile(r"([가-힣]{1,4}구)(?![가-힣])")
YOUTH_ONLY = re.compile(r"(영유아|아동|청소년|청년|임신|출산|대학생|학생|신혼|영아)")
SEOUL_MEAL_NOTICE = {"url": "https://news.seoul.go.kr/welfare/archives/18172", "title": "서울시 어르신 식사 지원 안내(공식)",
                     "note": "AI 후보와 별개인 공식 안내입니다. 제공 횟수와 적용 조건은 현재 원문을 확인한 뒤 안내하세요."}

ACTIVE_LEDGER = {"applying", "approved", "receipt_check", "visit_answered", "staff_confirmed", "providing"}


def norm_name(s: str) -> str:
    return re.sub(r"[\s()\[\]·,._\-]", "", s or "")


def topics_of_text(text: str, table: dict[str, list[str]]) -> set[str]:
    return {t for t, kws in table.items() if any(k in (text or "") for k in kws)}


def program_topics(p: dict) -> set[str]:
    return topics_of_text(" ".join([p.get("name", ""), p.get("summary", ""), p.get("themes", "")]), PROGRAM_TOPICS)


# ---------------- C. pre-filter ----------------
def prefilter(programs: list[dict], profile: dict, ledger: list[dict], today: date) -> tuple[list[dict], dict, list[dict]]:
    kept, excluded_list = [], []
    reasons: dict[str, int] = {}
    seen: set[tuple[str, str]] = set()
    active_codes = {lg["program_code"] for lg in ledger if lg.get("program_code") and lg["status"] in ACTIVE_LEDGER}
    sido, sgg = profile.get("sido") or "", profile.get("sigungu") or ""

    def ex(p: dict, why: str):
        reasons[why] = reasons.get(why, 0) + 1
        excluded_list.append({"source": p["source"], "code": p["code"], "name": p["name"], "reason": why})

    for p in programs:
        key = (p["source"], p["code"])
        if key in seen:
            ex(p, "duplicate_row")
            continue
        seen.add(key)
        if p["source"] == "local":
            if p.get("sido") and sido and p["sido"] != sido:
                ex(p, "other_region")
                continue
            psg = (p.get("sigungu") or "").strip()
            if psg and psg not in (sgg, "전체", "본청", sido, "시 전체", "시본청") and not psg.endswith("본청"):
                ex(p, "other_district")
                continue
            if not psg:
                gus = {g for g in OTHER_GU.findall((p.get("dept") or "") + " " + (p.get("name") or "")) if g not in ("자치구",)}
                if gus and sgg not in gus:
                    ex(p, "other_district")
                    continue
        end = (p.get("end") or "").replace("-", "")
        if len(end) == 8 and end.isdigit() and end < today.strftime("%Y%m%d"):
            ex(p, "expired")
            continue
        life = p.get("life") or ""
        if life and "노년" not in life and YOUTH_ONLY.search(life) and (profile.get("age") or 0) >= 65:
            ex(p, "age_mismatch")
            continue
        tg = p.get("targets") or ""
        if tg and YOUTH_ONLY.search(tg) and not re.search(r"(노인|어르신|장애|저소득|전체|해당없음)", tg) and not life:
            ex(p, "target_mismatch")
            continue
        if p["code"] in active_codes:
            ex(p, "active_same")
            continue
        kept.append(p)
    return kept, reasons, excluded_list


# ---------------- E. verification helpers ----------------
def _sentence_with(text: str, quote: str) -> str:
    for s in sentences(text):
        if quote in s or s in quote:
            return s
    return text


def context_check(record_text: str, quote: str) -> str | None:
    s = _sentence_with(record_text, quote)
    clauses = re.split(r"(?<=[고며서데만])\s", s)
    clause = next((c for c in clauses if quote[:6] in c or c in quote), s)
    if NEIGHBOR.search(clause):
        return "context_other_person"
    topics = topics_of_text(s, KEYWORDS)
    if FAMILY_SUBJ.match(clause) and not (topics & {"care"}) :
        return "context_other_person"
    if CANCELLED.search(s) or CORRECTED.search(s):
        return "context_not_actual"
    if HYPO.search(s) or PLANNED.search(s):
        return "context_not_actual"
    for kws in KEYWORDS.values():
        for k in kws:
            i = clause.find(k)
            if i >= 0 and NEG_AFTER.match(clause[i + len(k): i + len(k) + 8]):
                return "context_negated"
    return None


def resolved_later(records: list[dict], rec_idx: int, topics: set[str]) -> bool:
    """A more recent record (smaller index) explicitly resolves/corrects the same topic."""
    for r in records:
        if r["record"] >= rec_idx:
            continue
        for s in sentences(r["text"]):
            if (RESOLVED.search(s) or CORRECTED.search(s) or CANCELLED.search(s)) and topics & topics_of_text(s, KEYWORDS):
                return True
    return False


def input_key(parts: dict) -> str:
    raw = "|".join(f"{k}={parts[k]}" for k in sorted(parts))
    return hashlib.sha256(raw.encode()).hexdigest()


class Recommender:
    def __init__(self, settings, ai, public, clock):
        self.settings, self.ai, self.public, self.clock = settings, ai, public, clock

    def _row(self, i: int, p: dict) -> dict:
        region = " ".join(x for x in [p.get("sido"), p.get("sigungu")] if x) or ("전국" if p["source"] == "central" else "")
        return {"row": i, "source": p["source"], "code": p["code"], "name": p["name"],
                "summary": (p.get("summary") or "")[:220], "target": (p.get("targets") or "")[:80],
                "life": (p.get("life") or "")[:40], "dept": (p.get("dept") or p.get("org") or "")[:40], "region": region}

    def run(self, ctx: dict) -> tuple[dict, dict]:
        diag = {"trace_id": "rt-" + secrets.token_hex(4), "model": self.settings.recommend_model, "mode": "live",
                "central_count": 0, "local_count": 0, "prefilter_excluded": {}, "review_unique": 0, "sent_unique": 0,
                "sent_equals_review": None, "batches": [], "model_selected": 0, "rejected": {}, "detail_lookups": 0,
                "final": {}, "public_status": {}}
        res = {"status": "running", "message": "", "candidates": [], "extra_check": [], "mismatch": [],
               "statement_check": [], "detail_unverified": [], "requested_lookup": [], "seoul_meal_notice": None,
               "data_basis": None, "counts": {}}
        profile, ledger = ctx["profile"], ctx["ledger"]
        today = self.clock.now().date()

        # --- C. population ---
        if not self.public.key_configured:
            res.update(status="public_data_error", message="공공 복지사업 자료 연결이 아직 설정되지 않아 사업 비교를 하지 않았어요(센터 관리자 설정 필요). 방문·메모·갱신 확인은 그대로 쓸 수 있어요.")
            diag["public_status"] = {"central": "no_key", "local": "no_key"}
            return res, diag
        cat = self.public.catalog(profile.get("sido") or "")
        c, l = cat["central"], cat["local"]
        diag["public_status"] = {"central": c.status, "local": l.status}
        diag["central_count"], diag["local_count"] = len(c.programs), len(l.programs)
        diag["mode"] = "live" if "live" in (c.mode, l.mode) else "stored"
        res["data_basis"] = {"central": {"fetched_at": c.fetched_at, "mode": c.mode, "status": c.status, "total": c.total_count},
                             "local": {"fetched_at": l.fetched_at, "mode": l.mode, "status": l.status, "total": l.total_count,
                                       "sido": profile.get("sido")}}
        hard = {"auth_error", "quota", "error", "no_key"}
        if c.status in hard and l.status in hard:
            res.update(status="public_data_error", message=f"공공자료 조회 실패: 중앙 {c.message or c.status} / 지자체 {l.message or l.status}")
            return res, diag
        partial_public = c.status not in ("ok", "zero") or l.status not in ("ok", "zero")
        programs = c.programs + l.programs
        kept, reasons, excluded = prefilter(programs, profile, ledger, today)
        diag["prefilter_excluded"] = reasons
        diag["review_unique"] = len({(p["source"], p["code"]) for p in kept})

        # requested lookup: programs the elder asked about by name (shown even if excluded)
        all_text = " ".join(r["text"] for r in ctx["records"])
        for p in programs:
            nm = p.get("name") or ""
            if len(nm) >= 4 and nm in all_text:
                exr = next((e for e in excluded if e["code"] == p["code"] and e["source"] == p["source"]), None)
                res["requested_lookup"].append({"source": p["source"], "code": p["code"], "name": nm,
                                                "found": True, "excluded_reason": exr["reason"] if exr else None})

        if not ctx.get("records_ok", True):
            res.update(status="verification_hold", message="식별 정보가 남아 외부 분석을 멈췄습니다. 메모를 수동으로 확인하세요.")
            return res, diag
        if not self.settings.ai_enabled:
            res.update(status="disabled", message="AI 외부 분석이 꺼져 있습니다(KKUDEOK_AI_ENABLED=0).")
            return res, diag
        if not self.ai.key_configured:
            res.update(status="no_key", message="AI 사업 비교가 설정되지 않았어요(센터 관리자 설정 필요). 방문·메모·갱신 확인은 그대로 쓸 수 있어요.")
            return res, diag
        def seoul_notice():
            meal_need = any(n["topic"] == "meal" for n in ctx["needs"])
            meal_results = [x for k in ("candidates", "extra_check", "statement_check") for x in res[k] if "meal" in program_topics(x)]
            if (profile.get("sido") or "").startswith("서울") and (profile.get("age") or 0) >= 65 and meal_need and not meal_results \
                    and c.status in ("ok", "zero") and l.status in ("ok", "zero"):
                res["seoul_meal_notice"] = SEOUL_MEAL_NOTICE
        if not kept:
            res.update(status="no_match" if not partial_public else "partial", message="사전 대조 후 검토할 사업이 없습니다(정상 0건).")
            res["counts"] = {"population": len(programs), "reviewed": 0, "sent": 0, "model_selected": 0}
            seoul_notice()
            return res, diag

        # --- D. model selection over ALL kept programs ---
        try:
            self.ai.check_model(self.settings.recommend_model)
        except AIError as e:
            res.update(status="model_unavailable" if e.code == "model_unavailable" else ("timeout" if e.code == "timeout" else "model_error"),
                       message=e.message)
            return res, diag
        kept_sorted = sorted(kept, key=lambda p: (p["source"], p["code"]))
        bs = max(1, self.settings.batch_size)
        batches = [kept_sorted[i:i + bs] for i in range(0, len(kept_sorted), bs)]
        sent: set[tuple[str, str]] = set()
        selected: list[tuple[dict, dict]] = []  # (match, program)
        payload_base = {"records": ctx["records"], "profile": ctx["model_profile"], "needs": ctx["needs"],
                        "current_services": ctx["current_services"], "field_answers": ctx["field_answers"]}
        last_err = None
        for bi, batch in enumerate(batches):
            rows = [self._row(i, p) for i, p in enumerate(batch)]
            row_map = {(r["source"], r["code"]): (r, p) for r, p in zip(rows, batch)}
            try:
                out = self.ai.chat_json(purpose="recommend", model=self.settings.recommend_model, system=RECOMMEND_RULES,
                                        payload={**payload_base, "programs": rows}, schema_name="program_matches",
                                        schema=RECOMMEND_SCHEMA)
                sent |= set(row_map)
                matches = out.get("matches")
                if not isinstance(matches, list):
                    raise AIError("invalid_response", "matches 배열이 없습니다.")
                diag["batches"].append({"index": bi, "size": len(rows), "ok": True, "selected": len(matches)})
                for m in matches:
                    if not isinstance(m, dict):
                        self._rej(diag, "malformed")
                        continue
                    hit = row_map.get((m.get("source"), m.get("code")))
                    if not hit:
                        self._rej(diag, "code_unknown")
                        continue
                    r, p = hit
                    if norm_name(m.get("name", "")) != norm_name(r["name"]):
                        self._rej(diag, "name_mismatch")
                        continue
                    selected.append((m, p))
            except AIError as e:
                sent |= set(row_map)  # was sent (attempted) — still recorded separately as failed batch
                diag["batches"].append({"index": bi, "size": len(rows), "ok": False, "error": e.code})
                last_err = e
        review_set = {(p["source"], p["code"]) for p in kept}
        diag["sent_unique"] = len(sent)
        diag["sent_equals_review"] = sent == review_set
        diag["sent_codes_hash"] = hashlib.sha256("|".join(sorted(f"{a}:{b}" for a, b in sent)).encode()).hexdigest()[:16]
        diag["model_selected"] = len(selected)
        ok_batches = [b for b in diag["batches"] if b["ok"]]
        if not ok_batches:
            code = last_err.code if last_err else "model_error"
            res.update(status="timeout" if code == "timeout" else ("model_unavailable" if code == "model_unavailable" else "model_error"),
                       message=(last_err.message if last_err else "AI 사업 비교 실패"))
            return res, diag

        # --- E. verification ---
        by_rec = {r["record"]: r for r in ctx["records"]}
        dedup: dict[tuple[str, str], tuple[dict, dict]] = {}
        for m, p in selected:
            rec = m.get("record")
            ev = (m.get("evidence") or "").strip()
            if not isinstance(rec, int) or isinstance(rec, bool) or rec not in by_rec:
                self._rej(diag, "record_unknown")
                continue
            if not (3 <= len(ev) <= 70) or ev not in by_rec[rec]["text"]:
                self._rej(diag, "quote_invalid")
                continue
            why = context_check(by_rec[rec]["text"], ev)
            if why:
                self._rej(diag, why)
                continue
            s = _sentence_with(by_rec[rec]["text"], ev)
            ev_topics = topics_of_text(s, KEYWORDS)
            if ev_topics & ctx.get("resolved_topics", set()) and not (ev_topics - ctx.get("resolved_topics", set())):
                self._rej(diag, "resolved_need")
                continue
            if resolved_later(ctx["records"], rec, ev_topics):
                self._rej(diag, "resolved_need")
                continue
            pt = program_topics(p)
            if ev_topics and pt and not (ev_topics & pt):
                self._rej(diag, "irrelevant")
                continue
            dup = next((lg for lg in ledger if lg["status"] in ACTIVE_LEDGER and (
                (lg.get("program_code") and lg["program_code"] == p["code"]) or norm_name(lg["program_name"]) == norm_name(p["name"]))), None)
            if dup:
                self._rej(diag, "duplicate_active")
                continue
            k = (p["source"], p["code"])
            if k not in dedup or rec < dedup[k][0]["record"]:
                dedup[k] = (m, p)

        # --- E. detail + conditions ---
        existing_meal = set()
        for lg in ledger:
            if lg.get("category") == "meal" and lg["status"] == "providing":
                existing_meal |= set(lg.get("days") or [])
        today_sents = [s for r in ctx["records"] if r["record"] == 0 for s in sentences(r["text"])]
        all_sents = [s for r in ctx["records"] for s in sentences(r["text"])]
        need_days = meals.needed_days(today_sents) or meals.needed_days(all_sents)
        if not existing_meal:
            existing_meal = meals.reported_existing(today_sents)
            existing_unconfirmed = bool(existing_meal)
        else:
            existing_unconfirmed = False
        for (src, code), (m, p) in dedup.items():
            diag["detail_lookups"] += 1
            det = self.public.get_detail(src, code)
            item = self._result(m, p, ctx, det)
            if det.get("status") != "ok":
                item["missing_facts"] = list(dict.fromkeys(item["missing_facts"] + ["상세 자료 확인 필요"]))
                res["detail_unverified"].append(item)
                continue
            d = det["detail"]
            if not ((d.get("target") or "").strip() or (d.get("criteria") or "").strip()):
                item["missing_facts"] = list(dict.fromkeys(item["missing_facts"] + ["상세 지원 대상 정보 없음 — 담당 기관 확인 필요"]))
                res["detail_unverified"].append({**item, "reason": item["reason"] + " (상세 지원 대상 정보 없음)"})
                continue
            if d.get("code") != code or (d.get("name") and norm_name(d["name"]) != norm_name(p["name"])):
                res["detail_unverified"].append({**item, "reason": item["reason"] + " (상세 자료가 다른 사업을 가리킴)"})
                continue
            item.update(target=d.get("target") or "확인 필요", apply_method=d.get("apply_method") or "확인 필요",
                        link=d.get("link") or p.get("link") or "확인 필요", benefit=d.get("benefit") or "확인 필요",
                        detail_fetched_at=det.get("fetched_at"))
            conds = cond.evaluate(d, ctx["profile"], ledger)
            if any(c["verdict"] == "unknown" and not c["facts"] for c in conds) and ctx.get("allow_condition_review", True):
                conds = self._condition_review(d, ctx, conds, diag)
            item["conditions"] = [{k: v for k, v in c.items() if k != "facts"} for c in conds]
            category, qs = cond.classify(conds)
            item["questions"] = list(dict.fromkeys(item["questions"] + qs))[:6]
            pt = program_topics(p)
            if "meal" in pt and (need_days or existing_meal):
                cand_days = meals.parse_days(" ".join([d.get("benefit") or "", d.get("summary") or "", p.get("summary") or "", d.get("cycle") or ""]))
                md = meals.compute(existing_meal, need_days, cand_days)
                md["existing_unconfirmed"] = existing_unconfirmed
                md["meal_types"] = meals.meal_types(" ".join([p["name"], p.get("summary") or "", d.get("benefit") or ""]))
                item["meal_days"] = md
                if cand_days is None:
                    item["questions"].append("이 사업이 실제로 지원하는 요일을 확인하세요.")
                    if category == "candidate":
                        category = "extra_check"
                elif md["fillable"] == [] and need_days:
                    item["difference"] = "필요한 요일과 겹치는 지원 요일이 없습니다."
                    if category == "candidate":
                        category = "mismatch"
                else:
                    item["difference"] = (f"겹치는 날: {meals.label(md['overlap'])} · 보완 가능한 날: {meals.label(md['fillable'])}")
            ev_sentence = _sentence_with(by_rec[m["record"]]["text"], m["evidence"])
            if STATEMENT_HINT.search(p["name"] + (p.get("summary") or "")) and STATEMENT_ASK.search(ev_sentence) and category != "mismatch":
                category = "statement_check"
            if category == "candidate" and m.get("missing_facts"):
                category = "extra_check"  # the model itself said facts are missing
            {"candidate": res["candidates"], "extra_check": res["extra_check"], "mismatch": res["mismatch"],
             "statement_check": res["statement_check"]}[category].append(item)

        # rank & cap
        res["candidates"].sort(key=lambda x: (x["record"], sum(1 for c in x["conditions"] if c["verdict"] == "unknown"),
                                              0 if x["source"] == "local" else 1))
        overflow = res["candidates"][5:]
        res["candidates"] = res["candidates"][:5]
        if overflow:
            diag["over_cap"] = len(overflow)
        # Seoul meal notice (separate area, not counted as AI candidates)
        seoul_notice()
        diag["final"] = {k: len(res[k]) for k in ("candidates", "extra_check", "mismatch", "statement_check", "detail_unverified")}
        res["counts"] = {"population": len(programs), "reviewed": diag["review_unique"], "sent": diag["sent_unique"],
                         "model_selected": diag["model_selected"], **diag["final"]}
        failed = [b for b in diag["batches"] if not b["ok"]]
        if failed or partial_public:
            res["status"] = "partial"
            res["message"] = (f"묶음 {len(failed)}/{len(diag['batches'])}개 실패" if failed else "") + \
                             (" · 공공자료 일부만 조회됨" if partial_public else "")
        elif res["candidates"]:
            res["status"] = "success"
        elif diag["model_selected"] and not any(res[k] for k in ("extra_check", "mismatch", "statement_check", "detail_unverified")):
            res["status"] = "verification_hold"
            res["message"] = "AI가 고른 사업이 서버 검증을 통과하지 못했습니다."
        elif diag["model_selected"]:
            res["status"] = "success"
            res["message"] = "상담 후보는 없지만 확인할 사업이 있습니다."
        else:
            res["status"] = "no_match"
            res["message"] = "적합한 근거가 있는 사업을 찾지 못했습니다(정상 0건)."
        return res, diag

    def _rej(self, diag: dict, why: str) -> None:
        diag["rejected"][why] = diag["rejected"].get(why, 0) + 1

    def _result(self, m: dict, p: dict, ctx: dict, det: dict) -> dict:
        rec = next(r for r in ctx["records"] if r["record"] == m["record"])
        return {"source": p["source"], "code": p["code"], "name": p["name"], "fetched_at": det.get("fetched_at") or ctx.get("fetched_at"),
                "record": m["record"], "visit_date": rec.get("date"), "evidence": m["evidence"], "reason": (m.get("reason") or "")[:200],
                "difference": "", "missing_facts": [str(x)[:120] for x in (m.get("missing_facts") or [])][:6],
                "questions": [str(x)[:120] for x in (m.get("missing_facts") or [])][:3], "target": "확인 필요",
                "apply_method": "확인 필요", "link": p.get("link") or "확인 필요", "conditions": [], "meal_days": None,
                "summary": p.get("summary") or "", "dept": p.get("dept") or p.get("org") or ""}

    def _condition_review(self, d: dict, ctx: dict, conds: list[dict], diag: dict) -> list[dict]:
        try:
            out = self.ai.chat_json(purpose="condition_review", model=self.settings.recommend_model,
                                    system="사업 상세 원문의 조건을 필수(required)/선택 묶음(any_of)/제외(exclusion)/예외(exception)로 나누고, 각 조건의 원문 인용(quote)과 확인할 사실(fact)을 고르세요. 판정은 하지 마세요.",
                                    payload={"target": d.get("target", "")[:1500], "criteria": d.get("criteria", "")[:1500]},
                                    schema_name="condition_review", schema=CONDITION_SCHEMA)
        except AIError:
            diag["condition_review_failed"] = diag.get("condition_review_failed", 0) + 1
            return conds
        diag["condition_reviews"] = diag.get("condition_reviews", 0) + 1
        extra = cond.apply_condition_review(out, d, ctx["profile"], ctx["ledger"])
        # model output can only ADD verified conditions; it never removes or flips server-unknown ones to met
        return conds + [e for e in extra if e["text"] not in {c["text"] for c in conds}]
