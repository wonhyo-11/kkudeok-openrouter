"""Shared fixtures: temp DB, fake clock, mock public-data portal and mock OpenRouter (external boundaries only)."""
from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from xml.sax.saxutils import escape

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import publicdata  # noqa: E402
from app.auth import hash_password  # noqa: E402
from app.clock import KST, FakeClock  # noqa: E402
from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

PW = "test-only-" + "x7Qp2"  # set per test DB; never shipped


def prog(code, name, summary="", source="local", sido="서울특별시", sigungu="", life="노년", targets="", dept="", end="",
         target="", criteria="", benefit="", apply="동주민센터 방문 신청", link="https://www.bokjiro.go.kr/"):
    return {"code": code, "name": name, "summary": summary, "source": source, "sido": sido, "sigungu": sigungu, "life": life,
            "targets": targets, "dept": dept, "end": end,
            "detail": {"target": target, "criteria": criteria, "benefit": benefit, "apply": apply, "link": link}}


class MockPortal:
    """Imitates the four B554287 endpoints with real pagination (pageNo/numOfRows/totalCount)."""

    def __init__(self, central=None, local=None):
        self.central = central or []
        self.local = local or {}  # sido -> [prog]
        self.fail_pages: dict[tuple[str, int], int] = {}  # (kind, page) -> http status
        self.result_code: str | None = None
        self.reason_code: str | None = None
        self.missing_detail: set[str] = set()
        self.detail_override: dict[str, dict] = {}
        self.calls: list[dict] = []

    def _item(self, p, kind):
        tags = {"servId": p["code"], "servNm": p["name"], "servDgst": p["summary"], "servDtlLink": p["detail"]["link"]}
        if kind == "central":
            tags.update({"jurMnofNm": "보건복지부", "jurOrgNm": p["dept"], "lifeArray": p["life"], "trgterIndvdlArray": p["targets"]})
        else:
            tags.update({"ctpvNm": p["sido"], "sggNm": p["sigungu"], "bizChrDeptNm": p["dept"], "lifeNmArray": p["life"],
                         "trgterIndvdlNmArray": p["targets"], "enfcEndYmd": p["end"]})
        return "<servList>" + "".join(f"<{k}>{escape(v or '')}</{k}>" for k, v in tags.items()) + "</servList>"

    def handler(self, request: httpx.Request) -> httpx.Response:
        u = urlparse(str(request.url))
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        assert "serviceKey" in q
        path = u.path
        kind = "central" if "NationalWelfare" in path else "local"
        detail = path.endswith("detailedV001") or path.endswith("LcgvWelfaredetailed")
        self.calls.append({"raw_query": u.query, "kind": kind, "detail": detail, "page": q.get("pageNo"), "servId": q.get("servId"), "ctpvNm": q.get("ctpvNm"),
                           "keys": sorted(q)})
        if self.reason_code:
            return httpx.Response(200, content=f"<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE ERROR</errMsg><returnReasonCode>{self.reason_code}</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>".encode())
        if detail:
            code = q["servId"]
            allp = self.central + [p for v in self.local.values() for p in v]
            p = next((x for x in allp if x["code"] == code), None)
            if not p or code in self.missing_detail:
                return httpx.Response(200, content=b"<wantedDtl><resultCode>0</resultCode></wantedDtl>")
            d = {**p["detail"], **self.detail_override.get(code, {})}
            tag_t = "tgtrDtlCn" if kind == "central" else "sprtTrgtCn"
            body = (f"<wantedDtl><resultCode>0</resultCode><servId>{escape(d.get('code', code))}</servId><servNm>{escape(d.get('name', p['name']))}</servNm>"
                    f"<{tag_t}>{escape(d['target'])}</{tag_t}><slctCritCn>{escape(d['criteria'])}</slctCritCn><alwServCn>{escape(d['benefit'])}</alwServCn>"
                    f"<aplyMtdCn>{escape(d['apply'])}</aplyMtdCn><servDtlLink>{escape(d['link'])}</servDtlLink>"
                    f"<ctpvNm>{escape(p['sido'])}</ctpvNm><sggNm>{escape(p['sigungu'])}</sggNm></wantedDtl>")
            return httpx.Response(200, content=body.encode())
        page, rows = int(q["pageNo"]), int(q["numOfRows"])
        st = self.fail_pages.get((kind, page))
        if st:
            return httpx.Response(st, content=b"error")
        data = self.central if kind == "central" else self.local.get(q.get("ctpvNm"), [])
        chunk = data[(page - 1) * rows: page * rows]
        rc = self.result_code or "0"
        body = (f"<wantedList><totalCount>{len(data)}</totalCount><pageNo>{page}</pageNo><numOfRows>{rows}</numOfRows>"
                f"<resultCode>{rc}</resultCode><resultMessage>SUCCESS</resultMessage>" + "".join(self._item(p, kind) for p in chunk) + "</wantedList>")
        return httpx.Response(200, content=body.encode())


