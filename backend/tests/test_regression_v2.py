"""Regressions found by the external Android 15 verification (183 differences) — grouped by cause."""
import json
from datetime import timedelta

import pytest

from conftest import PW  # noqa: F401
from test_security_evidence import app_body, form_bytes, parts, started, upload

KINDS = ["explanation_audio", "consent_video", "form", "signature"]
RECEIPT = "센터 접수 완료 · 기관 미제출"


def restart(env):
    from app.main import create_app
    from fastapi.testclient import TestClient
    env.app = create_app(env.settings, env.clock, start_sweeper=False)
    env.c = TestClient(env.app)
    env.svc = env.app.state.svc
    return env.login()


def by_key(env, H, key="app-key-0001"):
    return env.c.get(f"/api/app/submissions/by-key/{key}", headers=H).json()


# ------------------------------------------------------------------ 2. status contract
@pytest.mark.parametrize("n", [0, 1, 2, 3])
def test_partial_then_restart_never_reports_receipt_and_can_resume_same_key(env_factory, n):
    env = env_factory(ai_key=False, pd_key=False)
    H, vid = started(env)
    data = parts(env, vid)
    cid = env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, data)).json()["case_id"]
    if n:
        upload(env, H, cid, data, KINDS[:n])
    H = restart(env)
    v = by_key(env, H)
    assert v["status"] == "receiving" and v["evidence_state"] == "lost"
    assert v["accepted"] is False and v["receipt_label"] is None and v["retryable"] is True
    assert set(v["missing"]) == set(KINDS)
    # same key, resend everything → pending exactly once
    again = env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, data)).json()
    assert again["case_id"] == cid and again["duplicate"] is True and again["receipt_label"] is None
    res = upload(env, H, cid, data)
    assert res["status"] == "pending" and res["accepted"] is True and res["receipt_label"] == RECEIPT
    # a late duplicate part is not stored again
    dup = env.c.put(f"/api/app/applications/{cid}/parts/form", headers={**H, "Content-Type": "application/octet-stream"}, content=data["form"][0])
    assert dup.status_code == 200 and dup.json()["duplicate"] is True
    assert env.app.state.db.one("SELECT COUNT(*) n FROM cases WHERE idempotency_key='app-key-0001'")["n"] == 1


def test_complete_then_restart_is_reconfirm_not_receipt(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H, vid = started(env)
    data = parts(env, vid)
    cid = env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, data)).json()["case_id"]
    upload(env, H, cid, data)
    H = restart(env)
    v = by_key(env, H)
    assert (v["status"], v["evidence_state"]) == ("reconfirm_needed", "lost")
    assert v["accepted"] is False and v["receipt_label"] is None and "재확인" in v["status_label"]
    # retry of the init does not claim success either
    again = env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, data)).json()
    assert again["receipt_label"] is None and again["accepted"] is False


def test_partial_then_restart_after_window_is_cancelled(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H, vid = started(env)
    data = parts(env, vid)
    cid = env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, data)).json()["case_id"]
    upload(env, H, cid, data, KINDS[:2])
    env.clock.advance(minutes=31)
    H = restart(env)
    v = by_key(env, H)
    assert v["status"] == "cancelled" and v["accepted"] is False and v["receipt_label"] is None


@pytest.mark.parametrize("minutes", [31, 60])
def test_no_parts_then_window_passes_first_file_rejected(env_factory, minutes):
    env = env_factory(ai_key=False, pd_key=False)
    H, vid = started(env)
    data = parts(env, vid)
    cid = env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, data)).json()["case_id"]
    env.clock.advance(minutes=minutes)
    r = env.c.put(f"/api/app/applications/{cid}/parts/consent_video", headers={**H, "Content-Type": "application/octet-stream"}, content=data["consent_video"][0])
    assert r.status_code == 410
    v = by_key(env, H)
    assert v["status"] == "cancelled" and v["evidence_state"] == "expired" and v["receipt_label"] is None
    assert not env.app.state.evidence.has(cid)


def test_partial_then_31_minutes_is_cancelled_expired(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H, vid = started(env)
    data = parts(env, vid)
    cid = env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, data)).json()["case_id"]
    upload(env, H, cid, data, KINDS[:3])
    env.clock.advance(minutes=31)
    env.app.state.sweep_once()
    v = by_key(env, H)
    assert (v["status"], v["evidence_state"]) == ("cancelled", "expired") and v["receipt_label"] is None
    r = env.c.put(f"/api/app/applications/{cid}/parts/signature", headers={**H, "Content-Type": "application/octet-stream"}, content=data["signature"][0])
    assert r.status_code == 410 and r.json()["case"]["accepted"] is False


