"""7-1 ①② — keyword-free discovery through the product's real save → compare path (only external HTTP is mocked)."""
from conftest import MockOpenRouter, MockPortal, find_quote, matcher, prog

MEMO = "도시락은 월·수·금에 오는데 토요일과 일요일에는 점심을 거르세요."
SGG = "서대문구"


def weekend_catalog(code="L-WKND", name="주말 어르신 대체식 지원", summary="주말(토·일) 점심을 거르는 어르신께 대체식 배달"):
    local = [
        prog("L-REST", "어르신 일반 식당 이용 안내", "평일 경로식당 위치 안내", sigungu=SGG, target="서대문구 거주 어르신"),   # page 1, general restaurant
        prog("L-BUSAN", "부산 어르신 식사 지원", "주말 식사", sido="부산광역시"),                                    # other region
        prog("L-KIDS", "아동 주말 급식 지원", "주말 결식 아동 급식", life="아동", sigungu=SGG),                     # age mismatch
        prog("L-MAPO", "마포 어르신 주말 식사", "주말 식사 지원", sigungu="마포구"),                                  # other district
        prog("L-USED", "서대문 어르신 도시락(이용 중)", "평일 도시락 배달", sigungu=SGG),                            # already in use (ledger)
        prog("L-OLD", "종료된 주말 급식", "주말 급식", sigungu=SGG, end="20251231"),                                 # expired
        prog("L-HEALTH", "어르신 건강 체조 교실", "주 2회 건강 체조", sigungu=SGG),
        prog(code, name, summary, sigungu=SGG,                                                                        # LAST page
             target="서대문구에 거주하는 만 65세 이상 홀로 사는 어르신", benefit="주 7회 점심 대체식 도시락 배달"),
    ]
    central = [prog("C-PENSION", "기초연금", "만 65세 이상 소득 하위 70% 어르신 연금", source="central", sido="", life="노년"),
               prog("C-EDU", "평생교육 바우처", "성인 학습자 교육비", source="central", sido="", life="청년·중장년")]
    return MockPortal(central=central, local={"서울특별시": local})


def weekend_rule(row, records):
    if "주말" in row["name"] + row["summary"] or "토·일" in row["summary"]:
        rec = find_quote(records, "토요일과 일요일에는 점심을 거르세요")
        if rec is not None:
            return rec, "토요일과 일요일에는 점심을 거르세요", "주말 점심 공백을 보완할 수 있는 사업", []
    return None


def prepare(env, H):
    db = env.app.state.db
    db.execute("INSERT INTO ledger(id,client_id,program_code,program_name,source,category,status,days_json,origin,updated_at) "
               "VALUES('lg-used','cl-lee','L-USED','서대문 어르신 도시락(이용 중)','local','meal','providing','[\"mon\",\"wed\",\"fri\"]','manual','2026-12-01')")
    db.execute("DELETE FROM ledger WHERE client_id='cl-lee' AND id!='lg-used'")
    vid = env.visit_id(H, "이영희")
    # finish the 09:00 visit first so ordering rules don't interfere (other client)
    env.start(H, vid)
    return vid


