"""Accounts, sessions, login throttling and CSRF."""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta

from fastapi import HTTPException, Request

from .clock import parse_iso

PBKDF2_ROUNDS = 200_000


def hash_password(pw: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, PBKDF2_ROUNDS)
    return f"pbkdf2${PBKDF2_ROUNDS}${salt.hex()}${dk.hex()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        _, rounds, salt, dk = stored.split("$")
        calc = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), int(rounds))
        return hmac.compare_digest(calc.hex(), dk)
    except Exception:
        return False


def _th(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def err(status: int, code: str, message: str, **extra):
    return HTTPException(status_code=status, detail={"error": code, "message": message, **extra})


class AuthService:
    def __init__(self, db, clock, settings):
        self.db, self.clock, self.settings = db, clock, settings

    def login(self, username: str, password: str, kind: str) -> dict:
        now = self.clock.now()
        u = self.db.one("SELECT * FROM users WHERE username=?", (username,))
        # Same message for unknown user and wrong password.
        if u and u["locked_until"] and parse_iso(u["locked_until"]) > now:
            raise err(423, "locked", "로그인 시도가 많아 잠시 잠겼습니다. 몇 분 뒤 다시 시도하세요.")
        if not u or not verify_password(password, u["pw_hash"]):
            if u:
                fc = u["failed_count"] + 1
                locked = None
                if fc >= self.settings.login_max_failures:
                    locked = (now + timedelta(minutes=self.settings.login_lock_minutes)).isoformat()
                    fc = 0
                self.db.execute("UPDATE users SET failed_count=?, locked_until=? WHERE id=?", (fc, locked, u["id"]))
            raise err(401, "unauthenticated", "아이디 또는 비밀번호가 맞지 않습니다.")
        want_role = "center" if kind == "web" else "caregiver"
        if u["role"] != want_role:
            raise err(403, "forbidden", "이 계정은 이 화면에서 로그인할 수 없습니다.")
        self.db.execute("UPDATE users SET failed_count=0, locked_until=NULL WHERE id=?", (u["id"],))
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(24)
        exp = now + timedelta(hours=self.settings.session_hours)
        self.db.execute(
            "INSERT INTO sessions(token_hash,user_id,csrf,created_at,last_seen,expires_at,kind) VALUES(?,?,?,?,?,?,?)",
            (_th(token), u["id"], csrf, now.isoformat(), now.isoformat(), exp.isoformat(), kind),
        )
        return {"token": token, "csrf": csrf, "user": u, "expires_at": exp.isoformat()}

    def logout(self, token: str) -> None:
        self.db.execute("DELETE FROM sessions WHERE token_hash=?", (_th(token),))

    def resolve(self, token: str | None) -> tuple[dict, dict]:
        if not token:
            raise err(401, "unauthenticated", "로그인이 필요합니다.")
        s = self.db.one("SELECT * FROM sessions WHERE token_hash=?", (_th(token),))
        if not s:
            raise err(401, "unauthenticated", "로그인이 필요합니다.")
        now = self.clock.now()
        idle_ok = parse_iso(s["last_seen"]) + timedelta(minutes=self.settings.session_idle_minutes) > now
        if parse_iso(s["expires_at"]) <= now or not idle_ok:
            self.db.execute("DELETE FROM sessions WHERE token_hash=?", (s["token_hash"],))
            raise err(401, "session_expired", "세션이 만료되었습니다. 다시 로그인하세요.")
        self.db.execute("UPDATE sessions SET last_seen=? WHERE token_hash=?", (now.isoformat(), s["token_hash"]))
        u = self.db.one("SELECT * FROM users WHERE id=?", (s["user_id"],))
        if not u:
            raise err(401, "unauthenticated", "로그인이 필요합니다.")
        return u, s


COOKIE = "kkudeok_center"


def caregiver_user(request: Request) -> dict:
    svc: AuthService = request.app.state.auth
    h = request.headers.get("authorization", "")
    token = h[7:] if h.lower().startswith("bearer ") else None
    u, s = svc.resolve(token)
    if u["role"] != "caregiver" or s["kind"] != "app":
        raise err(403, "forbidden", "요양보호사 계정만 사용할 수 있습니다.")
    return u


def center_user(request: Request) -> dict:
    svc: AuthService = request.app.state.auth
    u, s = svc.resolve(request.cookies.get(COOKIE))
    if u["role"] != "center" or s["kind"] != "web":
        raise err(403, "forbidden", "센터 담당자 계정만 사용할 수 있습니다.")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        sent = request.headers.get("x-csrf-token", "")
        if not sent or not hmac.compare_digest(sent, s["csrf"]):
            raise err(403, "csrf", "요청 확인 값이 맞지 않습니다. 화면을 새로 고치세요.")
        origin = request.headers.get("origin")
        if origin and request.headers.get("host") and not origin.endswith("//" + request.headers["host"]):
            raise err(403, "csrf", "다른 사이트에서 보낸 요청은 받을 수 없습니다.")
    request.state.session = s
    return u


def admin_user(request: Request) -> dict:
    """System-settings administrator: a center web session (cookie + CSRF + origin check) whose account has is_admin=1.
    Regular center staff and caregivers (bearer tokens) are refused."""
    u = center_user(request)
    if not u.get("is_admin"):
        raise err(403, "admin_only", "시스템 설정은 관리자 계정만 사용할 수 있습니다.")
    return u