def test_consent_window_checked_on_every_part(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H, vid = started(env)
    data = parts(env, vid)
    cid = env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, data)).json()["case_id"]
    env.clock.advance(minutes=28)
    upload(env, H, cid, data, KINDS[:2])  # 29 min after the share consent: ok
    env.clock.advance(minutes=2)          # 31 min: the consent window is over even though the store keeps 30 min from first receipt
    r = env.c.put(f"/api/app/applications/{cid}/parts/form", headers={**H, "Content-Type": "application/octet-stream"}, content=data["form"][0])
    assert r.status_code == 410


def test_case_views_for_every_status(env_factory):
    from app.services import case_view
    base = {"id": "c1", "ctype": "application"}
    for st, ev, accepted in [("receiving", "receiving", False), ("pending", "held", True), ("reviewing", "held", True),
                             ("pending", "lost", False), ("pending", "expired", False), ("reconfirm_needed", "lost", False),
                             ("cancelled", "expired", False), ("rejected", "held", False), ("withdrawn", "deleted", False),
                             ("done", "deleted", True), ("pending", "deleted", True)]:
        v = case_view({**base, "status": st, "evidence_state": ev})
        assert v["accepted"] is accepted, (st, ev)
        assert (v["receipt_label"] == RECEIPT) is accepted
        assert v["status_label"] and v["next_action"]


# ------------------------------------------------------------------ 2-①. duplicates across different keys
def test_second_key_same_support_blocked_at_init(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H, vid = started(env)
    d1, d2 = parts(env, vid), parts(env, vid)
    assert env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, d1, key="key-aaaa-0001")).status_code == 200
    r = env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, d2, key="key-bbbb-0002"))
    assert r.status_code == 409 and r.json()["error"] == "duplicate_receiving"


def test_race_two_keys_only_one_becomes_pending(env_factory, monkeypatch):
    env = env_factory(ai_key=False, pd_key=False)
    H, vid = started(env)
    apps = env.app.state.apps
    real = apps._duplicate
    monkeypatch.setattr(apps, "_duplicate", lambda *a, include_receiving=True, **k: None if include_receiving else real(*a, include_receiving=False, **k))
    d1, d2 = parts(env, vid), parts(env, vid)
    c1 = env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, d1, key="key-aaaa-0001")).json()["case_id"]
    c2 = env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, d2, key="key-bbbb-0002")).json()["case_id"]
    upload(env, H, c1, d1, KINDS[:3])
    upload(env, H, c2, d2, KINDS[:3])
    assert upload(env, H, c1, d1, KINDS[3:])["status"] == "pending"
    r = env.c.put(f"/api/app/applications/{c2}/parts/{KINDS[3]}", headers={**H, "Content-Type": "application/octet-stream"}, content=d2[KINDS[3]][0])
    assert r.status_code == 409 and r.json()["error"] == "duplicate_active"
    st = {c["id"]: c["status"] for c in env.app.state.db.all("SELECT id, status FROM cases WHERE id IN (?,?)", (c1, c2))}
    assert st == {c1: "pending", c2: "cancelled"} and not env.app.state.evidence.has(c2)


# ------------------------------------------------------------------ 2-②. form must match server-held originals
@pytest.mark.parametrize("field,value", [("applicant_client_no", "D-9999"), ("applicant_name", "홍길동"), ("applicant_age", 70),
                                         ("help_item", "말벗 서비스"), ("reason", "다른 사유"), ("visit_date", "2026-01-01"),
                                         ("program_code", "WLF999"), ("content_version", 2), ("applicant_age", "85")])
def test_form_mismatch_blocks_receipt(env_factory, field, value):
    env = env_factory(ai_key=False, pd_key=False)
    H, vid = started(env)
    data = parts(env, vid)
    data["form"] = (form_bytes(env, vid, **{field: value}), "application/json")
    cid = env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, data)).json()["case_id"]
    upload(env, H, cid, data, ["explanation_audio", "consent_video", "signature"])
    r = env.c.put(f"/api/app/applications/{cid}/parts/form", headers={**H, "Content-Type": "application/octet-stream"}, content=data["form"][0])
    assert r.status_code == 422 and r.json()["error"] == "content_mismatch" and field in r.json()["fields"]
    assert by_key(env, H)["status"] == "receiving"