def test_keyword_free_weekend_meal_discovery_and_center_link(env_factory):
    ai = MockOpenRouter()
    ai.recommend_fn = matcher(weekend_rule)
    env = env_factory(portal=weekend_catalog(), ai=ai, batch_size=3)
    H = env.login()
    vid = prepare(env, H)
    saved = env.save_memo(H, vid, MEMO)  # the ONLY user action: 저장하고 정리
    assert saved["recommend"]["job_id"]
    w = env.welfare(H, vid)
    ai_res = w["ai"]
    assert ai_res["status"] == "success", ai_res
    codes = [c["code"] for c in ai_res["candidates"]]
    assert codes == ["L-WKND"]
    cand = ai_res["candidates"][0]
    assert cand["name"] == "주말 어르신 대체식 지원" and cand["source"] == "local"
    assert cand["evidence"] == "토요일과 일요일에는 점심을 거르세요" and cand["record"] == 0
    md = cand["meal_days"]
    assert md["existing"] == ["mon", "wed", "fri"] and md["needed"] == ["sat", "sun"]
    assert md["overlap"] == ["mon", "wed", "fri"] and md["fillable"] == ["sat", "sun"] and md["confirmed"] is False
    # every pre-filtered program was sent to the model; excluded ones were not; last page included
    diag = env.c.get(f"/api/app/diagnostics/{ai_res['job_id']}", headers=H).json()["diagnostics"]
    sent = ai.sent_codes()
    assert diag["sent_equals_review"] is True and diag["sent_unique"] == diag["review_unique"] == len(sent)
    assert ("local", "L-WKND") in sent and ("local", "L-REST") in sent and ("central", "C-PENSION") in sent
    for ex in ("L-BUSAN", "L-KIDS", "L-MAPO", "L-USED", "L-OLD"):
        assert ("local", ex) not in sent
    assert diag["prefilter_excluded"] == {"other_region": 1, "age_mismatch": 2, "other_district": 1, "active_same": 1, "expired": 1}
    assert len(diag["batches"]) >= 2 and all(b["ok"] for b in diag["batches"])
    # the memo never contained a program name/code, and no direct search was called
    assert all("L-WKND" not in r["payload"]["records"][0]["text"] for r in ai.program_requests())
    # all public list pages were read (pagination to the last page)
    pages = {(c["kind"], c["page"]) for c in env.portal.calls if not c["detail"]}
    assert ("local", "3") in pages and ("central", "1") in pages
    # service key is sent once-encoded (no double encoding)
    assert "serviceKey=TEST%2BKEY%3D%3D" in env.portal.calls[0]["raw_query"]
    # → inquiry carries the same code + name → center sees them
    r = env.c.post("/api/app/inquiries", headers=H, json={"idempotency_key": "inq-weekend-0001", "visit_id": vid, "share_consent": True,
                                                           "items": [{"kind": "program", "code": cand["code"], "name": cand["name"], "source": cand["source"]}],
                                                           "reason": "주말 점심 공백 상담"})
    assert r.status_code == 200 and r.json()["receipt_label"] == "센터 접수 완료 · 기관 미제출"
    cc = env.center()
    d = cc.get(f"/api/center/cases/{r.json()['case_id']}").json()
    assert d["items"][0]["code"] == "L-WKND" and d["items"][0]["name"] == "주말 어르신 대체식 지원"
    assert d["programs"][0]["target"].startswith("서대문구에 거주")
    assert "토요일과 일요일" not in str(d)  # memo text was not auto-attached


def test_renamed_code_and_name_flow_through(env_factory):
    ai = MockOpenRouter()
    ai.recommend_fn = matcher(weekend_rule)
    env = env_factory(portal=weekend_catalog(code="LCL-9931", name="토일 어르신 끼니 지원(서대문)", summary="주말 점심 끼니 공백 어르신 대상"), ai=ai)
    H = env.login()
    vid = prepare(env, H)
    env.save_memo(H, vid, MEMO)
    ai_res = env.welfare(H, vid)["ai"]
    assert [(c["code"], c["name"]) for c in ai_res["candidates"]] == [("LCL-9931", "토일 어르신 끼니 지원(서대문)")]
    assert ("local", "LCL-9931") in ai.sent_codes()
    r = env.c.post("/api/app/inquiries", headers=H, json={"idempotency_key": "inq-renamed-001", "visit_id": vid, "share_consent": True,
                                                           "items": [{"kind": "program", "code": "LCL-9931", "name": "토일 어르신 끼니 지원(서대문)", "source": "local"}]})
    d = env.center().get(f"/api/center/cases/{r.json()['case_id']}").json()
    assert (d["items"][0]["code"], d["items"][0]["name"]) == ("LCL-9931", "토일 어르신 끼니 지원(서대문)")