class MockOpenRouter:
    def __init__(self):
        self.models = {"anthropic/claude-haiku-5.5": ["structured_outputs", "response_format"],
                       "anthropic/claude-sonnet-5.5": ["structured_outputs", "response_format"]}
        self.memo_fn = lambda payload: {"topics": [], "summary": "", "followup_questions": [], "next_visit_notes": [], "special_note": ""}
        self.recommend_fn = lambda payload: {"matches": []}
        self.condition_fn = lambda payload: {"conditions": []}
        self.draft_fn = lambda payload: {"checklist": ["사유 확인"], "easy_notice": "센터가 확인 중이에요.", "reply_draft": "확인 후 다음 방문 때 알려 드릴게요."}
        self.status_override: dict[str, int] = {}
        self.raw_override: dict[str, str] = {}
        self.timeout_purposes: set[str] = set()
        self.requests: list[dict] = []
        self.fail_batch_index: set[int] = set()
        self._rec_count = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer test-app-key"
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": k, "supported_parameters": v} for k, v in self.models.items()]})
        body = json.loads(request.content)
        name = body["response_format"]["json_schema"]["name"]
        payload = json.loads(body["messages"][1]["content"])
        self.requests.append({"schema": name, "model": body["model"], "payload": payload, "system": body["messages"][0]["content"],
                              "strict": body["response_format"]["json_schema"]["strict"]})
        if name in self.timeout_purposes:
            raise httpx.ReadTimeout("timeout", request=request)
        if name in self.status_override:
            return httpx.Response(self.status_override[name], json={"error": {"message": "x"}})
        if name == "program_matches":
            idx = self._rec_count
            self._rec_count += 1
            if idx in self.fail_batch_index:
                return httpx.Response(500, json={"error": "boom"})
        if name in self.raw_override:
            return httpx.Response(200, json={"choices": [{"message": {"content": self.raw_override[name]}}]})
        fn = {"memo_analysis": self.memo_fn, "program_matches": self.recommend_fn, "condition_review": self.condition_fn,
              "center_draft": self.draft_fn}[name]
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(fn(payload), ensure_ascii=False)}}]})

    def program_requests(self):
        return [r for r in self.requests if r["schema"] == "program_matches"]

    def sent_codes(self):
        return {(p["source"], p["code"]) for r in self.program_requests() for p in r["payload"]["programs"]}


