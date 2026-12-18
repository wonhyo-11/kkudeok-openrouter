"""7-2 — AI 401/429/timeout/bad JSON, public data zero/partial/quota/auth, caching, ledger transitions/import, PII."""
import io

from conftest import MockOpenRouter, MockPortal, find_quote, matcher, prog
from test_discovery import MEMO, prepare, weekend_catalog, weekend_rule


def run(env_factory, ai=None, portal=None, **kw):
    ai = ai or MockOpenRouter()
    if ai.recommend_fn.__name__ == "<lambda>":
        ai.recommend_fn = matcher(weekend_rule)
    env = env_factory(ai=ai, portal=portal or weekend_catalog(), **kw)
    H = env.login()
    vid = prepare(env, H)
    env.save_memo(H, vid, MEMO)
    return env, H, vid, env.welfare(H, vid)


def test_ai_error_statuses(env_factory):
    for code, expect in ((401, "model_error"), (429, "model_error"), (500, "model_error")):
        ai = MockOpenRouter()
        ai.status_override["program_matches"] = code
        env, H, vid, w = run(env_factory, ai)
        assert w["ai"]["status"] == expect and w["ai"]["candidates"] == []
        if code == 401:
            assert "401" in w["ai"]["message"]
        if code == 429:
            assert "429" in w["ai"]["message"]
    ai = MockOpenRouter()
    ai.timeout_purposes.add("program_matches")
    assert run(env_factory, ai)[3]["ai"]["status"] == "timeout"
    ai = MockOpenRouter()
    ai.raw_override["program_matches"] = "this is not json"
    w = run(env_factory, ai)[3]["ai"]
    assert w["status"] == "model_error" and "JSON" in w["message"]
    # memo-analysis failure falls back to local rules, never loses the memo
    ai = MockOpenRouter()
    ai.raw_override["memo_analysis"] = "{bad"
    env, H, vid, w = run(env_factory, ai)
    a = env.c.get(f"/api/app/visits/{vid}/analysis", headers=H).json()
    assert a["status"] == "local_rules" and "invalid_response" in a["message"] and a["topics"]


def test_no_keys(env_factory):
    assert run(env_factory, ai_key=False)[3]["ai"]["status"] == "no_key"
    w = run(env_factory, pd_key=False)[3]
    assert w["ai"]["status"] == "public_data_error" and w["ai"]["candidates"] == []
    assert w["today_needs"]  # needs + checklist still shown


def test_public_data_zero_partial_quota_auth(env_factory):
    env, H, vid, w = run(env_factory, portal=MockPortal(central=[], local={"서울특별시": []}))
    assert w["ai"]["status"] == "no_match" and w["ai"]["data_basis"]["local"]["status"] == "zero"
    assert w["ai"]["seoul_meal_notice"]["url"] == "https://news.seoul.go.kr/welfare/archives/18172"
    assert w["ai"]["counts"]["reviewed"] == 0  # notice is not an AI candidate
    p = weekend_catalog()
    p.fail_pages[("local", 2)] = 500
    w = run(env_factory, portal=p)[3]
    assert w["ai"]["status"] == "partial" and w["ai"]["data_basis"]["local"]["status"] == "partial"
    p = weekend_catalog()
    p.reason_code = "22"
    env, H, vid, w = run(env_factory, portal=p)
    assert w["ai"]["status"] == "public_data_error" and "한도" in w["ai"]["message"]
    n_calls = len(p.calls)
    assert n_calls <= 2  # no unbounded retry on quota
    assert env.app.state.db.one("SELECT COUNT(*) n FROM public_cache")["n"] == 0  # failures are never cached
    p = weekend_catalog()
    p.reason_code = "30"
    assert "인증" in run(env_factory, portal=p)[3]["ai"]["message"]


def test_cache_reuse_and_invalidation(env_factory):
    env, H, vid, w = run(env_factory)
    list_calls = len([c for c in env.portal.calls if not c["detail"]])
    n_model = len(env.ai.program_requests())
    j1 = w["ai"]["job_id"]
    w2 = env.welfare(H, vid)
    assert w2["ai"]["job_id"] == j1 and len(env.ai.program_requests()) == n_model  # same input → reused
    env.save_memo(H, vid, MEMO)  # identical re-save merges
    assert len(env.ai.program_requests()) == n_model
    # ledger change invalidates → new comparison, public list served from the 15-min/day cache
    env.app.state.db.execute("UPDATE ledger SET days_json='[\"mon\",\"tue\",\"wed\",\"thu\",\"fri\"]' WHERE id='lg-used'")
    w3 = env.welfare(H, vid)
    assert w3["ai"]["job_id"] != j1
    assert w3["ai"]["candidates"][0]["meal_days"]["fillable"] == ["sat", "sun"]
    assert w3["ai"]["candidates"][0]["meal_days"]["overlap"] == ["mon", "tue", "wed", "thu", "fri"]
    assert len([c for c in env.portal.calls if not c["detail"]]) == list_calls
    assert w3["ai"]["data_basis"]["local"]["mode"] == "stored"