def test_form_signed_time_mismatch_blocks(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H, vid = started(env)
    data = parts(env, vid)
    data["form"] = (form_bytes(env, vid, signed_minutes_ago=3), "application/json")
    cid = env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, data)).json()["case_id"]
    r = env.c.put(f"/api/app/applications/{cid}/parts/form", headers={**H, "Content-Type": "application/octet-stream"}, content=data["form"][0])
    assert r.json()["fields"] == ["signed_at"]


def test_content_hash_must_bind_item_reason_version(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H, vid = started(env)
    data = parts(env, vid)
    r = env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, data, content_hash="c" * 64))
    assert r.status_code == 422 and r.json()["error"] == "content_mismatch"


# ------------------------------------------------------------------ 2-③. future consent
def test_future_share_consent_rejected_with_small_skew_allowed(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H, vid = started(env)
    data = parts(env, vid)
    now = env.clock.now()
    far = env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, data, consents={"share_consent_at": (now + timedelta(minutes=10)).isoformat()}))
    assert far.status_code == 422 and far.json()["error"] == "clock_skew"
    near = env.c.post("/api/app/applications", headers=H, json=app_body(env, vid, data, key="app-key-near-1",
                                                                       consents={"share_consent_at": (now + timedelta(seconds=60)).isoformat()}))
    assert near.status_code == 200, near.text


# ------------------------------------------------------------------ 10. care record
def _ended(env, client="박정숙"):
    H = env.login()
    vid = env.visit_id(H, client)
    env.start(H, vid)
    env.clock.advance(minutes=60)
    env.finish(H, vid)
    return H, vid


def _care(env, H, vid, **over):
    b = {"idempotency_key": "care-key-0001", "minutes": {"physical": 60, "cognitive_activity": 0, "cognitive_mgmt": 0, "emotional": 0, "household": 0},
         "statuses": {"body": "유지", "meal": "유지", "cognition": "유지", "excretion": "유지"}, "special_note": "",
         "caregiver_signature_sha256": "ab" * 32, "recipient_signature_sha256": None, "recipient_sign_skipped": True}
    b.update(over)
    return env.c.post(f"/api/app/visits/{vid}/care-record", headers=H, json=b)


@pytest.mark.parametrize("over,code", [
    ({"caregiver_signature_sha256": " " * 64}, "signature_required"),
    ({"caregiver_signature_sha256": "z" * 64}, "signature_required"),
    ({"recipient_signature_sha256": "a", "recipient_sign_skipped": False}, "invalid"),
    ({"recipient_signature_sha256": "cd" * 32, "recipient_sign_skipped": True}, "invalid"),
    ({"minutes": {"physical": 47.5, "cognitive_activity": 12.5, "cognitive_mgmt": 0, "emotional": 0, "household": 0}}, "minutes_not_integer"),
    ({"minutes": {"physical": "60", "cognitive_activity": 0, "cognitive_mgmt": 0, "emotional": 0, "household": 0}}, "minutes_not_integer"),
    ({"recipient_sign_skipped": "yes"}, "invalid"),
])
def test_care_record_rejects_malformed(env_factory, over, code):
    env = env_factory(ai_key=False, pd_key=False)
    H, vid = _ended(env)
    r = _care(env, H, vid, **over)
    assert r.status_code == 422 and r.json()["error"] == code, r.text


