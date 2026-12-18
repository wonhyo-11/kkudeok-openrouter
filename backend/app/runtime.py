"""Admin-editable runtime settings (no restart) + API usage/error accounting.

Settings changes only touch the in-memory Settings object, the `app_settings`/`secrets` tables and caches of model
lists. Visits, sessions, cases, memos and analyses are never reset by a settings change.
"""
from __future__ import annotations

import logging
import re
import threading

from .config import PROVIDERS
from .db import dumps, loads
from .secretstore import SecretError

log = logging.getLogger("kkudeok.runtime")

MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}$")
MODEL_FIELDS = ("openai_memo_model", "openai_recommend_model", "openrouter_memo_model", "openrouter_recommend_model")
SECRET_FIELD = {"openai": "openai_key", "openrouter": "openrouter_key", "public_data": "public_data_key"}
PUBLIC_PROVIDERS = ("public_central", "public_local")


class SettingsError(Exception):
    pass


class UsageLog:
    """One row per external request (AI or public-data page). Metadata only: no prompts, responses, URLs or keys."""

    def __init__(self, db, clock):
        self.db, self.clock = db, clock

    def record(self, *, provider: str, purpose: str, model: str | None = None, ok: bool, code: str | None = None,
               http_status: int | None = None, input_tokens: int = 0, output_tokens: int = 0, cost_usd: float | None = None,
               cost_kind: str | None = None, billed: bool = False, message: str = "") -> None:
        self.db.execute(
            "INSERT INTO api_calls(at,kst_date,provider,purpose,model,ok,code,http_status,input_tokens,output_tokens,cost_usd,cost_kind,billed,message) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (self.clock.iso(), self.clock.today(), provider, purpose, model, 1 if ok else 0, code, http_status,
             int(input_tokens or 0), int(output_tokens or 0), cost_usd, cost_kind, 1 if billed else 0, (message or "")[:200]))

    def count_today(self, provider: str) -> int:
        r = self.db.one("SELECT COUNT(*) AS n FROM api_calls WHERE kst_date=? AND provider=?", (self.clock.today(), provider))
        return r["n"] if r else 0

    def last(self, provider: str, ok: bool | None = None) -> dict | None:
        q = "SELECT at, ok, code, http_status, message, purpose, model FROM api_calls WHERE provider=?"
        args: list = [provider]
        if ok is not None:
            q += " AND ok=?"
            args.append(1 if ok else 0)
        return self.db.one(q + " ORDER BY id DESC LIMIT 1", args)

    def recent_errors(self, limit: int = 20) -> list[dict]:
        return self.db.all("SELECT at, provider, purpose, model, code, http_status, message FROM api_calls WHERE ok=0 "
                           "ORDER BY id DESC LIMIT ?", (limit,))

    def summary(self) -> list[dict]:
        rows = self.db.all(
            "SELECT provider, "
            " SUM(CASE WHEN kst_date=? THEN 1 ELSE 0 END) AS today_requests,"
            " COUNT(*) AS total_requests, SUM(ok) AS ok_requests, SUM(billed) AS billed_requests,"
            " SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens,"
            " SUM(CASE WHEN cost_kind='reported' THEN cost_usd ELSE 0 END) AS cost_reported,"
            " SUM(CASE WHEN cost_kind='estimated' THEN cost_usd ELSE 0 END) AS cost_estimated,"
            " SUM(CASE WHEN billed=1 AND cost_usd IS NULL THEN 1 ELSE 0 END) AS cost_unknown_requests "
            "FROM api_calls GROUP BY provider ORDER BY provider", (self.clock.today(),))
        for r in rows:
            for k in ("cost_reported", "cost_estimated"):
                r[k] = round(r[k], 6) if r[k] else None
        return rows


