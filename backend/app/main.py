"""FastAPI entry point: caregiver API (/api/app), center API (/api/center), center web (/center)."""
from __future__ import annotations

import logging
import threading
from datetime import date
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from . import checklist41
from .applications import Applications
from .auth import COOKIE, AuthService, admin_user, caregiver_user, center_user, err
from .clock import Clock
from .config import Settings
from .db import DB, loads
from .evidence import EvidenceStore
from .openrouter import PROVIDER_LABEL, AIClient
from .publicdata import PublicData
from .runtime import SettingsError, SettingsStore, UsageLog
from .nfc import ensure_demo_nfc_tags
from .secretstore import SecretStore
from .seed import ensure_admin, ensure_today, seed_base
from .services import Service

log = logging.getLogger("kkudeok")
STATIC = Path(__file__).parent / "static"
# never let HTTP client libraries log full request URLs (they contain the service key)
for noisy in ("httpx", "httpcore", "urllib3"):
    logging.getLogger(noisy).setLevel(logging.WARNING)


def create_app(settings: Settings | None = None, clock: Clock | None = None, ai_transport=None, public_transport=None,
               start_sweeper: bool = True) -> FastAPI:
    settings = settings or Settings.from_env()
    clock = clock or Clock()
    db = DB(settings.database)
    evidence = EvidenceStore(clock, settings.evidence_ttl_seconds)
    usage = UsageLog(db, clock)
    ai = AIClient(settings, ai_transport, usage)
    public = PublicData(settings, db, clock, public_transport, usage)
    secrets_store = SecretStore(db, clock)
    runtime = SettingsStore(db, clock, settings, secrets_store, ai)  # applies admin-screen values (no restart needed)
    svc = Service(db, clock, settings, ai, public, evidence)
    apps = Applications(svc, settings)
    auth = AuthService(db, clock, settings)

    cred_path = settings.data_dir / "demo-credentials.txt" if settings.db_path is None else None
    seed_base(db, clock.now().date(), cred_path)
    ensure_admin(db, cred_path)
    ensure_demo_nfc_tags(db, clock.iso())  # idempotent; preserves existing assignments
    if settings.demo_mode:
        ensure_today(db, clock.now().date())
    # restart recovery: evidence lived only in memory → complete bundles need reconfirmation, partial ones may be resent
    apps.recover_after_restart()
    db.execute("UPDATE rec_jobs SET status='done', result_json=? WHERE status='running'",
               ('{"status":"model_error","message":"서버 재시작으로 중단된 비교 작업입니다. 다시 비교합니다."}',))

    app = FastAPI(title="끄덕 Kkudeok", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings, app.state.clock, app.state.db = settings, clock, db
    app.state.usage, app.state.runtime = usage, runtime
    app.state.evidence, app.state.ai, app.state.public, app.state.svc, app.state.auth, app.state.apps = evidence, ai, public, svc, auth, apps

    stop = threading.Event()
    app.state.stop_sweeper = stop

    def sweep_once():
        for cid in evidence.sweep():
            c = db.one("SELECT * FROM cases WHERE id=?", (cid,))
            if c and c["evidence_state"] in ("held", "receiving"):
                db.execute("UPDATE cases SET evidence_state='expired', updated_at=? WHERE id=?", (clock.iso(), cid))
                if c["status"] in ("pending", "reviewing"):
                    svc._set_case(cid, "reconfirm_needed", "system", "증빙 보관 시간(30분) 만료")
                elif c["status"] == "receiving":
                    svc._set_case(cid, "cancelled", "system", "자료 일부만 도착한 채 만료")
        apps.sweep()  # receiving bundles past the share-consent window (even with no part received yet)
    app.state.sweep_once = sweep_once

    if start_sweeper:
        def loop():
            while not stop.wait(15):
                try:
                    sweep_once()
                except Exception:  # pragma: no cover
                    log.exception("sweep failed")
        threading.Thread(target=loop, daemon=True, name="kkd-evidence-sweeper").start()

    @app.exception_handler(HTTPException)
    async def http_exc(request: Request, exc: HTTPException):
        d = exc.detail if isinstance(exc.detail, dict) else {"error": "error", "message": str(exc.detail)}
        return JSONResponse(d, status_code=exc.status_code, headers={"Cache-Control": "no-store"})

    @app.exception_handler(RequestValidationError)
    async def val_exc(request: Request, exc: RequestValidationError):
        return JSONResponse({"error": "invalid", "message": "요청 형식이 올바르지 않습니다."}, status_code=422)

    @app.middleware("http")
    async def headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        if request.url.path.startswith("/api") or request.url.path.startswith("/center"):
            resp.headers.setdefault("Cache-Control", "no-store")
        if request.url.path.startswith("/center"):
            resp.headers.setdefault("X-Frame-Options", "DENY")
            resp.headers.setdefault("Content-Security-Policy", "default-src 'self'; media-src 'self' blob:; img-src 'self' blob: data:; style-src 'self'; script-src 'self'; frame-ancestors 'none'")
        log.info("%s %s %s", request.method, request.url.path, resp.status_code)  # path + status only
        return resp

    async def body(request: Request) -> dict:
        try:
            b = await request.json()
        except Exception:
            raise err(422, "invalid", "JSON 본문이 필요합니다.")
        if not isinstance(b, dict):
            raise err(422, "invalid", "JSON 객체가 필요합니다.")
        return b

    # ---------------- meta / auth ----------------
    @app.get("/api/meta")
    def meta():
        return {"demo_mode": settings.demo_mode, "now_kst": clock.iso(), "today_kst": clock.today(),
                "server_mode": "local_demo" if settings.demo_mode else "live",
                "ai": {"provider": settings.ai_provider, "memo_model": settings.memo_model, "recommend_model": settings.recommend_model,
                       "key_configured": ai.key_configured, "enabled": settings.ai_enabled},
                "public_data": {"key_configured": public.key_configured}}

    @app.post("/api/auth/login")
    async def app_login(request: Request):
        b = await body(request)
        r = auth.login(str(b.get("username", "")), str(b.get("password", "")), "app")
        u = r["user"]
        return {"token": r["token"], "role": u["role"], "display_name": u["display_name"], "center_id": u["center_id"], "expires_at": r["expires_at"]}

    @app.post("/api/auth/logout")
    def app_logout(request: Request, user=Depends(caregiver_user)):
        auth.logout(request.headers["authorization"][7:])
        return {"ok": True}

    # ---------------- caregiver ----------------
    @app.get("/api/app/today")
    def today(user=Depends(caregiver_user)):
        return svc.today(user)

    @app.post("/api/app/demo/reset")
    def demo_reset(user=Depends(caregiver_user)):
        if not settings.demo_mode:
            raise err(403, "forbidden", "시연 모드에서만 가능합니다.")
        ensure_today(db, clock.now().date(), force=True)
        return svc.today(user)

    @app.post("/api/app/tags/register")
    async def tag_register(request: Request, user=Depends(caregiver_user)):
        b = await body(request)
        return svc.register_tag(user, str(b.get("uid", "")), str(b.get("client_id", "")))

    @app.post("/api/app/visits/{visit_id}/start")
    async def start(visit_id: str, request: Request, user=Depends(caregiver_user)):
        b = await body(request)
        return svc.start_visit(user, visit_id, b.get("method"), b.get("tag_uid"))

    @app.get("/api/app/visits/{visit_id}")
    def visit(visit_id: str, user=Depends(caregiver_user)):
        return svc.visit_detail(user, visit_id)

    @app.put("/api/app/visits/{visit_id}/answers/{rq_id}")
    async def answer(visit_id: str, rq_id: str, request: Request, user=Depends(caregiver_user)):
        b = await body(request)
        return svc.answer_rq(user, visit_id, rq_id, int(b.get("rq_version") or 0), str(b.get("answer", "")), b.get("share_consent") is True)

    @app.post("/api/app/visits/{visit_id}/memo")
    async def memo(visit_id: str, request: Request, user=Depends(caregiver_user)):
        b = await body(request)
        return svc.save_memo(user, visit_id, int(b.get("base_version") or 0), str(b.get("text") or ""), b.get("followup_answers") or [])

    @app.get("/api/app/visits/{visit_id}/analysis")
    def analysis(visit_id: str, user=Depends(caregiver_user)):
        svc.visit_for_caregiver(user, visit_id)
        return svc.analysis(visit_id)

    @app.put("/api/app/visits/{visit_id}/topics")
    async def topics(visit_id: str, request: Request, user=Depends(caregiver_user)):
        b = await body(request)
        return svc.set_topics(user, visit_id, int(b.get("memo_version") or 0), int(b.get("override_version") or 0), b.get("topics") or [])

    @app.get("/api/app/visits/{visit_id}/welfare")
    def welfare(visit_id: str, user=Depends(caregiver_user)):
        return svc.welfare(user, visit_id)

    @app.put("/api/app/visits/{visit_id}/field-status")
    async def field_status(visit_id: str, request: Request, user=Depends(caregiver_user)):
        b = await body(request)
        return svc.set_field_status(user, visit_id, str(b.get("target_key", "")), str(b.get("answer", "")))

    @app.post("/api/app/visits/{visit_id}/deferrals")
    async def deferrals(visit_id: str, request: Request, user=Depends(caregiver_user)):
        b = await body(request)
        sd = b.get("stop_days")
        return svc.deferral(user, visit_id, str(b.get("target_key", "")), str(b.get("action", "")), int(sd) if sd is not None else None)

    @app.put("/api/app/visits/{visit_id}/checklist/{item_no}")
    async def checklist(visit_id: str, item_no: int, request: Request, user=Depends(caregiver_user)):
        b = await body(request)
        return svc.checklist_set(user, visit_id, item_no, str(b.get("evidence_key", "")), str(b.get("state", "")))

    @app.get("/api/app/programs/search")
    def program_search(visit_id: str, q: str = "", user=Depends(caregiver_user)):
        return svc.search_programs(user, visit_id, q)

    @app.get("/api/app/checklist/search")
    def checklist_search(visit_id: str, q: str = "", user=Depends(caregiver_user)):
        v = svc.visit_for_caregiver(user, visit_id)
        c = db.one("SELECT * FROM clients WHERE id=?", (v["client_id"],))
        return {"items": checklist41.search(q, {"sido": c["sido"], "sigungu": c["sigungu"], "age": c["age"]}),
                "note": "근거 없이 직접 찾아본 항목입니다(자동 추천 아님)."}

    @app.get("/api/app/visits/{visit_id}/guide")
    def guide(visit_id: str, target: str, user=Depends(caregiver_user)):
        return svc.guide(user, visit_id, target)

    @app.put("/api/app/visits/{visit_id}/guide/docs")
    async def guide_doc(visit_id: str, request: Request, user=Depends(caregiver_user)):
        return svc.set_doc_state(user, visit_id, await body(request))

    @app.get("/api/app/visits/{visit_id}/guardian-notice")
    def guardian_get(visit_id: str, target: str, user=Depends(caregiver_user)):
        return svc.guardian_notice(user, visit_id, target)

    @app.post("/api/app/visits/{visit_id}/guardian-notice")
    async def guardian_post(visit_id: str, request: Request, user=Depends(caregiver_user)):
        return svc.guardian_update(user, visit_id, await body(request))

    @app.post("/api/app/inquiries")
    async def inquiries(request: Request, user=Depends(caregiver_user)):
        return svc.create_inquiry(user, await body(request))

    @app.post("/api/app/recheck-requests")
    async def recheck(request: Request, user=Depends(caregiver_user)):
        return svc.create_inquiry(user, await body(request), ctype="recheck")

    @app.get("/api/app/submissions/by-key/{key}")
    def by_key(key: str, user=Depends(caregiver_user)):
        return svc.by_key(user, key)

    @app.post("/api/app/applications")
    async def app_init(request: Request, user=Depends(caregiver_user)):
        return apps.init(user, await body(request))

    @app.put("/api/app/applications/{case_id}/parts/{kind}")
    async def app_part(case_id: str, kind: str, request: Request, user=Depends(caregiver_user)):
        return await apps.put_part(user, case_id, kind, request)

    @app.post("/api/app/cases/{case_id}/actions")
    async def case_action(case_id: str, request: Request, user=Depends(caregiver_user)):
        b = await body(request)
        return svc.case_action_app(user, case_id, str(b.get("action", "")))

    @app.get("/api/app/visits/{visit_id}/cases")
    def visit_cases(visit_id: str, user=Depends(caregiver_user)):
        return {"items": svc.visit_cases(user, visit_id)}

    @app.post("/api/app/visits/{visit_id}/end")
    async def end(visit_id: str, request: Request, user=Depends(caregiver_user)):
        b = await body(request)
        return svc.end_visit(user, visit_id, b.get("method"), b.get("tag_uid"))

    @app.post("/api/app/visits/{visit_id}/care-record")
    async def care(visit_id: str, request: Request, user=Depends(caregiver_user)):
        return svc.care_record(user, visit_id, await body(request))

    @app.get("/api/app/diagnostics/{job_id}")
    def diagnostics(job_id: str, user=Depends(caregiver_user)):
        if not settings.demo_mode:
            raise err(403, "forbidden", "시연 모드에서만 볼 수 있습니다.")
        j = db.one("SELECT j.* FROM rec_jobs j JOIN visits v ON v.id=j.visit_id WHERE j.id=? AND v.caregiver_id=?", (job_id, user["id"]))
        if not j:
            raise err(404, "not_found", "찾을 수 없습니다.")
        return {"job_id": j["id"], "status": j["status"], "created_at": j["created_at"], "finished_at": j["finished_at"],
                "diagnostics": loads(j["diagnostics_json"], {}), "ai_calls": [c for c in ai.calls[-50:]]}

    # ---------------- center API ----------------
    @app.post("/api/center/login")
    async def center_login(request: Request):
        b = await body(request)
        r = auth.login(str(b.get("username", "")), str(b.get("password", "")), "web")
        resp = JSONResponse({"csrf": r["csrf"], "display_name": r["user"]["display_name"], "is_admin": bool(r["user"].get("is_admin"))})
        resp.set_cookie(COOKIE, r["token"], httponly=True, samesite="strict", secure=request.url.scheme == "https",
                        max_age=settings.session_hours * 3600, path="/")
        return resp

    @app.post("/api/center/logout")
    def center_logout(request: Request, user=Depends(center_user)):
        auth.logout(request.cookies.get(COOKIE, ""))
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(COOKIE, path="/")
        return resp

    @app.get("/api/center/session")
    def center_session(request: Request, user=Depends(center_user)):
        return {"display_name": user["display_name"], "csrf": request.state.session["csrf"], "center_id": user["center_id"],
                "now_kst": clock.iso(), "ai_key_configured": ai.key_configured, "is_admin": bool(user.get("is_admin"))}

    @app.get("/api/center/cases")
    def center_cases(filter: str | None = None, user=Depends(center_user)):
        return {"items": svc.center_cases(user, filter)}

    @app.get("/api/center/cases/{case_id}")
    def center_case(case_id: str, user=Depends(center_user)):
        return svc.center_case_detail(user, case_id)

    @app.get("/api/center/cases/{case_id}/attachments/{kind}")
    def attachment(case_id: str, kind: str, user=Depends(center_user)):
        c = svc.case_for_center(user, case_id)
        svc._refresh_evidence_state(c)
        got = evidence.get(case_id, kind)
        if not got:
            raise err(410, "expired", "자료가 없거나 보관 시간이 지나 폐기되었습니다.")
        data, mime = got
        return Response(content=data, media_type=mime, headers={"Cache-Control": "no-store, max-age=0", "Pragma": "no-cache",
                                                               "Content-Disposition": "inline", "X-Content-Type-Options": "nosniff"})

    @app.post("/api/center/cases/{case_id}/attachments/delete")
    def attachment_delete(case_id: str, user=Depends(center_user)):
        return svc.center_delete_attachments(user, case_id)

    @app.post("/api/center/cases/{case_id}/review")
    async def review(case_id: str, request: Request, user=Depends(center_user)):
        b = await body(request)
        return svc.center_review(user, case_id, str(b.get("action", "")), str(b.get("note") or ""))

    @app.post("/api/center/cases/{case_id}/ai-draft")
    def ai_draft(case_id: str, user=Depends(center_user)):
        return svc.center_ai_draft(user, case_id)

    @app.get("/api/center/tags")
    def center_tags(user=Depends(center_user)):
        return {"items": svc.center_tags(user), "note": "시연용 실물 NFC 태그 배정 · 공단 인증 아님 · 사용자 인증을 대신하지 않음"}

    @app.put("/api/center/tags/{uid}")
    async def center_tag_put(uid: str, request: Request, user=Depends(admin_user)):
        b = await body(request)
        return svc.center_tag_assign(user, uid, str(b.get("client_id") or ""), b.get("force") is True)

    @app.delete("/api/center/tags/{uid}")
    def center_tag_delete(uid: str, user=Depends(admin_user)):
        return svc.center_tag_delete(user, uid)

    @app.get("/api/center/clients")
    def center_clients(user=Depends(center_user)):
        return {"items": svc.center_clients(user)}

    @app.get("/api/center/clients/{client_id}")
    def center_client(client_id: str, user=Depends(center_user)):
        return svc.center_client(user, client_id)

    @app.put("/api/center/clients/{client_id}/reply")
    async def reply(client_id: str, request: Request, user=Depends(center_user)):
        return svc.save_reply(user, client_id, await body(request))

    @app.put("/api/center/clients/{client_id}/required-questions")
    async def rqs(client_id: str, request: Request, user=Depends(center_user)):
        b = await body(request)
        svc.set_required_questions(user, client_id, b.get("qtypes") or [])
        return svc.center_client(user, client_id)

    @app.post("/api/center/clients/{client_id}/ledger")
    async def ledger_add(client_id: str, request: Request, user=Depends(center_user)):
        return svc.ledger_add(user, client_id, await body(request))

    @app.patch("/api/center/ledger/{entry_id}")
    async def ledger_patch(entry_id: str, request: Request, user=Depends(center_user)):
        return svc.ledger_patch(user, entry_id, await body(request))

    from .ledger_import import commit_rows, parse_upload

    @app.post("/api/center/ledger/import/preview")
    async def import_preview(request: Request, filename: str = "", sheet: str | None = None, header_row: int = 1,
                             encoding: str = "auto", user=Depends(center_user)):
        buf = bytearray()
        async for chunk in request.stream():
            buf += chunk
            if len(buf) > 5 * 1024 * 1024:
                raise err(413, "too_large", "5MB 이하 파일만 가져올 수 있습니다.")
        return parse_upload(bytes(buf), filename, sheet, header_row, encoding)

    @app.post("/api/center/ledger/import/commit")
    async def import_commit(request: Request, user=Depends(center_user)):
        b = await body(request)
        return commit_rows(svc, user, b.get("rows") or [])

    # ---------------- system settings (admin only: center web session + is_admin + CSRF) ----------------
    def _status_view() -> dict:
        def last(p):
            ok, any_ = usage.last(p, True), usage.last(p)
            return {"last_ok_at": ok["at"] if ok else None, "last": any_}
        ai_last = last(settings.ai_provider)
        ai_state = ("disabled" if not settings.ai_enabled else "no_key" if not ai.key_configured
                    else "unknown" if not ai_last["last"] else "ok" if ai_last["last"]["ok"] else "error")
        pub = {}
        for src in ("central", "local"):
            p = "public_" + src
            l = last(p)
            pub[src] = {"state": "no_key" if not public.key_configured else "unknown" if not l["last"] else "ok" if l["last"]["ok"] else "error",
                        "today_requests": usage.count_today(p), "daily_limit": settings.public_daily_limit,
                        "last_success": public.last_ok(src), "last": l["last"]}
        return {"server": {"ok": True, "now_kst": clock.iso(), "mode": "local_demo" if settings.demo_mode else "live"},
                "ai": {"state": ai_state, "provider": settings.ai_provider, "provider_label": PROVIDER_LABEL[settings.ai_provider],
                       "enabled": settings.ai_enabled, "last_ok_at": ai_last["last_ok_at"], "last": ai_last["last"]},
                "public_data": pub, "cache": public.cache_status(), "usage": usage.summary(), "recent_errors": usage.recent_errors(20),
                "cost_note": "OpenRouter 비용은 응답에 담긴 실제 청구액입니다. OpenAI는 응답에 비용이 없어, 단가가 확인된 모델만 공식 단가표로 계산한 추정액을 따로 표시합니다. 공공데이터포털은 무료(호출 수만 집계)입니다."}

    @app.get("/api/admin/settings")
    def admin_settings(user=Depends(admin_user)):
        return {"settings": runtime.view(), "status": _status_view()}

    @app.put("/api/admin/settings")
    async def admin_settings_put(request: Request, user=Depends(admin_user)):
        b = await body(request)
        try:
            runtime.update(b, user["username"])
        except SettingsError as e:
            raise err(422, "invalid", str(e))
        return {"settings": runtime.view(), "status": _status_view()}

    @app.put("/api/admin/keys/{name}")
    async def admin_key_put(name: str, request: Request, user=Depends(admin_user)):
        b = await body(request)
        try:
            runtime.put_key(name, str(b.get("value") or ""), user["username"])
        except SettingsError as e:
            raise err(422, "invalid", str(e))
        return {"settings": runtime.view()}

    @app.delete("/api/admin/keys/{name}")
    def admin_key_delete(name: str, user=Depends(admin_user)):
        try:
            runtime.delete_key(name, user["username"])
        except SettingsError as e:
            raise err(422, "invalid", str(e))
        return {"settings": runtime.view()}

    @app.post("/api/admin/test/ai")
    async def admin_test_ai(request: Request, user=Depends(admin_user)):
        b = await body(request)
        provider = b.get("provider") or settings.ai_provider
        if provider not in PROVIDER_LABEL:
            raise err(422, "invalid", "공급자는 openai 또는 openrouter 입니다.")
        billed = b.get("billed") is True
        r = ai.test_connection(provider, billed=billed)
        r["billing_note"] = ("실제 생성 요청 1회를 보냈습니다. 소량의 토큰 요금이 청구됩니다." if r.get("billed")
                             else "모델 목록·조회 API만 사용했습니다. 토큰을 쓰지 않아 요금이 청구되지 않습니다.")
        return r

    @app.post("/api/admin/test/public/{source}")
    def admin_test_public(source: str, user=Depends(admin_user)):
        if source not in ("central", "local"):
            raise err(404, "not_found", "central 또는 local 입니다.")
        r = public.test_connection(source)
        r["billing_note"] = "공공데이터포털은 요금이 없습니다. 이 확인은 일일 호출 수에 1회(실패 시 재시도 포함) 포함됩니다."
        return r

    @app.post("/api/admin/public/refresh")
    def admin_public_refresh(user=Depends(admin_user)):
        r = public.refresh()
        r["status"] = _status_view()
        return r

    # ---------------- center web ----------------
    @app.get("/center")
    def center_index():
        return FileResponse(STATIC / "center" / "index.html", headers={"Cache-Control": "no-store"})

    @app.get("/")
    def root():
        return RedirectResponse("/center")

    app.mount("/center/static", StaticFiles(directory=STATIC / "center"), name="center-static")

    @app.on_event("shutdown")
    def _shutdown():
        stop.set()

    return app


app = None


def get_app() -> FastAPI:
    global app
    if app is None:
        app = create_app()
    return app
