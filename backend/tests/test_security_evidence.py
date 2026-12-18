"""4-1 / 3-3 / 7-2 — access control, CSRF, lockout, session expiry, evidence bundle lifecycle (fake clock)."""
import hashlib
import json
import os
from datetime import timedelta

from conftest import PW

MARK = os.urandom(8).hex().encode()  # unique bytes to prove evidence never lands on disk


def form_bytes(env, vid, help_item="도시락 지원", reason="주말 끼니 공백", content_version=1, program=None, signed_minutes_ago=5, **over):
    """The electronic form exactly as the app writes it (AppViewModel.writeForm), filled from the server-held originals."""
    db = env.app.state.db
    v = db.one("SELECT * FROM visits WHERE id=?", (vid,))
    cl = db.one("SELECT * FROM clients WHERE id=?", (v["client_id"],))
    f = {"type": "센터에 신청 도움 요청 · 기관 미제출", "applicant_client_no": cl["client_no"], "applicant_name": cl["name"],
         "applicant_age": cl["age"], "visit_date": v["date"], "help_item": help_item, "program_code": (program or {}).get("code", ""),
         "program_name": (program or {}).get("name", ""), "reason": reason, "content_version": content_version,
         "signed_at": (env.clock.now() - timedelta(minutes=signed_minutes_ago)).isoformat(), "marker": MARK.decode()}
    f.update(over)
    return json.dumps(f, ensure_ascii=False).encode()


def parts(env, vid, content_version=1, **form_kw):
    video = b"\x00\x00\x00\x18ftypmp42" + b"VIDEO" + MARK + os.urandom(256)
    audio = b"\x00\x00\x00\x18ftypM4A " + b"AUDIO" + MARK + os.urandom(128)
    sig = b"\x89PNG\r\n\x1a\n" + MARK + os.urandom(64)
    form = form_bytes(env, vid, content_version=content_version, **form_kw)
    return {"consent_video": (video, "video/mp4"), "explanation_audio": (audio, "audio/mp4"), "signature": (sig, "image/png"),
            "form": (form, "application/json")}


def app_body(env, vid, data, key="app-key-0001", **over):
    from app.applications import content_hash_of
    now = env.clock.now()
    t = lambda m: (now - timedelta(minutes=m)).isoformat()  # noqa
    b = {"idempotency_key": key, "visit_id": vid, "help_item": "도시락 지원", "program": None, "reason": "주말 끼니 공백",
         "content_version": 1,
         "consents": {"record_elder_at": t(10), "record_caregiver_at": t(10), "video_elder_at": t(8), "video_caregiver_at": t(8),
                      "intent": "agree", "intent_at": t(6), "signed_at": t(5), "share_consent_at": t(1),
                      "share_scope": ["explanation_audio", "consent_video", "form", "signature"]},
         "recording": {"started_at": t(7), "ended_at": t(5), "weak_signal": False, "tts_mode": "device_tts", "camera_mode": "single", "demo_mock": False},
         "parts": [{"kind": k, "sha256": hashlib.sha256(v).hexdigest(), "size": len(v), "mime": m} for k, (v, m) in data.items()]}
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(b.get(k), dict):
            b[k] = {**b[k], **v}
        else:
            b[k] = v
    if "content_hash" not in over:
        b["content_hash"] = content_hash_of(b["help_item"], b["program"], b["reason"], b["content_version"])
    return b


def upload(env, H, cid, data, kinds=None):
    out = None
    for k in kinds or data:
        out = env.c.put(f"/api/app/applications/{cid}/parts/{k}", headers={**H, "Content-Type": "application/octet-stream"}, content=data[k][0])
        assert out.status_code == 200, out.text
    return out.json()


def started(env, client="박정숙"):
    H = env.login()
    vid = env.visit_id(H, client)
    env.start(H, vid)
    env.app.state.db.execute("DELETE FROM ledger WHERE client_id='cl-park'")  # no active meal service for this test
    return H, vid