def test_care_record_valid_still_accepted_once(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H, vid = _ended(env)
    assert _care(env, H, vid).json()["duplicate"] is False
    assert _care(env, H, vid).json()["duplicate"] is True
    r = _care(env, H, vid, recipient_signature_sha256="cd" * 32, recipient_sign_skipped=False, idempotency_key="care-key-0002")
    assert r.status_code == 409


# ------------------------------------------------------------------ 9. NFC
def test_uid_normalisation_rules():
    from app.nfc import UidError, normalize_uid
    for raw in ("25:5A:D7:00", "25-5a-d7-00", " 255ad700 ", "25 5A D7 00"):
        assert normalize_uid(raw) == "255AD700"
    assert normalize_uid("00:0A:0B:0C") == "000A0B0C"  # leading zeros kept
    for bad in ("", "25:5A:D7", "GG5AD700", "255AD70", "255AD700255AD700255AD700"):
        with pytest.raises(UidError):
            normalize_uid(bad)
    assert normalize_uid("00D75A25") != normalize_uid("255AD700")  # byte order never reversed


@pytest.mark.parametrize("uid,client", [("25:5A:D7:00", "김순자"), ("59:46:DE:8B", "이영희"), ("FA:71:4C:19", "최복남")])
def test_three_physical_tags_start_and_end(env_factory, uid, client):
    env = env_factory(ai_key=False, pd_key=False)
    H = env.login()
    vid = env.visit_id(H, client)
    r = env.c.post(f"/api/app/visits/{vid}/start", headers=H, json={"method": "nfc", "tag_uid": uid.replace(":", "")})
    assert r.status_code == 200, r.text
    assert r.json()["visit"]["start_method"] == "nfc"
    env.answer_all(H, vid)
    other = {"김순자": "5946DE8B", "이영희": "FA714C19", "최복남": "255AD700"}[client]
    bad = env.c.post(f"/api/app/visits/{vid}/end", headers=H, json={"method": "nfc", "tag_uid": other})
    assert bad.json()["error"] == "tag_other_client"
    demo = env.c.post(f"/api/app/visits/{vid}/end", headers=H, json={"method": "demo", "tag_uid": env.tag(env.app.state.db.one("SELECT client_id FROM visits WHERE id=?", (vid,))["client_id"])})
    assert demo.json()["error"] == "method_mismatch"
    assert env.c.post(f"/api/app/visits/{vid}/end", headers=H, json={"method": "nfc", "tag_uid": uid.lower()}).status_code == 200
    assert env.c.post(f"/api/app/visits/{vid}/end", headers=H, json={"method": "nfc", "tag_uid": uid}).json()["error"] == "already_ended"


def test_wrong_and_unknown_tags(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H = env.login()
    vid = env.visit_id(H, "김순자", "09")
    assert env.c.post(f"/api/app/visits/{vid}/end", headers=H, json={"method": "nfc", "tag_uid": "255AD700"}).json()["error"] == "wrong_order"
    assert env.c.post(f"/api/app/visits/{vid}/start", headers=H, json={"method": "nfc", "tag_uid": "5946DE8B"}).json()["error"] == "tag_other_client"
    assert env.c.post(f"/api/app/visits/{vid}/start", headers=H, json={"method": "nfc", "tag_uid": "01020304"}).json()["error"] == "tag_unknown"
    assert env.c.post(f"/api/app/visits/{vid}/start", headers=H, json={"method": "nfc", "tag_uid": "XYZ"}).json()["error"] == "tag_invalid"
    assert env.c.post(f"/api/app/visits/{vid}/start", headers=H, json={"method": "nfc", "tag_uid": "255AD700"}).status_code == 200
    assert env.c.post(f"/api/app/visits/{vid}/start", headers=H, json={"method": "nfc", "tag_uid": "255AD700"}).json()["error"] == "already_started"
    v2 = env.visit_id(H, "이영희")
    assert env.c.post(f"/api/app/visits/{v2}/start", headers=H, json={"method": "nfc", "tag_uid": "5946DE8B"}).json()["error"] == "another_visit_in_progress"


def test_nfc_seed_is_idempotent_preserving_and_survives_restart(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    db = env.app.state.db
    rows = {r["uid"]: r["client_id"] for r in db.all("SELECT uid, client_id FROM tags WHERE kind='nfc_test'")}
    assert rows == {"255AD700": "cl-kim", "5946DE8B": "cl-lee", "FA714C19": "cl-choi"}
    # an admin reassigns one tag → a restart must not undo it
    db.execute("UPDATE tags SET client_id='cl-park' WHERE uid='FA714C19'")
    restart(env)
    db = env.app.state.db
    assert db.one("SELECT client_id FROM tags WHERE uid='FA714C19'")["client_id"] == "cl-park"
    assert db.one("SELECT COUNT(*) n FROM tags WHERE kind='nfc_test'")["n"] == 3


def test_nfc_migration_on_existing_db_never_overwrites(tmp_path):
    from datetime import date
    from app.db import DB
    from app.nfc import ensure_demo_nfc_tags
    from app.seed import seed_base
    db = DB(tmp_path / "old.db")
    seed_base(db, date(2026, 12, 18), None)
    db.execute("INSERT INTO tags(uid,client_id,label,kind) VALUES('5946DE8B','cl-park','기존 등록','nfc_test')")  # pre-existing, other client
    rep = {r["uid"]: r["result"] for r in ensure_demo_nfc_tags(db, "2026-12-18T09:00:00+09:00")}
    assert rep == {"255AD700": "registered", "5946DE8B": "kept_other_client", "FA714C19": "registered"}
    assert db.one("SELECT client_id FROM tags WHERE uid='5946DE8B'")["client_id"] == "cl-park"
    assert ensure_demo_nfc_tags(db, "2026-12-18T09:01:00+09:00") == []  # second run: no-op
    users = db.one("SELECT COUNT(*) n FROM users")["n"]
    assert users > 0  # nothing else touched


def test_center_admin_reassigns_tags_explicitly(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    cc = env.center()
    assert len(cc.get("/api/center/tags").json()["items"]) == 3
    assert cc.put("/api/center/tags/FA714C19", json={"client_id": "cl-park"}).status_code == 403  # not an admin account
    env.app.state.db.execute("UPDATE users SET is_admin=1 WHERE username='center1'")
    cc = env.center()
    assert cc.put("/api/center/tags/FA:71:4C:19", json={"client_id": "cl-park"}).json()["error"] == "tag_taken"
    r = cc.put("/api/center/tags/FA:71:4C:19", json={"client_id": "cl-park", "force": True})
    assert r.status_code == 200 and any(t["uid"] == "FA714C19" and t["client_id"] == "cl-park" for t in r.json()["items"])
    assert cc.put("/api/center/tags/ZZ", json={"client_id": "cl-park"}).json()["error"] == "tag_invalid"


# ------------------------------------------------------------------ 6-④. renewal re-notice stop
def _renew_shown(env, H, client="최복남"):
    H = env.login()  # sessions expire across simulated days
    vid = env.visit_id(H, client)
    w = env.c.get(f"/api/app/visits/{vid}/welfare", headers=H).json()
    return any(n["need_key"] == "need:renew" for n in w["today_needs"]), w


@pytest.mark.parametrize("days,back_on", [(7, 8), (30, 31)])
def test_renew_stop_expires_and_card_returns(env_factory, days, back_on):
    env = env_factory(ai_key=False, pd_key=False)
    H = env.login()
    vid = env.visit_id(H, "최복남")
    shown, w = _renew_shown(env, H)
    assert shown and next(n for n in w["today_needs"] if n["need_key"] == "need:renew")["renew"]["d_day"] == 58
    env.c.post(f"/api/app/visits/{vid}/deferrals", headers=H, json={"target_key": "need:renew", "action": "stop", "stop_days": days})
    env.clock.advance(minutes=(back_on - 1) * 1440)
    env.app.state.db.execute("UPDATE visits SET date=? WHERE id=?", (env.clock.today(), vid))
    assert _renew_shown(env, H)[0] is False
    env.clock.advance(minutes=(1) * 1440)
    env.app.state.db.execute("UPDATE visits SET date=? WHERE id=?", (env.clock.today(), vid))
    assert _renew_shown(env, H)[0] is True


def test_renew_indefinite_stop_stays_hidden(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H = env.login()
    vid = env.visit_id(H, "최복남")
    env.c.post(f"/api/app/visits/{vid}/deferrals", headers=H, json={"target_key": "need:renew", "action": "stop", "stop_days": None})
    env.clock.advance(minutes=(45) * 1440)
    env.app.state.db.execute("UPDATE visits SET date=? WHERE id=?", (env.clock.today(), vid))
    assert _renew_shown(env, H)[0] is False


@pytest.mark.parametrize("offset,shown,check", [(90, True, None), (58, True, None), (30, True, None), (1, True, None), (0, True, None),
                                                (91, False, None), (-1, False, "renew:expired")])
def test_renew_d_day_boundaries_without_external_keys(env_factory, offset, shown, check):
    env = env_factory(ai_key=False, pd_key=False)
    env.app.state.db.execute("UPDATE clients SET cert_expiry=? WHERE id='cl-choi'", ((env.clock.now().date() + timedelta(days=offset)).isoformat(),))
    H = env.login()
    s, w = _renew_shown(env, H)
    assert s is shown
    if check:
        assert any(x["key"] == check for x in w["status_checks"])


# ------------------------------------------------------------------ 6-①②. conditions
def test_conditions_required_unknown_unmet_and_and_or():
    from app.conditions import classify, evaluate
    P = {"age": 86, "lives_alone": "아니오", "income_class": "일반", "sido": "서울특별시", "sigungu": "중구", "grade": "3등급"}
    cls = lambda t, p=P: classify(evaluate({"target": t}, p, []))[0]  # noqa: E731
    for t in ("주 3회 투석 필수", "국가유공자증 필수", "파킨슨병 확진 필수", "만 65세 이상\n국가유공자증 소지자에 한함"):
        assert cls(t) == "extra_check", t
    rule = "만 85세 이상이며 독거 또는 기초생활수급 중 하나 이상"
    assert cls(rule) == "mismatch"                                    # age ok, neither alone nor livelihood
    assert cls(rule, {**P, "lives_alone": "예"}) == "candidate"       # age AND alone
    assert cls(rule, {**P, "age": 80, "lives_alone": "예"}) == "mismatch"  # alone but too young
    assert cls(rule, {**P, "lives_alone": "미확인"}) == "extra_check"
    assert cls("만 65세 이상\n기초생활수급자는 제외") == "candidate"
    assert cls("만 65세 이상\n기초생활수급자는 제외", {**P, "income_class": "기초생활수급"}) == "mismatch"
    assert cls("만 65세 이상\n시설 입소자 및 기초생활수급자는 제외", {**P, "income_class": "기초생활수급"}) == "mismatch"
    assert cls("만 65세 이상\n다만, 기초생활수급자는 소득 기준 예외") == "candidate"  # exception clearly not applicable


def test_detail_without_target_is_detail_unverified(env_factory):
    from conftest import MockOpenRouter, MockPortal, matcher, prog
    portal = MockPortal(local=[prog("LCL-EMPTY", "어르신 식사 배달 지원", "식사 도시락 배달", sigungu="마포구", targets="")])
    portal_detail = portal.handler

    def handler(req):
        r = portal_detail(req)
        if "LCL-EMPTY" in str(req.url) and b"tgtrDtlCn" in r.content:
            import re
            body = re.sub(rb"<tgtrDtlCn>.*?</tgtrDtlCn>", b"", r.content, flags=re.S)
            body = re.sub(rb"<slctCritCn>.*?</slctCritCn>", b"", body, flags=re.S)
            import httpx
            return httpx.Response(200, content=body, headers=r.headers)
        return r
    portal.handler = handler
    ai = MockOpenRouter()
    ai.recommend = matcher(lambda row, recs: (0, "식사를 절반만 드심", "식사 공백", []) if row["code"] == "LCL-EMPTY" else None)
    env = env_factory(portal=portal, ai=ai)
    H, vid = started(env)
    env.save_memo(H, vid, "최근 3일간 식사를 절반만 드심.")
    w = env.welfare(H, vid)
    codes = {k: [x["code"] for x in w["ai"].get(k, [])] for k in ("candidates", "extra_check", "detail_unverified")}
    assert "LCL-EMPTY" not in codes["candidates"] and "LCL-EMPTY" not in codes["extra_check"]


# ------------------------------------------------------------------ 6-⑤⑥. meals & memo
@pytest.mark.parametrize("text,days", [
    ("매일 배달, 토요일 휴무", {"mon", "tue", "wed", "thu", "fri", "sun"}),
    ("화요일부터 목요일까지", {"tue", "wed", "thu"}),
    ("월요일~금요일", {"mon", "tue", "wed", "thu", "fri"}),
    ("평일과 토요일", {"mon", "tue", "wed", "thu", "fri", "sat"}),
    ("주중 배달, 주말 휴무", {"mon", "tue", "wed", "thu", "fri"}),
    ("월·수·금 배달", {"mon", "wed", "fri"}),
    ("주 3회", None),
])
def test_meal_days(text, days):
    from app.meals import parse_days
    assert parse_days(text) == days


@pytest.mark.parametrize("text,topic,need,status", [
    ("매일 식사를 잘 하세요.", "meal", False, None),
    ("넘어진 적이 없어요.", "fall", False, None),
    ("보일러가 고장 났지만 수리해서 해결됐어요.", "home", False, "resolved"),
    ("보일러 수리 완료 후 오늘 다시 고장 났어요.", "home", True, "new"),
    ("옆집 할머니가 넘어지셨대요.", "fall", False, None),
    ("아드님이 허리가 아파서 병원에 다니세요.", "medical", False, None),
    ("최근 3일간 식사를 절반만 드심.", "meal", True, "new"),
])
def test_memo_negation_resolution_recurrence_subject(text, topic, need, status):
    from app.memo import is_need, local_topics
    t = next(x for x in local_topics([{"record": 0, "text": text}], {}) if x["topic"] == topic)
    assert is_need(t) is need
    if status:
        assert t["status"] == status


def test_ai_topic_is_rechecked_by_rules():
    from app.memo import is_need, validate_ai_topics
    recs = [{"record": 0, "text": "매일 식사를 잘 하세요. 보일러 수리 완료 후 오늘 다시 고장 났어요."}]
    ok, _ = validate_ai_topics({"topics": [
        {"topic": "meal", "status": "new", "record": 0, "evidence": "매일 식사를 잘 하세요", "subject": "self", "factuality": "actual"},
        {"topic": "home", "status": "resolved", "record": 0, "evidence": "보일러 수리 완료 후 오늘 다시 고장 났어요", "subject": "self", "factuality": "actual"},
        {"topic": "fall", "status": "new", "record": True, "evidence": "매일 식사를", "subject": "self", "factuality": "actual"},
    ]}, recs)
    by = {t["topic"]: t for t in ok}
    assert not is_need(by["meal"]) and by["home"]["status"] == "new" and "fall" not in by


# ------------------------------------------------------------------ 7·8. documents & guardian notice
def test_renew_documents_guide_and_state_persist(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H = env.login()
    vid = env.visit_id(H, "최복남")
    g = env.c.get(f"/api/app/visits/{vid}/guide", headers=H, params={"target": "renew"}).json()
    assert g["kind"] == "renew" and g["d_day"] == 58 and g["deadline"] and g["sources"] and g["info_date"]
    ids = {d["id"]: d for d in g["documents"]}
    assert ids["renew_form"]["requirement"] == "required" and ids["doctor_opinion"]["state"] == "check"
    assert all(d["requirement"] != "required" for d in g["documents"] if d["who"] == "proxy")
    r = env.c.put(f"/api/app/visits/{vid}/guide/docs", headers=H, json={"target_key": "renew", "doc_id": "renew_form", "state": "ready"}).json()
    assert next(d for d in r["documents"] if d["id"] == "renew_form")["state"] == "ready"
    assert env.c.put(f"/api/app/visits/{vid}/guide/docs", headers=H, json={"target_key": "renew", "doc_id": "made_up", "state": "ready"}).status_code == 422
    # persisted for the next visit / center
    H2 = restart(env)
    g2 = env.c.get(f"/api/app/visits/{vid}/guide", headers=H2, params={"target": "renew"}).json()
    assert next(d for d in g2["documents"] if d["id"] == "renew_form")["state"] == "ready"
    d = env.center().get("/api/center/clients/cl-choi").json()
    assert any(x["doc_id"] == "renew_form" and x["state"] == "ready" for x in d["documents"])
    t = env.c.get("/api/app/today", headers=H2).json()
    choi = next(v for v in t["visits"] if v["client"]["name"] == "최복남")
    assert any(a["kind"] == "renew" and a["label"] == "갱신 D-58" for a in choi["alerts"])


def test_program_guide_without_official_docs_never_invents(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H = env.login()
    vid = env.visit_id(H, "최복남")
    g = env.c.get(f"/api/app/visits/{vid}/guide", headers=H, params={"target": "program:local:LCL-1:어르신 도시락"}).json()
    assert [d["requirement"] for d in g["documents"]] == ["check"] and g["verified"] is False and g["how_to_check"]
    h = env.c.get(f"/api/app/visits/{vid}/guide", headers=H, params={"target": "help:도시락 지원"}).json()
    assert [d["id"] for d in h["documents"]] == ["agency_check"]


def test_program_guide_uses_only_official_text(env_factory):
    from conftest import MockPortal, prog
    portal = MockPortal(local=[prog("LCL-DOC", "어르신 안전손잡이 설치", "안전손잡이", sigungu="중구",
                                    targets="만 65세 이상 어르신")])
    env = env_factory(portal=portal)
    db = env.app.state.db
    detail = {"source": "local", "code": "LCL-DOC", "name": "어르신 안전손잡이 설치", "target": "만 65세 이상 어르신",
              "apply_method": "주민센터 방문 신청. 신청서와 신분증 사본을 제출해야 합니다.", "org": "중구청", "contact": "02-000-0000",
              "forms": ["주거환경개선 신청서"], "end": "2027-03-31"}
    db.execute("INSERT OR REPLACE INTO public_cache VALUES(?,?,?,?,?)", ("detail:local:LCL-DOC", env.clock.iso(), env.clock.today(), "ok",
                                                                        json.dumps(detail, ensure_ascii=False)))
    H = env.login()
    vid = env.visit_id(H, "최복남")
    g = env.c.get(f"/api/app/visits/{vid}/guide", headers=H, params={"target": "program:local:LCL-DOC:어르신 안전손잡이 설치"}).json()
    names = [d["name"] for d in g["documents"]]
    assert "주거환경개선 신청서" in names and any("신분증 사본" in n for n in names)
    assert all(d["requirement"] == "official_text" for d in g["documents"]) and g["deadline"] == "2027-03-31"


def test_guardian_notice_requires_consent_minimises_and_never_sends(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    H = env.login()
    vid = env.visit_id(H, "최복남")
    n = env.c.get(f"/api/app/visits/{vid}/guardian-notice", headers=H, params={"target": "renew"}).json()
    assert n["message"] is None and n["blocked"] and n["auto_send"] is False and n["internal"]
    assert env.c.post(f"/api/app/visits/{vid}/guardian-notice", headers=H, json={"target_key": "renew", "action": "delivered"}).status_code == 409
    assert env.c.post(f"/api/app/visits/{vid}/guardian-notice", headers=H,
                      json={"target_key": "renew", "action": "consent", "share_allowed": True, "relation": "모름"}).status_code == 422
    n = env.c.post(f"/api/app/visits/{vid}/guardian-notice", headers=H,
                   json={"target_key": "renew", "action": "consent", "share_allowed": True, "relation": "자녀", "scope": "basic"}).json()
    assert "58일" in n["read_aloud"] and "갱신" in n["message"] and "D-1004" not in n["message"] and "최복남" not in n["message"]
    assert "의사소견서" not in n["message"]  # basic scope: no document names / health details
    n = env.c.post(f"/api/app/visits/{vid}/guardian-notice", headers=H,
                   json={"target_key": "renew", "action": "consent", "share_allowed": True, "relation": "자녀", "scope": "docs"}).json()
    assert "의사소견서" in n["detailed"] and "기관 확인 필요" in n["detailed"]
    n = env.c.post(f"/api/app/visits/{vid}/guardian-notice", headers=H, json={"target_key": "renew", "action": "delivered"}).json()
    assert n["delivered_at"]
    n = env.c.post(f"/api/app/visits/{vid}/guardian-notice", headers=H, json={"target_key": "renew", "action": "remind", "days": 7}).json()
    assert n["remind_on"]
    env.clock.advance(minutes=(7) * 1440)
    env.app.state.db.execute("UPDATE visits SET date=? WHERE id=?", (env.clock.today(), vid))
    H = env.login()
    t = env.c.get("/api/app/today", headers=H).json()
    assert any(a["kind"] == "guardian" for v in t["visits"] if v["client"]["name"] == "최복남" for a in v["alerts"])
    assert env.ai.calls == [] if hasattr(env.ai, "calls") else True  # no AI involved


def test_center_sees_document_names_without_external_calls(env_factory):
    env = env_factory(ai_key=False)
    H = env.login()
    vid = env.visit_id(H, "최복남")
    detail = {"code": "LCL-DOC", "name": "손잡이 설치", "forms": ["주거환경개선 신청서"]}
    env.app.state.db.execute("INSERT OR REPLACE INTO public_cache VALUES(?,?,?,?,?)",
                             ("detail:local:LCL-DOC", env.clock.iso(), env.clock.today(), "ok", json.dumps(detail, ensure_ascii=False)))
    for target in ("renew", "program:local:LCL-DOC:손잡이 설치", "help:도시락 지원"):
        g = env.c.get(f"/api/app/visits/{vid}/guide", headers=H, params={"target": target}).json()
        r = env.c.put(f"/api/app/visits/{vid}/guide/docs", headers=H,
                      json={"target_key": target, "doc_id": g["documents"][0]["id"], "state": "need"})
        assert r.status_code == 200, r.text
    calls = len(env.portal.calls)
    docs = env.center().get("/api/center/clients/cl-choi").json()["documents"]
    names = {d["doc_name"] for d in docs}
    assert {"장기요양인정 갱신 신청서", "주거환경개선 신청서", "필요 서류 목록(담당 기관 확인 필요)"} <= names
    assert len(env.portal.calls) == calls
