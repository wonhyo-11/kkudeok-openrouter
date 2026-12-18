"""7-2 — 09:00 → other elder → 16:00 continuity, required questions, deferrals, replies, tags, care record."""
from conftest import MockOpenRouter, MockPortal

EX = "어제 화장실에서 넘어질 뻔했고 손잡이가 없어서 불안하다고 하심. 최근 3일간 식사를 절반만 드심. 아드님이 해외출장으로 한 달간 방문이 어렵고 보일러도 고장 나서 집이 추웠음."


def care(env, H, vid, key="care-0001", total=None, **over):
    v = env.app.state.db.one("SELECT * FROM visits WHERE id=?", (vid,))
    from app.clock import parse_iso
    total = total if total is not None else int((parse_iso(v["ended_at"]) - parse_iso(v["started_at"])).total_seconds() // 60)
    body = {"idempotency_key": key, "minutes": {"physical": total, "cognitive_activity": 0, "cognitive_mgmt": 0, "emotional": 0, "household": 0},
            "statuses": {"body": "유지", "meal": "악화", "cognition": "유지", "excretion": "미확인"}, "special_note": "식사량 감소",
            "caregiver_signature_sha256": "a" * 64, "recipient_signature_sha256": None, "recipient_sign_skipped": True}
    body.update(over)
    return env.c.post(f"/api/app/visits/{vid}/care-record", headers=H, json=body)


def test_full_day_handover_continuity(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H = env.login()
    v1 = env.visit_id(H, "김순자", "09")
    v_lee = env.visit_id(H, "이영희")
    v2 = env.visit_id(H, "김순자", "16")
    # 16:00 cannot start before 09:00 finishes
    r = env.c.post(f"/api/app/visits/{v2}/start", headers=H, json={"method": "demo", "tag_uid": env.tag("cl-kim")})
    assert r.status_code == 409 and r.json()["error"] == "wrong_order"
    s = env.start(H, v1)
    assert s["handover"]["center_replies"] and s["handover"]["required_questions"][0]["qtype"] == "handrail"
    # duplicate start blocked
    r = env.c.post(f"/api/app/visits/{v1}/start", headers=H, json={"method": "demo", "tag_uid": env.tag("cl-kim")})
    assert r.json()["error"] == "already_started"
    # another elder's tag is rejected
    r = env.c.post(f"/api/app/visits/{v_lee}/start", headers=H, json={"method": "demo", "tag_uid": env.tag("cl-kim")})
    assert r.status_code == 409
    env.save_memo(H, v1, EX)
    w = env.welfare(H, v1)
    assert w["ai"]["status"] == "public_data_error"  # no key → no invented programs, rest still works
    keys = [n["need_key"] for n in w["today_needs"]]
    assert {"need:fall", "need:meal", "need:home", "need:care"} <= set(keys)
    assert w["checklist"]["first"]  # checklist still works without AI (02: family abroad)
    assert 2 in [i["no"] for i in w["checklist"]["first"]]
    # defer heating to next visit
    assert env.c.post(f"/api/app/visits/{v1}/deferrals", headers=H, json={"target_key": "need:home", "action": "defer"}).status_code == 200
    w = env.welfare(H, v1)
    assert next(n for n in w["today_needs"] if n["need_key"] == "need:home")["deferred"] is True
    # end blocked without required answer
    r = env.c.post(f"/api/app/visits/{v1}/end", headers=H, json={"method": "demo", "tag_uid": env.tag("cl-kim")})
    assert r.status_code == 409 and r.json()["error"] == "missing_required" and r.json()["missing"][0]["qtype"] == "handrail"
    # answer '확인 못함' (valid) without sharing → carried over
    rq = s["handover"]["required_questions"][0]
    env.c.put(f"/api/app/visits/{v1}/answers/{rq['rq_id']}", headers=H, json={"rq_version": 1, "answer": "확인 못함", "share_consent": False})
    # demo-started visit cannot end via nfc
    r = env.c.post(f"/api/app/visits/{v1}/end", headers=H, json={"method": "nfc", "tag_uid": env.tag("cl-kim")})
    assert r.json()["error"] == "method_mismatch"
    env.clock.advance(minutes=120)
    assert env.c.post(f"/api/app/visits/{v1}/end", headers=H, json={"method": "demo", "tag_uid": env.tag("cl-kim")}).status_code == 200
    # other elder in between does not consume 김순자 handover
    env.start(H, v_lee)
    env.clock.advance(minutes=60)
    env.finish(H, v_lee)
    # center replies before 16:00 with a new required question
    cc = env.center()
    cl = cc.get("/api/center/clients/cl-kim").json()
    r = cc.put("/api/center/clients/cl-kim/reply", json={"base_version": cl["reply"]["version"], "text": "보일러 수리 업체와 연락했어요. 오늘 난방을 확인해 주세요.",
                                                         "status": "saved", "required_questions": ["handrail", "heating"]})
    assert r.status_code == 200
    s2 = env.start(H, v2)
    ho = s2["handover"]
    assert ho["previous_notes"], "next-visit notes from 09:00 must appear"
    assert any(d["target_key"] == "need:home" for d in ho["deferred"])
    assert ho["center_replies"][0]["text"].startswith("보일러 수리")
    assert {q["qtype"] for q in ho["required_questions"]} == {"handrail", "heating"}  # handrail carried (확인 못함)
    assert {u["topic"] for u in ho["unresolved"]} >= {"fall", "meal", "home", "care"}
    # empty memo at 16:00 keeps unresolved needs
    env.save_memo(H, v2, "")
    w2 = env.welfare(H, v2)
    assert {"need:fall", "need:meal"} <= {n["need_key"] for n in w2["today_needs"]}
    home = next(n for n in w2["today_needs"] if n["need_key"] == "need:home")
    assert home["carried_from_deferral"] is True


def test_required_answers_sharing_followup_and_stale(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H = env.login()
    cc = env.center()
    cc.put("/api/center/clients/cl-lee/required-questions", json={"qtypes": ["lunchbox", "meal_amount"]})
    vid = env.visit_id(H, "이영희")
    s = env.start(H, vid)
    qs = {q["qtype"]: q for q in s["handover"]["required_questions"]}
    env.c.put(f"/api/app/visits/{vid}/answers/{qs['lunchbox']['rq_id']}", headers=H, json={"rq_version": 1, "answer": "미수령", "share_consent": True})
    env.c.put(f"/api/app/visits/{vid}/answers/{qs['meal_amount']['rq_id']}", headers=H, json={"rq_version": 1, "answer": "거의 못 드심", "share_consent": False})
    cases = cc.get("/api/center/cases?filter=pending").json()["items"]
    fu = [c for c in cases if c["ctype"] == "followup"]
    assert len(fu) == 1
    d = cc.get(f"/api/center/cases/{fu[0]['case_id']}").json()
    assert d["shared_answers"] == [{"question": "도시락을 받으셨나요?", "answer": "미수령"}]
    assert "거의 못 드심" not in str(d)  # unshared answer never reaches the center
    assert "거의 못 드심" not in str(cc.get("/api/center/clients/cl-lee").json())
    # center changes the question → old-version answer is stale and cannot change state
    cc.put("/api/center/clients/cl-lee/required-questions", json={"qtypes": ["lunchbox"]})
    r = env.c.put(f"/api/app/visits/{vid}/answers/{qs['meal_amount']['rq_id']}", headers=H, json={"rq_version": 1, "answer": "대부분 드심", "share_consent": True})
    assert r.json()["stale"] is True


def test_reply_version_conflict_and_draft_not_delivered(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    a, b = env.center(), env.center()
    v = a.get("/api/center/clients/cl-park").json()["reply"]
    base = v["version"] if v else 0
    assert a.put("/api/center/clients/cl-park/reply", json={"base_version": base, "text": "임시", "status": "draft"}).status_code == 200
    r = b.put("/api/center/clients/cl-park/reply", json={"base_version": base, "text": "다른 담당자", "status": "saved"})
    assert r.status_code == 409 and r.json()["error"] == "version_conflict"
    H = env.login()
    vid = env.visit_id(H, "박정숙")
    assert env.start(H, vid)["handover"]["center_replies"] == []  # drafts are not delivered


def test_care_record_minutes_signatures_idempotency(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H = env.login()
    vid = env.visit_id(H, "박정숙")
    env.start(H, vid)
    env.clock.advance(minutes=60)
    env.finish(H, vid)
    r = care(env, H, vid, total=45)
    assert r.status_code == 422 and r.json()["error"] == "minutes_mismatch" and r.json()["message"] == "15분 더 입력하세요."
    r = care(env, H, vid, recipient_signature_sha256="a" * 64, recipient_sign_skipped=False)
    assert r.status_code == 422  # recipient signature must differ from caregiver's
    r = care(env, H, vid, caregiver_signature_sha256="")
    assert r.json()["error"] == "signature_required"
    assert care(env, H, vid).json() == {"ok": True, "duplicate": False, "total_minutes": 60}
    assert care(env, H, vid).json()["duplicate"] is True  # exact retry applied once
    assert care(env, H, vid, key="care-0001", special_note="다름").status_code == 409
    assert env.app.state.db.one("SELECT COUNT(*) n FROM care_records")["n"] == 1


def test_late_ai_response_never_overrides_user_edit(env_factory):
    import threading
    ai = MockOpenRouter()
    gate = threading.Event()

    def slow(payload):
        gate.wait(5)
        return {"topics": [{"topic": "meal", "status": "worse", "record": 0, "evidence": "식사를 절반만 드심", "subject": "self", "factuality": "actual"}],
                "summary": "AI 요약", "followup_questions": [], "next_visit_notes": [], "special_note": "AI"}
    ai.memo_fn = slow
    env = env_factory(ai=ai, portal=MockPortal())
    H = env.login()
    vid = env.visit_id(H, "박정숙")
    env.start(H, vid)
    r = env.c.post(f"/api/app/visits/{vid}/memo", headers=H, json={"base_version": 0, "text": "최근 3일간 식사를 절반만 드심."})
    a = env.c.get(f"/api/app/visits/{vid}/analysis", headers=H).json()
    assert a["status"] == "running" and a["source"] == "local_rules"
    r = env.c.put(f"/api/app/visits/{vid}/topics", headers=H, json={"memo_version": 1, "override_version": 0, "topics": [{"topic": "meal", "status": "better"}]})
    assert r.status_code == 200
    gate.set()
    env.svc.jobs.drain()
    a = env.c.get(f"/api/app/visits/{vid}/analysis", headers=H).json()
    meal = next(t for t in a["topics"] if t["topic"] == "meal")
    assert meal["status"] == "better" and a["summary"] != "AI 요약"
    # stale override_version → conflict
    r = env.c.put(f"/api/app/visits/{vid}/topics", headers=H, json={"memo_version": 1, "override_version": 0, "topics": [{"topic": "meal", "status": "worse"}]})
    assert r.status_code == 409


def test_memo_versions_and_conflict(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H = env.login()
    vid = env.visit_id(H, "박정숙")
    env.start(H, vid)
    assert env.save_memo(H, vid, "첫 기록", base=0)["memo_version"] == 1
    assert env.save_memo(H, vid, "첫 기록", base=0)["memo_version"] == 1  # identical re-save merges
    assert env.save_memo(H, vid, "두 번째", base=1)["memo_version"] == 2
    r = env.c.post(f"/api/app/visits/{vid}/memo", headers=H, json={"base_version": 1, "text": "옛 버전에서 수정"})
    assert r.status_code == 409
    rows = env.app.state.db.all("SELECT version, text FROM memos WHERE visit_id=? ORDER BY version", (vid,))
    assert [r["text"] for r in rows] == ["첫 기록", "두 번째"]  # originals preserved


def test_renew_d58_and_field_status_blocking(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H = env.login()
    vid = env.visit_id(H, "최복남")
    env.start(H, vid)
    w = env.welfare(H, vid)
    renew = w["today_needs"][0]
    assert renew["need_key"] == "need:renew" and renew["renew"]["d_day"] == 58 and renew["blocked"] is None
    env.c.put(f"/api/app/visits/{vid}/field-status", headers=H, json={"target_key": "need:renew", "answer": "갱신 진행 중"})
    w = env.welfare(H, vid)
    assert w["today_needs"][0]["blocked"]["code"] == "ledger_conflict"
    led = env.app.state.db.one("SELECT renew_status FROM ledger WHERE client_id='cl-choi' AND category='renew'")
    assert led["renew_status"] == "not_started"  # field answer never edits the ledger


def test_nfc_test_tag_registration(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H = env.login()
    r = env.c.post("/api/app/tags/register", headers=H, json={"uid": "04a1b2c3d4", "client_id": "cl-park"})
    assert r.status_code == 200 and "공단 인증 아님" in r.json()["label"]
    assert env.c.post("/api/app/tags/register", headers=H, json={"uid": "04A1B2C3D4", "client_id": "cl-lee"}).status_code == 409
    vid = env.visit_id(H, "박정숙")
    assert env.c.post(f"/api/app/visits/{vid}/start", headers=H, json={"method": "nfc", "tag_uid": "DEADBEEF"}).json()["error"] == "tag_unknown"
    assert env.c.post(f"/api/app/visits/{vid}/start", headers=H, json={"method": "nfc", "tag_uid": "04A1B2C3D4"}).status_code == 200