def test_access_control(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    assert env.c.get("/api/app/today").status_code == 401
    H = env.login()
    H2 = env.login("caregiver2")
    vid = env.visit_id(H, "박정숙")
    assert env.c.get(f"/api/app/visits/{vid}", headers=H2).status_code == 404  # not assigned
    assert env.c.post(f"/api/app/visits/{vid}/start", headers=H2, json={"method": "demo", "tag_uid": env.tag("cl-park")}).status_code == 404
    # caregiver cannot use center API; center cannot use app API
    assert env.c.get("/api/center/cases", headers=H).status_code == 401
    r = env.c.post("/api/auth/login", json={"username": "center1", "password": PW})
    assert r.status_code == 403
    r = env.c.post("/api/center/login", json={"username": "caregiver1", "password": PW})
    assert r.status_code == 403
    cc = env.center()
    assert cc.get("/api/app/today").status_code == 401
    # other center cannot see this center's clients/cases
    c2 = env.center("center2")
    assert c2.get("/api/center/clients/cl-park").status_code == 404
    env.start(H, vid)
    r = env.c.post("/api/app/inquiries", headers=H, json={"idempotency_key": "inq-acl-00001", "visit_id": vid, "share_consent": True,
                                                           "items": [{"kind": "help", "name": "도시락 지원"}]})
    cid = r.json()["case_id"]
    assert c2.get(f"/api/center/cases/{cid}").status_code == 404
    assert c2.get(f"/api/center/cases/{cid}/attachments/consent_video").status_code == 404
    assert cc.get(f"/api/center/cases/{cid}").status_code == 200
    # CSRF: missing token on a state-changing request is refused
    raw = cc.headers.pop("X-CSRF-Token")
    assert cc.post(f"/api/center/cases/{cid}/review", json={"action": "start_review"}).json()["error"] == "csrf"
    cc.headers["X-CSRF-Token"] = raw
    assert cc.post(f"/api/center/cases/{cid}/review", json={"action": "start_review"}, headers={"Origin": "http://evil.example"}).json()["error"] == "csrf"
    assert cc.post(f"/api/center/cases/{cid}/review", json={"action": "start_review"}).status_code == 200
    # logout invalidates
    cc.post("/api/center/logout")
    assert cc.get("/api/center/cases").status_code == 401


def test_lockout_and_session_expiry(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    for _ in range(5):
        assert env.c.post("/api/auth/login", json={"username": "caregiver1", "password": "wrong"}).status_code == 401
    assert env.c.post("/api/auth/login", json={"username": "caregiver1", "password": PW}).status_code == 423
    env.clock.advance(minutes=6)
    H = env.login()
    assert env.c.get("/api/app/today", headers=H).status_code == 200
    env.clock.advance(minutes=181)
    r = env.c.get("/api/app/today", headers=H)
    assert r.status_code == 401 and r.json()["error"] == "session_expired"


def test_no_hardcoded_passwords(tmp_path):
    from datetime import date
    from app.db import DB
    from app.seed import seed_base
    a = seed_base(DB(tmp_path / "a.db"), date(2026, 12, 18), tmp_path / "a.txt")
    b = seed_base(DB(tmp_path / "b.db"), date(2026, 12, 18), tmp_path / "b.txt")
    assert set(a) == set(b) and all(a[k] != b[k] and len(a[k]) >= 12 for k in a)  # random per installation
    assert all(v in (tmp_path / "a.txt").read_text(encoding="utf-8") for v in a.values())


def test_inquiry_requires_share_consent_and_is_idempotent(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H, vid = started(env)
    body = {"idempotency_key": "inq-idem-00001", "visit_id": vid, "items": [{"kind": "help", "name": "도시락 지원"}], "reason": "주말 끼니"}
    assert env.c.post("/api/app/inquiries", headers=H, json=body).json()["error"] == "share_consent_required"
    body["share_consent"] = True
    a = env.c.post("/api/app/inquiries", headers=H, json=body).json()
    b = env.c.post("/api/app/inquiries", headers=H, json=body).json()
    assert a["case_id"] == b["case_id"] and b["duplicate"] is True
    assert env.c.post("/api/app/inquiries", headers=H, json={**body, "reason": "다른 내용"}).status_code == 409
    assert env.c.get("/api/app/submissions/by-key/inq-idem-00001", headers=H).json()["case_id"] == a["case_id"]
    assert env.app.state.db.one("SELECT COUNT(*) n FROM cases WHERE ctype='inquiry'")["n"] == 1


def test_application_bundle_lifecycle_and_expiry(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H, vid = started(env)
    data = parts(env, vid)
    r = env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, data))
    assert r.status_code == 200, r.text
    cid = r.json()["case_id"]
    cc = env.center()
    upload(env, H, cid, data, ["consent_video", "explanation_audio"])
    # partial bundle is not reviewable/visible
    assert cid not in [c["case_id"] for c in cc.get("/api/center/cases?filter=pending").json()["items"]]
    assert cc.get(f"/api/center/cases/{cid}").status_code == 404
    # retry after a dropped response: same key + same content returns the same case and what is missing
    again = env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, data)).json()
    assert again["case_id"] == cid and set(again["missing"]) == {"signature", "form"}
    res = upload(env, H, cid, data, ["signature", "form"])
    assert res["status"] == "pending" and res["receipt_label"] == "센터 접수 완료 · 기관 미제출"
    d = cc.get(f"/api/center/cases/{cid}").json()
    assert {a["kind"] for a in d["attachments"]} == {"consent_video", "explanation_audio", "signature", "form"}
    assert d["form"]["content_version"] == 1 and 0 < d["remaining_seconds"] <= 1800
    v = cc.get(f"/api/center/cases/{cid}/attachments/consent_video")
    assert v.status_code == 200 and v.content == data["consent_video"][0] and "no-store" in v.headers["cache-control"]
    # ciphertext in memory is not the plaintext; DB file never contains evidence bytes
    store = env.app.state.evidence
    assert MARK not in store.raw_ciphertext_for_test(cid, "consent_video")
    for f in env.tmp.glob("t.db*"):
        assert MARK not in f.read_bytes()
    assert len(store.nonces_seen) == 4
    # viewing does not extend lifetime: 29 min ok, 30 min gone
    env.clock.advance(minutes=29)
    assert cc.get(f"/api/center/cases/{cid}/attachments/signature").status_code == 200
    env.clock.advance(minutes=1, seconds=1)
    assert cc.get(f"/api/center/cases/{cid}/attachments/signature").status_code == 410
    env.app.state.sweep_once()
    d = cc.get(f"/api/center/cases/{cid}").json()
    assert d["evidence_state"] == "expired" and d["status"] == "reconfirm_needed" and d["attachments"] == []
    # cannot confirm without the elder's direct reconfirmation record
    assert cc.post(f"/api/center/cases/{cid}/review", json={"action": "start_review"}).json()["error"] == "hold_required"
    cc.post(f"/api/center/cases/{cid}/review", json={"action": "record_direct_reconfirm", "note": "본인에게 전화로 신청 의사를 다시 확인함"})
    assert cc.post(f"/api/center/cases/{cid}/review", json={"action": "start_review"}).status_code == 200
    assert cc.post(f"/api/center/cases/{cid}/review", json={"action": "confirm"}).status_code == 200