def test_unlisted_new_program_on_last_page_reaches_model_and_inquiry(env_factory):
    portal = weekend_catalog()
    portal.local["서울특별시"].append(prog("L-NIGHT", "야간 안심 전화 서비스", "홀로 지내는 어르신께 밤 시간 안부 전화", sigungu=SGG,
                                          target="서대문구에 거주하는 만 65세 이상 홀로 사는 어르신"))
    ai = MockOpenRouter()

    def rule(row, records):
        if "밤" in row["summary"]:
            rec = find_quote(records, "밤에 혼자 계시면 무섭다고 하셔서")
            if rec is not None:
                return rec, "밤에 혼자 계시면 무섭다고 하셔서", "밤 시간 불안에 안부 전화가 도움", []
        return None
    ai.recommend_fn = matcher(rule)
    env = env_factory(portal=portal, ai=ai)
    H = env.login()
    vid = prepare(env, H)
    env.save_memo(H, vid, "밤에 혼자 계시면 무섭다고 하셔서 마음이 쓰임.")
    from app.checklist41 import ITEMS
    from app.services import HELP_ITEMS
    assert all("야간 안심" not in t for _, t, _, _ in ITEMS) and "야간 안심 전화 서비스" not in HELP_ITEMS
    assert ("local", "L-NIGHT") in ai.sent_codes()
    ai_res = env.welfare(H, vid)["ai"]
    assert [c["code"] for c in ai_res["candidates"]] == ["L-NIGHT"]
    r = env.c.post("/api/app/inquiries", headers=H, json={"idempotency_key": "inq-night-0001", "visit_id": vid, "share_consent": True,
                                                           "items": [{"kind": "program", "code": "L-NIGHT", "name": "야간 안심 전화 서비스", "source": "local"}]})
    assert r.status_code == 200


def _ab_portal():
    local = [prog("L-A", "주말 대체식 A", "주말 점심 대체식", sigungu=SGG, target="서대문구에 거주하는 만 65세 이상 홀로 사는 어르신", benefit="주 7회 도시락"),
             prog("L-B", "주말 반찬 B", "주말 밑반찬 배달", sigungu=SGG, target="서대문구에 거주하는 만 65세 이상 홀로 사는 어르신", benefit="토·일 반찬 배달")]
    return MockPortal(central=[], local={"서울특별시": local})


def test_model_response_decides_candidates_A_B_empty(env_factory):
    results = []
    for pick in ("L-A", "L-B", None):
        ai = MockOpenRouter()
        ai.memo_fn = lambda p: {"topics": [], "summary": "고정 요약", "followup_questions": [], "next_visit_notes": [], "special_note": ""}

        def rule(row, records, pick=pick):
            if pick and row["code"] == pick:
                return find_quote(records, "토요일과 일요일에는"), "토요일과 일요일에는 점심을 거르세요", "주말 공백", []
            return None
        ai.recommend_fn = matcher(rule)
        env = env_factory(portal=_ab_portal(), ai=ai)  # fresh app = isolated cache
        H = env.login()
        vid = prepare(env, H)
        env.save_memo(H, vid, MEMO)
        a = env.c.get(f"/api/app/visits/{vid}/analysis", headers=H).json()
        assert a["summary"] == "고정 요약"  # memo-analysis response identical across runs
        w = env.welfare(H, vid)["ai"]
        results.append(([c["code"] for c in w["candidates"]], w["status"]))
        assert ai.program_requests(), "recommend model must actually be called"
    assert results == [(["L-A"], "success"), (["L-B"], "success"), ([], "no_match")]