def test_ledger_transitions_and_meal_gap_recalc(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    cc = env.center()
    lid = cc.post("/api/center/clients/cl-kim/ledger", json={"program_name": "어르신 도시락", "category": "meal"}).json()["id"]
    assert cc.post("/api/center/clients/cl-kim/ledger", json={"program_name": "어르신 도시락", "category": "meal"}).status_code == 409
    p = lambda b: cc.patch(f"/api/center/ledger/{lid}", json=b)  # noqa
    assert p({"status": "providing"}).status_code == 409  # cannot skip steps
    for st in ("applying", "approved", "receipt_check"):
        assert p({"status": st}).status_code == 200
    rq = env.app.state.db.one("SELECT * FROM required_questions WHERE client_id='cl-kim' AND qtype='lunchbox'")
    assert rq["status"] == "active"  # 수령 확인 요청 → 다음 방문 질문
    H = env.login()
    vid = env.visit_id(H, "김순자", "09")
    s = env.start(H, vid)
    q = next(x for x in s["handover"]["required_questions"] if x["qtype"] == "lunchbox")
    env.c.put(f"/api/app/visits/{vid}/answers/{q['rq_id']}", headers=H, json={"rq_version": q["rq_version"], "answer": "정상 수령", "share_consent": True})
    assert env.app.state.db.one("SELECT status FROM ledger WHERE id=?", (lid,))["status"] == "visit_answered"
    assert p({"status": "staff_confirmed"}).status_code == 200
    r = p({"status": "providing", "days": []})
    assert r.status_code == 422  # one receipt doesn't define delivery days
    assert p({"status": "providing", "days": ["mon", "wed", "fri"]}).status_code == 200
    assert p({"status": "ended"}).status_code == 422  # end date required
    assert p({"status": "ended", "end_date": "2026-12-31"}).status_code == 200


def test_ledger_import_csv_cp949_xlsx_no_name_merge(env_factory):
    env = env_factory(ai_key=False, pd_key=False)
    cc = env.center()
    csv_text = "대상자번호,이름,사업명,사업코드,상태,요일\nD-1002,이영희,경로식당 이용,,제공 중,월화수목금토\nX-9999,김순자,도시락,,신청 중,\n"
    r = cc.post("/api/center/ledger/import/preview?filename=a.csv", content=csv_text.encode("cp949"), headers={"Content-Type": "application/octet-stream"})
    d = r.json()
    assert r.status_code == 200 and d["headers"][0] == "대상자번호" and d["mapping_suggest"]["client_no"] == 0
    rows = [{"confirmed": True, "client_no": row[0], "program_name": row[2], "program_code": row[3], "status": row[4], "days": row[5]} for row in d["rows"]]
    res = cc.post("/api/center/ledger/import/commit", json={"rows": rows}).json()
    assert res["added"] == 1 and len(res["errors"]) == 1  # X-9999 not linked even though the name 김순자 exists
    res = cc.post("/api/center/ledger/import/commit", json={"rows": rows}).json()
    assert res["added"] == 0 and res["skipped"]  # duplicates skipped
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "원장"
    ws.append(["설명 행"])
    ws.append(["대상자번호", "사업명", "상태"])
    ws.append(["D-1003", "말벗 서비스", "검토 후보"])
    buf = io.BytesIO()
    wb.save(buf)
    d = cc.post("/api/center/ledger/import/preview?filename=a.xlsx&header_row=2", content=buf.getvalue(), headers={"Content-Type": "application/octet-stream"}).json()
    assert d["sheet"] == "원장" and d["rows"] == [["D-1003", "말벗 서비스", "검토 후보"]]
    unconfirmed = cc.post("/api/center/ledger/import/commit", json={"rows": [{"client_no": "D-1003", "program_name": "말벗 서비스"}]}).json()
    assert unconfirmed["added"] == 0


def test_pii_deidentification_and_block():
    from app.pii import deidentify
    t, ok = deidentify("김순자 어르신(010-1234-5678)이 서울대학교병원 다녀오심. 행복아파트 101동 1203호. 아드님 김민수 씨 연락.", ["김순자", "김민수"])
    assert ok and "김순자" not in t and "010" not in t and "서울대학교병원" not in t and "행복아파트" not in t and "김민수" not in t
    t, ok = deidentify("회원번호 12345678 확인", [])
    assert not ok


def test_external_payload_has_no_identifiers(env_factory):
    ai = MockOpenRouter()
    ai.recommend_fn = matcher(weekend_rule)
    env = env_factory(ai=ai, portal=weekend_catalog())
    H = env.login()
    vid = prepare(env, H)
    env.save_memo(H, vid, MEMO + " 이영희 어르신 연락처 010-2222-3333.")
    blob = str(ai.requests)
    for s in ("이영희", "010-2222", "D-1002", "cl-lee", vid, "test-app-key"):
        assert s not in blob
    assert all(r["strict"] for r in ai.requests)
    assert any("자격·승인·수혜를 단정하지 마세요" in r["system"] for r in ai.program_requests())


def test_blocked_pii_stops_external_analysis(env_factory):
    ai = MockOpenRouter()
    env = env_factory(ai=ai, portal=weekend_catalog())
    H = env.login()
    vid = prepare(env, H)
    env.save_memo(H, vid, "주민센터 대기번호 99887766 받음. 토요일과 일요일에는 점심을 거르세요.")
    a = env.c.get(f"/api/app/visits/{vid}/analysis", headers=H).json()
    assert a["status"] == "blocked_pii"
    w = env.welfare(H, vid)
    assert w["ai"]["status"] == "verification_hold" and not ai.requests