def test_application_refusals(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H, vid = started(env)
    data = parts(env, vid)
    post = lambda **o: env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, data, **o))  # noqa
    assert post(recording={"weak_signal": True}).json()["error"] == "weak_signal"
    assert post(consents={"share_consent_at": None}).json()["error"] == "share_consent_required"
    assert post(consents={"intent": "hold"}).json()["error"] == "intent_not_agree"
    assert post(recording={"demo_mock": True}).json()["error"] == "demo_mock"
    now = env.clock.now()
    assert post(consents={"signed_at": (now - timedelta(minutes=9)).isoformat()}).json()["error"] == "consent_order"
    assert post(recording={"started_at": (now - timedelta(minutes=9)).isoformat(), "ended_at": (now - timedelta(minutes=5)).isoformat()},
                consents={"video_elder_at": (now - timedelta(minutes=9, seconds=30)).isoformat(),
                          "video_caregiver_at": (now - timedelta(minutes=9, seconds=30)).isoformat()}).json()["error"] == "recording_too_long"
    r = post(key="app-key-hash-1")
    cid = r.json()["case_id"]
    bad = env.c.put(f"/api/app/applications/{cid}/parts/signature", headers={**H, "Content-Type": "application/octet-stream"}, content=b"\x89PNG\r\n\x1a\nXX")
    assert bad.json()["error"] == "hash_mismatch"
    big = env.c.put(f"/api/app/applications/{cid}/parts/form", headers={**H, "Content-Type": "application/octet-stream"}, content=b"{" + b" " * (300 * 1024) + b"}")
    assert big.status_code == 413
    assert env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, parts(env, vid), key="app-key-hash-1")).json()["error"] == "idempotency_conflict"
    # duplicate active application for the same help item
    upload(env, H, cid, data)
    assert post(key="app-key-dup-2").json()["error"] == "duplicate_active"
    # expired share consent (older than 30 min)
    env.clock.advance(minutes=31)
    assert post(key="app-key-old-3").json()["error"] in ("consent_expired", "duplicate_active")