class SettingsStore:
    def __init__(self, db, clock, settings, secrets, ai=None):
        self.db, self.clock, self.settings, self.secrets, self.ai = db, clock, settings, secrets, ai
        self._lock = threading.Lock()
        # values that came from the constructor/.env; used as fallback when an admin-registered key is deleted
        self._base_keys = {n: getattr(settings, f) for n, f in SECRET_FIELD.items()}
        self.load()

    # ---------------- load / apply ----------------
    def load(self) -> None:
        with self._lock:
            rows = {r["k"]: loads(r["v"]) for r in self.db.all("SELECT k, v FROM app_settings")}
            s = self.settings
            if rows.get("ai_provider") in PROVIDERS:
                s.ai_provider = rows["ai_provider"]
            for f in MODEL_FIELDS:
                if isinstance(rows.get(f), str) and MODEL_RE.match(rows[f]):
                    setattr(s, f, rows[f])
            if isinstance(rows.get("ai_enabled"), bool):
                s.ai_enabled = rows["ai_enabled"]
            if isinstance(rows.get("public_daily_limit"), int):
                s.public_daily_limit = rows["public_daily_limit"]
            s.apply_provider()
            for name, field in SECRET_FIELD.items():
                stored = self.secrets.get(name)
                setattr(s, field, stored or self._base_keys[name])
        if self.ai is not None:
            self.ai.invalidate()

    def key_source(self, name: str) -> str:
        if self.secrets.status(name)["registered"]:
            return "admin"
        return "env" if self._base_keys[name] else "none"

    # ---------------- mutations ----------------
    def update(self, changes: dict, actor: str) -> None:
        clean: dict = {}
        for k, v in changes.items():
            if k == "ai_provider":
                if v not in PROVIDERS:
                    raise SettingsError("AI 공급자는 openai 또는 openrouter만 고를 수 있습니다.")
                clean[k] = v
            elif k in MODEL_FIELDS:
                v = str(v or "").strip()
                if not MODEL_RE.match(v):
                    raise SettingsError("모델 ID 형식이 올바르지 않습니다(영문·숫자·./-_:@ 만, 128자 이내).")
                clean[k] = v
            elif k == "ai_enabled":
                if not isinstance(v, bool):
                    raise SettingsError("AI 사용 여부는 true/false 입니다.")
                clean[k] = v
            elif k == "public_daily_limit":
                if not isinstance(v, int) or isinstance(v, bool) or not (1 <= v <= 1_000_000):
                    raise SettingsError("일일 호출 한도는 1 이상의 정수입니다.")
                clean[k] = v
            else:
                raise SettingsError(f"바꿀 수 없는 설정입니다: {k}")
        now = self.clock.iso()
        with self.db.tx():
            for k, v in clean.items():
                self.db.execute("INSERT OR REPLACE INTO app_settings(k,v,updated_at,updated_by) VALUES(?,?,?,?)", (k, dumps(v), now, actor))
        log.info("settings changed by %s: %s", actor, sorted(clean))
        self.load()

    def put_key(self, name: str, value: str, actor: str) -> dict:
        if name not in SECRET_FIELD:
            raise SettingsError("알 수 없는 키 종류입니다.")
        try:
            st = self.secrets.put(name, value, actor)
        except SecretError as e:
            raise SettingsError(str(e))
        self.load()
        return st

    def delete_key(self, name: str, actor: str) -> None:
        if name not in SECRET_FIELD:
            raise SettingsError("알 수 없는 키 종류입니다.")
        self.secrets.delete(name, actor)
        self.load()

    # ---------------- view (never contains key values) ----------------
    def view(self) -> dict:
        s = self.settings
        keys = {}
        for name in SECRET_FIELD:
            st = self.secrets.status(name)
            src = self.key_source(name)
            keys[name] = {"registered": src != "none", "source": src, "masked": st["masked"] if src == "admin" else ("(.env 설정값)" if src == "env" else ""),
                          "updated_at": st["updated_at"]}
        return {"ai_provider": s.ai_provider, "ai_enabled": s.ai_enabled,
                "models": {f: getattr(s, f) for f in MODEL_FIELDS},
                "active": {"memo_model": s.memo_model, "recommend_model": s.recommend_model},
                "public_daily_limit": s.public_daily_limit, "keys": keys}
