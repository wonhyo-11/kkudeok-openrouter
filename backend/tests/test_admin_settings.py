"""System settings (admin), OpenAI/OpenRouter switching, DPAPI key storage, public-data cache/quota accounting.
External boundaries only are mocked; no real keys, no paid calls."""
from __future__ import annotations

import base64
import json
import logging
import sys
from pathlib import Path

import httpx
import pytest

from conftest import PW, MockOpenRouter, matcher
from test_discovery import MEMO, prepare, weekend_catalog, weekend_rule

OPENAI_KEY = "sk-test-openai-" + "Zx9Qw7Lm3Np"  # fake, test only
PD_KEY = "PDKEY-test-" + "a1b2c3d4e5"


class MockOpenAI:
    """Imitates GET /v1/models/{id} and POST /v1/responses (Structured Outputs via text.format)."""

    def __init__(self, base: MockOpenRouter):
        self.base = base  # reuse the same per-purpose answer functions
        self.models = {"gpt-5.4-mini", "gpt-6.1-terra"}
        self.key = OPENAI_KEY
        self.requests: list[dict] = []
        self.model_gets: list[str] = []
        self.status_override: dict[str, tuple[int, dict]] = {}
        self.timeout_purposes: set[str] = set()

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.headers["authorization"] != "Bearer " + self.key:
            return httpx.Response(401, json={"error": {"message": "Incorrect API key provided: sk-te***", "code": "invalid_api_key"}})
        if request.method == "GET" and "/v1/models/" in request.url.path:
            mid = request.url.path.rsplit("/", 1)[1]
            self.model_gets.append(mid)
            return httpx.Response(200, json={"id": mid, "object": "model"}) if mid in self.models else httpx.Response(404, json={"error": {"code": "model_not_found"}})
        assert request.url.path == "/v1/responses"
        body = json.loads(request.content)
        fmt = body["text"]["format"]
        name = fmt["name"]
        payload = json.loads(body["input"][0]["content"])
        self.requests.append({"schema": name, "body": body, "payload": payload})
        if name in self.timeout_purposes:
            raise httpx.ReadTimeout("timeout", request=request)
        if name in self.status_override:
            st, b = self.status_override[name]
            return httpx.Response(st, json=b)
        fn = {"memo_analysis": self.base.memo_fn, "program_matches": self.base.recommend_fn, "condition_review": self.base.condition_fn,
              "center_draft": self.base.draft_fn, "connection_test": lambda p: {"ok": True}}[name]
        return httpx.Response(200, json={"id": "resp_x", "status": "completed",
                                         "output": [{"type": "reasoning", "summary": []},
                                                    {"type": "message", "content": [{"type": "output_text", "text": json.dumps(fn(payload), ensure_ascii=False)}]}],
                                         "usage": {"input_tokens": 1000, "output_tokens": 200, "input_tokens_details": {"cached_tokens": 0}}})


class MockBoth:
    def __init__(self):
        self.openrouter = MockOpenRouter()
        self.openai = MockOpenAI(self.openrouter)

    def handler(self, request):
        return (self.openai if request.url.host == "api.openai.com" else self.openrouter).handler(request)


def admin(env):
    return env.center("admin1")


def make(env_factory, **kw):
    ai = MockBoth()
    ai.openrouter.recommend_fn = matcher(weekend_rule)
    kw.setdefault("portal", weekend_catalog())
    env = env_factory(ai=ai, provider=kw.pop("provider", "openai"), openai_key=kw.pop("openai_key", OPENAI_KEY), **kw)
    return env, ai