def test_user_delete_cancel_stop_and_center_complete(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H, vid = started(env)
    data = parts(env, vid)
    cid = env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, data)).json()["case_id"]
    upload(env, H, cid, data)
    r = env.c.post(f"/api/app/cases/{cid}/actions", headers=H, json={"action": "delete_evidence"}).json()
    assert r["evidence_state"] == "deleted" and r["status"] == "pending" and "외부 기관" in r["note"]
    assert not env.app.state.evidence.has(cid)
    cc = env.center()
    d = cc.get(f"/api/center/cases/{cid}").json()
    assert d["form"] is None and d["attachments"] == []
    r = env.c.post(f"/api/app/cases/{cid}/actions", headers=H, json={"action": "cancel"}).json()
    assert r["status"] == "cancelled"
    d = cc.get(f"/api/center/cases/{cid}").json()
    assert d["reason"] == "(삭제됨)"
    assert cc.post(f"/api/center/cases/{cid}/review", json={"action": "record_direct_reconfirm", "note": "되살리기 시도입니다"}).json()["error"] == "terminal_state"
    # completion destroys evidence
    data2 = parts(env, vid)
    cid2 = env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, data2, key="app-key-0002")).json()["case_id"]
    upload(env, H, cid2, data2)
    for a in ("start_review", "confirm", "complete"):
        assert cc.post(f"/api/center/cases/{cid2}/review", json={"action": a}).status_code == 200
    assert not env.app.state.evidence.has(cid2)
    # manual delete by staff
    data3 = parts(env, vid, help_item="말벗 서비스")
    cid3 = env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, data3, key="app-key-0003", help_item="말벗 서비스")).json()["case_id"]
    upload(env, H, cid3, data3)
    cc.post(f"/api/center/cases/{cid3}/attachments/delete")
    assert cc.get(f"/api/center/cases/{cid3}/attachments/consent_video").status_code == 410


def test_restart_marks_evidence_lost(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H, vid = started(env)
    data = parts(env, vid)
    cid = env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, data)).json()["case_id"]
    upload(env, H, cid, data)
    from app.main import create_app
    app2 = create_app(env.settings, env.clock, start_sweeper=False)  # new process: memory is empty
    c = app2.state.db.one("SELECT status, evidence_state FROM cases WHERE id=?", (cid,))
    assert c == {"status": "reconfirm_needed", "evidence_state": "lost"}


def test_recheck_without_attachments(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H, vid = started(env)
    r = env.c.post("/api/app/recheck-requests", headers=H, json={"idempotency_key": "recheck-00001", "visit_id": vid, "help_item": "도시락 지원",
                                                                  "reason": "본인이 별도로 문의를 원함", "share_consent": True})
    assert r.status_code == 200
    d = env.center().get(f"/api/center/cases/{r.json()['case_id']}").json()
    assert d["ctype"] == "recheck" and d["attachments"] == []