class Env:
    def __init__(self, portal: MockPortal | None = None, ai: MockOpenRouter | None = None, ai_key=True, pd_key=True,
                 start=None, page_size=3, batch_size=4, demo=True, provider="openrouter", openai_key="", db_path=None):
        self.tmp = Path(tempfile.mkdtemp(prefix="kkd-test-"))
        self.portal = portal or MockPortal()
        self.ai = ai or MockOpenRouter()
        publicdata.PAGE_SIZE = page_size
        self.settings = Settings(openrouter_key="test-app-key" if ai_key else "", public_data_key="TEST%2BKEY%3D%3D" if pd_key else "",
                                 data_dir=self.tmp, db_path=db_path or (self.tmp / "t.db"), batch_size=batch_size, demo_mode=demo,
                                 ai_provider=provider, openai_key=openai_key)
        self.clock = FakeClock(start or datetime(2026, 12, 18, 8, 30, tzinfo=KST))
        self.app = create_app(self.settings, self.clock, httpx.MockTransport(self.ai.handler), httpx.MockTransport(self.portal.handler),
                              start_sweeper=False)
        self.app.state.db.execute("UPDATE users SET pw_hash=?", (hash_password(PW),))
        self.c = TestClient(self.app)
        self.svc = self.app.state.svc

    def login(self, username="caregiver1") -> dict:
        r = self.c.post("/api/auth/login", json={"username": username, "password": PW})
        assert r.status_code == 200, r.text
        return {"Authorization": "Bearer " + r.json()["token"]}

    def center(self, username="center1") -> TestClient:
        c = TestClient(self.app)
        r = c.post("/api/center/login", json={"username": username, "password": PW})
        assert r.status_code == 200, r.text
        c.headers["X-CSRF-Token"] = r.json()["csrf"]
        return c

    def visit_id(self, H, client_name, start="") -> str:
        t = self.c.get("/api/app/today", headers=H).json()
        return next(v["visit_id"] for v in t["visits"] if v["client"]["name"] == client_name and v["sched_start"].startswith(start))

    def tag(self, client_id) -> str:
        return self.app.state.db.one("SELECT uid FROM tags WHERE client_id=? AND kind='demo'", (client_id,))["uid"]

    def start(self, H, vid):
        v = self.app.state.db.one("SELECT client_id FROM visits WHERE id=?", (vid,))
        r = self.c.post(f"/api/app/visits/{vid}/start", headers=H, json={"method": "demo", "tag_uid": self.tag(v["client_id"])})
        assert r.status_code == 200, r.text
        return r.json()

    def save_memo(self, H, vid, text, base=None):
        if base is None:
            a = self.c.get(f"/api/app/visits/{vid}", headers=H).json()
            base = a["memo"]["version"] if a["memo"] else 0
        r = self.c.post(f"/api/app/visits/{vid}/memo", headers=H, json={"base_version": base, "text": text})
        assert r.status_code == 200, r.text
        self.svc.jobs.drain()
        return r.json()

    def welfare(self, H, vid):
        r = self.c.get(f"/api/app/visits/{vid}/welfare", headers=H)
        assert r.status_code == 200, r.text
        self.svc.jobs.drain()
        r = self.c.get(f"/api/app/visits/{vid}/welfare", headers=H)
        return r.json()

    def answer_all(self, H, vid, answer="확인 못함", share=False):
        d = self.c.get(f"/api/app/visits/{vid}", headers=H).json()
        for q in d["required_questions"]:
            r = self.c.put(f"/api/app/visits/{vid}/answers/{q['rq_id']}", headers=H,
                           json={"rq_version": q["rq_version"], "answer": answer if answer in q["options"] else "확인 못함", "share_consent": share})
            assert r.status_code == 200, r.text

    def finish(self, H, vid, minutes=None):
        self.answer_all(H, vid)
        v = self.app.state.db.one("SELECT client_id FROM visits WHERE id=?", (vid,))
        r = self.c.post(f"/api/app/visits/{vid}/end", headers=H, json={"method": "demo", "tag_uid": self.tag(v["client_id"])})
        assert r.status_code == 200, r.text
        return r


@pytest.fixture
def env_factory():
    made = []

    def make(**kw):
        e = Env(**kw)
        made.append(e)
        return e
    yield make
    for e in made:
        e.svc.jobs.drain()
        e.app.state.db.close()


def matcher(rule):
    """Build a mock 'model' that selects programs present in THIS batch's rows by a predicate over (row, records).
    rule(row, records) -> (record_index, evidence, reason, missing) | None. Never invents codes."""
    def fn(payload):
        out = []
        for row in payload["programs"]:
            hit = rule(row, payload["records"])
            if hit:
                rec, ev, reason, missing = hit
                out.append({"source": row["source"], "code": row["code"], "name": row["name"], "record": rec, "evidence": ev,
                            "reason": reason, "missing_facts": missing})
        return {"matches": out}
    return fn


def find_quote(records, needle):
    for r in records:
        if needle in r["text"]:
            return r["record"]
    return None