def test_openai_default_request_shape_and_switch_to_openrouter(env_factory):
    from app.config import Settings
    assert Settings().ai_provider == "openai"
    assert (Settings().memo_model, Settings().recommend_model) == ("gpt-5.4-mini", "gpt-6.1-terra")
    env, ai = make(env_factory)
    H = env.login()
    vid = prepare(env, H)
    env.save_memo(H, vid, MEMO)
    w = env.welfare(H, vid)["ai"]
    assert w["status"] == "success" and [c["code"] for c in w["candidates"]] == ["L-WKND"]
    oa = ai.openai.requests
    memo_req = next(r for r in oa if r["schema"] == "memo_analysis")["body"]
    rec_req = next(r for r in oa if r["schema"] == "program_matches")["body"]
    assert memo_req["model"] == "gpt-5.4-mini" and rec_req["model"] == "gpt-6.1-terra"
    for b in (memo_req, rec_req):
        assert b["text"]["format"]["type"] == "json_schema" and b["text"]["format"]["strict"] is True
        assert b["store"] is False and "temperature" not in b and "response_format" not in b
    assert memo_req["reasoning"] == {"effort": "low"} and rec_req["reasoning"] == {"effort": "medium"}
    assert not ai.openrouter.requests  # nothing went to OpenRouter
    # center reply draft also uses the selected provider
    c = env.center()
    H2 = env.login()
    r = env.c.post("/api/app/inquiries", headers=H2, json={"idempotency_key": "inq-openai-0001", "visit_id": vid, "share_consent": True,
                                                           "reason": "주말 식사", "items": [{"kind": "program", "code": "L-WKND", "name": "주말 어르신 대체식 지원", "source": "local"}]})
    assert r.status_code == 200, r.text
    d = c.post(f"/api/center/cases/{r.json()['case_id']}/ai-draft").json()
    assert d["status"] == "ok" and any(x["schema"] == "center_draft" for x in ai.openai.requests)

    # switch provider at runtime (no restart) → OpenRouter with its own models/auth
    a = admin(env)
    r = a.put("/api/admin/settings", json={"ai_provider": "openrouter"})
    assert r.status_code == 200 and r.json()["settings"]["active"]["memo_model"] == "anthropic/claude-haiku-5.5"
    n_oa = len(ai.openai.requests)
    env.save_memo(H, vid, MEMO + " 보일러도 고장 났어요.")
    w2 = env.welfare(H, vid)["ai"]
    assert w2["status"] == "success"
    assert len(ai.openai.requests) == n_oa and ai.openrouter.program_requests()
    assert ai.openrouter.requests[-1]["strict"] is True