def test_adversarial_model_outputs_never_become_candidates(env_factory):
    local = [
        prog("P-MED", "어르신 당뇨 의료비 지원", "당뇨 치료 의료비", sigungu=SGG, target="서대문구 거주 65세 이상"),
        prog("P-HEAT", "어르신 난방비 지원", "겨울 난방 연료비", sigungu=SGG, target="서대문구 거주 65세 이상"),
        prog("P-DUP", "반찬 배달 지원", "밑반찬 배달", sigungu=SGG, target="서대문구 거주 65세 이상"),
        prog("P-RES", "어르신 말벗 안부", "말벗 안부 전화", sigungu=SGG, target="서대문구에 6개월 이상 계속 거주한 만 65세 이상 어르신"),
        prog("P-NODET", "말벗 친구 만들기", "정서 지원 말벗", sigungu=SGG, target="서대문구 거주 65세 이상"),
    ]
    portal = MockPortal(local={"서울특별시": local})
    portal.missing_detail.add("P-NODET")
    ai = MockOpenRouter()

    def fn(payload):
        rec = payload["records"]
        today = 0
        past = find_quote(rec, "보일러가 고장 나서")
        m = lambda code, name, r, ev: {"source": "local", "code": code, "name": name, "record": r, "evidence": ev, "reason": "x", "missing_facts": []}  # noqa
        names = {p["code"]: p["name"] for p in payload["programs"]}
        out = [m("FAKE-1", "가짜 사업", today, "혼자 계시면 적적하다고 하심")]
        if "P-RES" in names:
            out += [m("P-RES", "엉뚱한 이름", today, "혼자 계시면 적적하다고 하심"), m("P-RES", names["P-RES"], today, "혼자 계시면 적적하다고 하심")]
        if "P-NODET" in names:
            out += [m("P-NODET", names["P-NODET"], today, "존재하지 않는 인용문입니다"), m("P-NODET", names["P-NODET"], today, "혼자 계시면 적적하다고 하심")]
        if "P-MED" in names:
            out.append(m("P-MED", names["P-MED"], today, "아드님이 당뇨로 병원 진료를 자주 받으심"))
        if "P-HEAT" in names and past is not None:
            out.append(m("P-HEAT", names["P-HEAT"], past, "보일러가 고장 나서 집이 추웠음"))
        if "P-DUP" in names:
            out.append(m("P-DUP", names["P-DUP"], today, "반찬이 부족하다고 하심"))
        return {"matches": out}
    ai.recommend_fn = fn
    env = env_factory(portal=portal, ai=ai, batch_size=10)
    db = env.app.state.db
    db.execute("DELETE FROM ledger WHERE client_id='cl-lee'")
    db.execute("INSERT INTO ledger(id,client_id,program_code,program_name,source,category,status,days_json,origin,updated_at) "
               "VALUES('lg-dup','cl-lee',NULL,'반찬 배달 지원','local','meal','providing','[\"tue\"]','manual','2026-12-01')")
    db.execute("INSERT INTO visits(id,client_id,caregiver_id,date,sched_start,sched_end,status,seeded_history) VALUES('vh-heat','cl-lee','cg-1','2026-12-16','09:00','10:00','recorded',1)")
    db.execute("INSERT INTO memos(visit_id,version,text,content_hash,created_at) VALUES('vh-heat',1,'보일러가 고장 나서 집이 추웠음.','h','2026-12-16T10:00:00+09:00')")
    H = env.login()
    vid = env.visit_id(H, "이영희")
    env.start(H, vid)
    env.save_memo(H, vid, "아드님이 당뇨로 병원 진료를 자주 받으심. 보일러는 어제 수리 완료됨. 혼자 계시면 적적하다고 하심. 반찬이 부족하다고 하심.")
    w = env.welfare(H, vid)["ai"]
    assert w["candidates"] == []
    assert [x["code"] for x in w["extra_check"]] == ["P-RES"]  # residence period unknown → hold, not candidate
    assert any("거주" in q for q in w["extra_check"][0]["questions"])
    assert [x["code"] for x in w["detail_unverified"]] == ["P-NODET"]
    diag = env.c.get(f"/api/app/diagnostics/{w['job_id']}", headers=H).json()["diagnostics"]
    for why in ("code_unknown", "name_mismatch", "quote_invalid", "context_other_person", "resolved_need", "duplicate_active"):
        assert diag["rejected"].get(why, 0) >= 1, (why, diag["rejected"])


