"""실제 연동 확인 (명시적 실행 전용, 과금 발생 가능).

필요: 앱 전용 KKUDEOK_OPENROUTER_API_KEY, PUBLIC_DATA_API_KEY (backend/.env 또는 환경변수).
개발용 OPENROUTER_API_KEY / ANTHROPIC_AUTH_TOKEN 은 절대 쓰지 않습니다.

    backend\\.venv\\Scripts\\python tests\\live_check.py --yes

가상 데이터만 사용합니다. 메모에는 사업명·코드를 넣지 않습니다. 결과를 미리 정하거나 억지로 채우지 않습니다.
실제 목록·상세 조회 → 실제 추천 모델 1회 종단 흐름 → (후보가 있으면) 허락된 센터 문의 → 센터 회신 → 다음 방문 인계까지 확인하고
비식별 요약을 docs/live-check-result.json 에 남깁니다.
"""
from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.auth import hash_password  # noqa: E402
from app.clock import Clock  # noqa: E402
from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

MEMO = "도시락은 월·수·금에 오는데 토요일과 일요일에는 점심을 거르세요. 혼자 계실 때가 많아 밤에 적적하다고 하심."


def main() -> int:
    if "--yes" not in sys.argv:
        print("실제 OpenRouter·공공데이터 호출이 발생합니다. 실행하려면 --yes 를 붙이세요.")
        return 2
    base = Settings.from_env()
    if not base.openrouter_key or not base.public_data_key:
        print("OpenRouter 실제 추천 미검증: KKUDEOK_OPENROUTER_API_KEY 또는 PUBLIC_DATA_API_KEY 가 없습니다.")
        return 3
    tmp = Path(tempfile.mkdtemp(prefix="kkd-live-"))
    s = Settings(ai_provider="openrouter", openrouter_key=base.openrouter_key, public_data_key=base.public_data_key,
                 memo_model=base.openrouter_memo_model, recommend_model=base.openrouter_recommend_model,
                 data_dir=tmp, db_path=tmp / "live.db", demo_mode=True)
    app = create_app(s, Clock(), start_sweeper=False)
    pw = "live-" + tmp.name
    app.state.db.execute("UPDATE users SET pw_hash=?", (hash_password(pw),))
    c = TestClient(app)
    H = {"Authorization": "Bearer " + c.post("/api/auth/login", json={"username": "caregiver1", "password": pw}).json()["token"]}
    today = c.get("/api/app/today", headers=H).json()
    vid = next(v["visit_id"] for v in today["visits"] if v["client"]["name"] == "이영희")
    c.post(f"/api/app/visits/{vid}/start", headers=H, json={"method": "demo", "tag_uid": "DEMO-D-1002"})
    c.post(f"/api/app/visits/{vid}/memo", headers=H, json={"base_version": 0, "text": MEMO})
    app.state.svc.jobs.drain(timeout=900)
    w = c.get(f"/api/app/visits/{vid}/welfare", headers=H).json()
    app.state.svc.jobs.drain(timeout=900)
    w = c.get(f"/api/app/visits/{vid}/welfare", headers=H).json()
    ai = w["ai"]
    diag = c.get(f"/api/app/diagnostics/{ai['job_id']}", headers=H).json()
    result = {
        "at": datetime.now().isoformat(timespec="seconds"), "memo_model": s.memo_model, "recommend_model": s.recommend_model,
        "data_basis": ai.get("data_basis"), "status": ai["status"], "message": ai.get("message"), "counts": ai.get("counts"),
        "diagnostics": diag["diagnostics"], "real_model_call_success": any(b.get("ok") for b in diag["diagnostics"].get("batches", [])),
        "candidates": [{"code": x["code"], "name": x["name"], "source": x["source"], "evidence": x["evidence"],
                        "conditions": x["conditions"], "detail_fetched_at": x.get("detail_fetched_at")} for x in ai["candidates"]],
        "extra_check": [{"code": x["code"], "name": x["name"]} for x in ai["extra_check"]],
        "valid_candidate_found": bool(ai["candidates"]), "center_link_success": False, "handover_success": False,
    }
    pick = (ai["candidates"] or [None])[0]
    if pick:
        r = c.post("/api/app/inquiries", headers=H, json={"idempotency_key": "live-inq-" + tmp.name, "visit_id": vid, "share_consent": True,
                                                       "items": [{"kind": "program", "code": pick["code"], "name": pick["name"], "source": pick["source"]}],
                                                       "reason": "실연동 검증(가상 데이터)"})
        cc = TestClient(app)
        rr = cc.post("/api/center/login", json={"username": "center1", "password": pw}).json()
        cc.headers["X-CSRF-Token"] = rr["csrf"]
        d = cc.get(f"/api/center/cases/{r.json()['case_id']}").json()
        result["center_link_success"] = d["items"][0]["code"] == pick["code"] and d["items"][0]["name"] == pick["name"]
        cl = cc.get("/api/center/clients/cl-lee").json()
        cc.put("/api/center/clients/cl-lee/reply", json={"base_version": (cl["reply"] or {}).get("version", 0),
                                                         "text": f"{pick['name']}({pick['code']}) 확인 중입니다.", "status": "saved"})
        # finish & start next visit for the same elder is not seeded for 이영희; verify via handover queue
        ho = app.state.db.one("SELECT COUNT(*) n FROM handover WHERE client_id='cl-lee' AND kind='reply' AND delivered_visit_id IS NULL")["n"]
        result["handover_success"] = ho == 1
    out = ROOT / "docs" / "live-check-result.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("status", "counts", "real_model_call_success", "valid_candidate_found", "center_link_success")},
                     ensure_ascii=False, indent=2))
    print("기록:", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