def test_model_change_persists_and_unknown_model_is_not_swapped(env_factory, tmp_path):
    db_path = tmp_path / "persist.db"
    env, ai = make(env_factory, db_path=db_path)
    a = admin(env)
    assert a.put("/api/admin/settings", json={"openai_recommend_model": "gpt-9-imaginary"}).status_code == 200
    assert a.put("/api/admin/settings", json={"openai_memo_model": "bad model!"}).status_code == 422
    H = env.login()
    vid = prepare(env, H)
    env.save_memo(H, vid, MEMO)
    w = env.welfare(H, vid)["ai"]
    assert w["status"] == "model_unavailable" and "gpt-9-imaginary" in w["message"]
    assert not [r for r in ai.openai.requests if r["schema"] == "program_matches"]  # never silently used another model
    errs = a.get("/api/admin/settings").json()["status"]["recent_errors"]
    assert any(e["code"] == "model_unavailable" and e["model"] == "gpt-9-imaginary" for e in errs)
    env.app.state.db.close()
    # restart on the same DB → restored
    env2, _ = make(env_factory, db_path=db_path)
    assert env2.settings.openai_recommend_model == "gpt-9-imaginary" and env2.settings.recommend_model == "gpt-9-imaginary"
    assert env2.settings.openai_memo_model == "gpt-5.4-mini"


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows-only")
def test_keys_dpapi_encrypted_never_returned_or_logged(env_factory, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    db_path = tmp_path / "keys.db"
    env, ai = make(env_factory, db_path=db_path, openai_key="")
    a = admin(env)
    assert a.get("/api/admin/settings").json()["settings"]["keys"]["openai"]["registered"] is False
    r = a.put("/api/admin/keys/openai", json={"value": OPENAI_KEY})
    assert r.status_code == 200
    r2 = a.put("/api/admin/keys/public_data", json={"value": PD_KEY})
    view = a.get("/api/admin/settings")
    for resp in (r, r2, view):
        assert OPENAI_KEY not in resp.text and PD_KEY not in resp.text
    k = view.json()["settings"]["keys"]["openai"]
    assert k["registered"] and k["source"] == "admin" and k["masked"].endswith(OPENAI_KEY[-4:]) and "•" in k["masked"]
    row = env.app.state.db.one("SELECT blob, hint FROM secrets WHERE name='openai'")
    raw = base64.b64decode(row["blob"])
    assert OPENAI_KEY.encode() not in raw and OPENAI_KEY not in row["blob"] and OPENAI_KEY not in row["hint"]
    assert OPENAI_KEY.encode() not in Path(db_path).read_bytes()
    assert env.settings.openai_key == OPENAI_KEY  # live, no restart
    # used immediately for AI calls
    H = env.login()
    vid = prepare(env, H)
    env.save_memo(H, vid, MEMO)
    assert ai.openai.requests
    # not exposed through app/center/meta endpoints or logs
    for resp in (env.c.get("/api/meta"), env.c.get("/api/app/today", headers=H), a.get("/api/center/session")):
        assert OPENAI_KEY not in resp.text and PD_KEY not in resp.text
    assert OPENAI_KEY not in caplog.text and PD_KEY not in caplog.text
    # survives restart (same Windows user), then delete
    env.app.state.db.close()
    env2, _ = make(env_factory, db_path=db_path, openai_key="")
    assert env2.settings.openai_key == OPENAI_KEY
    a2 = admin(env2)
    assert a2.delete("/api/admin/keys/openai").status_code == 200
    assert env2.settings.openai_key == "" and a2.get("/api/admin/settings").json()["settings"]["keys"]["openai"]["registered"] is False
    assert a2.put("/api/admin/keys/openai", json={"value": "has space"}).status_code == 422
    assert a2.put("/api/admin/keys/unknown", json={"value": "x"}).status_code == 422


def test_admin_only_access(env_factory):
    env, _ = make(env_factory)
    paths = [("get", "/api/admin/settings", None), ("put", "/api/admin/settings", {"ai_provider": "openrouter"}),
             ("put", "/api/admin/keys/openai", {"value": "sk-evil"}), ("delete", "/api/admin/keys/openai", None),
             ("post", "/api/admin/test/ai", {}), ("post", "/api/admin/test/public/central", None), ("post", "/api/admin/public/refresh", None)]
    staff = env.center("center1")  # ordinary center staff
    H = env.login()  # caregiver
    from fastapi.testclient import TestClient
    anon = TestClient(env.app)
    for m, p, b in paths:
        kw = {"json": b} if b is not None else {}
        assert getattr(staff, m)(p, **kw).status_code == 403, p
        assert getattr(staff, m)(p, **kw).json()["error"] == "admin_only"
        assert getattr(env.c, m)(p, headers=H, **kw).status_code in (401, 403), p
        assert getattr(anon, m)(p, **kw).status_code == 401, p
    assert env.settings.ai_provider == "openai" and env.settings.openai_key == OPENAI_KEY
    # admin without CSRF token / with foreign origin → refused
    a = admin(env)
    tok = a.headers.pop("X-CSRF-Token")
    assert a.put("/api/admin/settings", json={"ai_provider": "openrouter"}).json()["error"] == "csrf"
    a.headers["X-CSRF-Token"] = tok
    assert a.put("/api/admin/settings", json={"ai_provider": "openrouter"}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert env.settings.ai_provider == "openai"
    # admin sees the tab flag; staff does not
    assert a.get("/api/center/session").json()["is_admin"] is True
    assert staff.get("/api/center/session").json()["is_admin"] is False
    assert a.put("/api/admin/settings", json={"demo_mode": False}).status_code == 422  # not editable


def test_connection_tests_free_vs_billed(env_factory):
    env, ai = make(env_factory)
    a = admin(env)
    r = a.post("/api/admin/test/ai", json={"provider": "openai"}).json()
    assert r["ok"] and r["billed"] is False and "청구되지 않습니다" in r["billing_note"]
    assert set(ai.openai.model_gets) >= {"gpt-5.4-mini", "gpt-6.1-terra"} and not ai.openai.requests
    r = a.post("/api/admin/test/ai", json={"provider": "openai", "billed": True}).json()
    assert r["ok"] and r["billed"] is True and len(ai.openai.requests) == 1 and "청구" in r["billing_note"]
    r = a.post("/api/admin/test/ai", json={"provider": "openrouter"}).json()
    assert r["ok"] and not ai.openrouter.requests
    usage = {u["provider"]: u for u in a.get("/api/admin/settings").json()["status"]["usage"]}
    assert usage["openai"]["billed_requests"] == 1 and usage["openai"]["input_tokens"] == 1000
    assert usage["openai"]["cost_estimated"] == pytest.approx((1000 * 0.75 + 200 * 4.5) / 1e6)
    assert usage["openai"]["cost_reported"] is None  # OpenAI gives no actual cost
    ai.openai.key = "sk-other"  # key rejected
    r = a.post("/api/admin/test/ai", json={"provider": "openai"}).json()
    assert not r["ok"] and r["checks"][0]["code"] == "key_invalid" and "sk-te" not in json.dumps(r)


def test_ai_error_mapping_auth_quota_timeout(env_factory):
    env, ai = make(env_factory)
    H = env.login()
    vid = prepare(env, H)
    ai.openai.status_override["memo_analysis"] = (429, {"error": {"code": "insufficient_quota", "message": "quota"}})
    ai.openai.status_override["program_matches"] = (429, {"error": {"code": "rate_limit_exceeded"}})
    env.save_memo(H, vid, MEMO)
    a = env.c.get(f"/api/app/visits/{vid}/analysis", headers=H).json()
    assert a["status"] != "done" or a.get("source") != "ai"
    env.welfare(H, vid)
    ai.openai.status_override.clear()
    ai.openai.timeout_purposes.add("center_draft")
    errs = admin(env).get("/api/admin/settings").json()["status"]["recent_errors"]
    codes = {(e["purpose"], e["code"]) for e in errs}
    assert ("memo", "no_credit") in codes and ("recommend", "rate_limited") in codes
    from app.openrouter import AIError
    with pytest.raises(AIError) as ei:
        env.app.state.ai.chat_json(purpose="center_draft", model="gpt-5.4-mini", system="s", payload={}, schema_name="center_draft", schema={})
    assert ei.value.code == "timeout"
    ai.openai.key = "sk-rotated"
    with pytest.raises(AIError) as ei:
        env.app.state.ai.chat_json(purpose="memo", model="gpt-5.4-mini", system="s", payload={}, schema_name="memo_analysis", schema={})
    assert ei.value.code == "key_invalid"


def test_public_cache_shared_and_quota_status(env_factory):
    env, ai = make(env_factory)
    H = env.login()
    vid = prepare(env, H)
    env.save_memo(H, vid, MEMO)
    env.welfare(H, vid)
    list_calls = len([c for c in env.portal.calls if not c["detail"]])
    assert list_calls > 0
    # another caregiver's / later request reuses the server cache (no new list calls)
    env.app.state.public._short.clear()
    r = env.app.state.public.get_list("local", "서울특별시")
    assert r.mode == "stored" and len([c for c in env.portal.calls if not c["detail"]]) == list_calls
    a = admin(env)
    st = a.get("/api/admin/settings").json()["status"]
    assert st["public_data"]["local"]["today_requests"] >= 1 and st["public_data"]["local"]["last_success"]["count"] == 8
    assert st["public_data"]["central"]["state"] == "ok"
    assert any(c["source"] == "local" and c["valid"] for c in st["cache"]["lists"])
    # refresh while the portal rejects the key → old cache kept
    env.portal.reason_code = "30"
    rr = a.post("/api/admin/public/refresh").json()
    assert rr["results"][0]["status"] == "auth_error" and rr["results"][0]["kept_previous"]
    assert env.app.state.db.one("SELECT 1 AS x FROM public_cache WHERE cache_key='list:local:서울특별시'")
    t = a.post("/api/admin/test/public/central").json()
    assert not t["ok"] and t["code"] == "auth_error"
    env.portal.reason_code = None
    assert a.post("/api/admin/test/public/local").json()["ok"]
    # server-side daily limit → no HTTP call at all, reported as quota
    assert a.put("/api/admin/settings", json={"public_daily_limit": 1}).status_code == 200
    n = len(env.portal.calls)
    t = a.post("/api/admin/test/public/local").json()
    assert t["code"] == "quota" and len(env.portal.calls) == n


def test_public_timeout_is_reported(env_factory):
    env, _ = make(env_factory)
    orig = env.portal.handler

    def slow(request):
        raise httpx.ReadTimeout("t", request=request)
    env.portal.handler = slow
    env.app.state.public.transport = httpx.MockTransport(lambda r: env.portal.handler(r))
    t = admin(env).post("/api/admin/test/public/central").json()
    assert not t["ok"] and t["code"] == "timeout"
    env.portal.handler = orig


def test_settings_change_preserves_sessions_visits_cases(env_factory):
    env, ai = make(env_factory)
    H = env.login()
    vid = prepare(env, H)
    env.save_memo(H, vid, MEMO)
    staff = env.center("center1")
    r = env.c.post("/api/app/inquiries", headers=H, json={"idempotency_key": "inq-keep-data-0001", "visit_id": vid, "share_consent": True,
                                                          "reason": "주말 식사", "items": [{"kind": "program", "code": "L-WKND", "name": "주말 어르신 대체식 지원", "source": "local"}]})
    assert r.status_code == 200, r.text
    db = env.app.state.db
    before = {t: db.one(f"SELECT COUNT(*) AS n FROM {t}")["n"] for t in ("sessions", "visits", "memos", "cases", "analyses", "public_cache")}
    a = admin(env)
    a.put("/api/admin/settings", json={"ai_provider": "openrouter", "ai_enabled": False, "openrouter_memo_model": "anthropic/claude-haiku-5.5"})
    a.put("/api/admin/keys/openrouter", json={"value": "test-app-key"}) if sys.platform == "win32" else None
    after = {t: db.one(f"SELECT COUNT(*) AS n FROM {t}")["n"] for t in before}
    assert after["visits"] == before["visits"] and after["memos"] == before["memos"] and after["cases"] == before["cases"]
    assert after["public_cache"] == before["public_cache"] and after["sessions"] >= before["sessions"]
    assert env.c.get("/api/app/today", headers=H).status_code == 200  # caregiver session still valid
    assert staff.get("/api/center/cases?filter=pending").status_code == 200  # staff session still valid
    d = env.c.get(f"/api/app/visits/{vid}", headers=H).json()
    assert d["memo"]["text"] == MEMO
    # Android contract: meta keeps its old fields
    m = env.c.get("/api/meta").json()
    assert {"demo_mode", "now_kst", "today_kst", "server_mode", "ai", "public_data"} <= set(m)
    assert {"memo_model", "recommend_model", "key_configured", "enabled"} <= set(m["ai"]) and m["ai"]["enabled"] is False