def _cond_portal():
    t = "서대문구에 거주하는 만 65세 이상 어르신"
    local = [
        prog("X1", "어르신 말벗 X1", "말벗 안부", sigungu=SGG, target=t, criteria="기초생활수급자"),                          # A and B(unknown)
        prog("X2", "어르신 말벗 X2", "말벗 안부", sigungu=SGG, target=t, criteria="기초생활수급자 또는 홀로 사는 어르신"),     # A or B(met)
        prog("X3", "어르신 말벗 X3", "말벗 안부", sigungu=SGG, target=t, criteria="장기요양 등급을 받은 자는 제외"),          # explicit exclusion
    ]
    return MockPortal(local={"서울특별시": local})


def _pick_all(row, records):
    rec = find_quote(records, "혼자 계시면 적적하다고 하심")
    return (rec, "혼자 계시면 적적하다고 하심", "정서 지원", []) if rec is not None else None


def test_condition_combinations(env_factory):
    ai = MockOpenRouter()
    ai.recommend_fn = matcher(_pick_all)
    env = env_factory(portal=_cond_portal(), ai=ai)
    H = env.login()
    vid = prepare(env, H)
    env.save_memo(H, vid, "혼자 계시면 적적하다고 하심.")
    w = env.welfare(H, vid)["ai"]
    assert [x["code"] for x in w["extra_check"]] == ["X1"]
    assert [x["code"] for x in w["candidates"]] == ["X2"]
    assert [x["code"] for x in w["mismatch"]] == ["X3"]
    x2 = w["candidates"][0]
    assert any(c["kind"] == "any_of" and c["verdict"] == "met" for c in x2["conditions"])


def test_found_but_all_fail_conditions_gives_zero_candidates(env_factory):
    local = [prog("F1", "어르신 말벗 F1", "말벗", sigungu=SGG, target="만 90세 이상 어르신"),
             prog("F2", "어르신 말벗 F2", "말벗", sigungu="", dept="서대문구 복지과", target="마포구에 거주하는 어르신")]
    ai = MockOpenRouter()
    ai.recommend_fn = matcher(_pick_all)
    env = env_factory(portal=MockPortal(local={"서울특별시": local}), ai=ai)
    H = env.login()
    vid = prepare(env, H)
    env.save_memo(H, vid, "혼자 계시면 적적하다고 하심.")
    w = env.welfare(H, vid)["ai"]
    assert w["counts"]["model_selected"] == 2 and w["candidates"] == [] and len(w["mismatch"]) == 2


def test_middle_batch_failure_is_partial_not_success(env_factory):
    ai = MockOpenRouter()
    ai.recommend_fn = matcher(weekend_rule)
    ai.fail_batch_index = {1}  # a middle batch
    env = env_factory(portal=weekend_catalog(), ai=ai, batch_size=1)
    H = env.login()
    vid = prepare(env, H)
    env.save_memo(H, vid, MEMO)
    w = env.welfare(H, vid)["ai"]
    assert w["status"] == "partial"
    diag = env.c.get(f"/api/app/diagnostics/{w['job_id']}", headers=H).json()["diagnostics"]
    assert [b["ok"] for b in diag["batches"]].count(False) == 1 and len(diag["batches"]) >= 3
    assert diag["sent_equals_review"] is True  # every batch was attempted


def test_memo_only_success_is_not_reported_as_ai_comparison(env_factory):
    ai = MockOpenRouter()
    ai.models.pop("anthropic/claude-sonnet-5.5")  # recommend model unavailable, memo model fine
    env = env_factory(portal=weekend_catalog(), ai=ai)
    H = env.login()
    vid = prepare(env, H)
    env.save_memo(H, vid, MEMO)
    w = env.welfare(H, vid)["ai"]
    assert w["status"] == "model_unavailable" and "KKUDEOK_RECOMMEND_MODEL" in w["message"]
    assert w["status_label"] != "AI 사업 비교 완료"
    assert not ai.program_requests()
