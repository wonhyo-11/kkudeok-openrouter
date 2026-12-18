"""API keys entered on the admin screen, encrypted with Windows DPAPI (CurrentUser scope).

- Plaintext keys live only in this process's memory (Settings) and are never returned to browsers/apps or logged.
- The DB holds only the DPAPI blob + a masked hint. A copied DB file cannot be decrypted by another Windows user/PC.
- On non-Windows hosts storing is refused (no weaker fallback).
"""
from __future__ import annotations

import base64
import ctypes
import logging
import sys

log = logging.getLogger("kkudeok.secrets")

SECRET_NAMES = ("openai", "openrouter", "public_data")
_ENTROPY = b"kkudeok-api-keys-v1"
CRYPTPROTECT_UI_FORBIDDEN = 0x01


class SecretError(Exception):
    pass


if sys.platform == "win32":
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p

    def _blob(data: bytes) -> tuple[_Blob, ctypes.Array]:
        buf = ctypes.create_string_buffer(data, len(data))
        return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    def _take(out: _Blob) -> bytes:
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            _kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))

    def dpapi_protect(data: bytes) -> bytes:
        src, _k1 = _blob(data)
        ent, _k2 = _blob(_ENTROPY)
        out = _Blob()
        # flags: UI_FORBIDDEN only → CurrentUser scope (LOCAL_MACHINE flag deliberately not set)
        if not _crypt32.CryptProtectData(ctypes.byref(src), "kkudeok", ctypes.byref(ent), None, None,
                                         CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out)):
            raise SecretError("DPAPI 암호화에 실패했습니다.")
        return _take(out)

    def dpapi_unprotect(blob: bytes) -> bytes:
        src, _k1 = _blob(blob)
        ent, _k2 = _blob(_ENTROPY)
        out = _Blob()
        if not _crypt32.CryptUnprotectData(ctypes.byref(src), None, ctypes.byref(ent), None, None,
                                           CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out)):
            raise SecretError("DPAPI 복호화에 실패했습니다(다른 Windows 사용자·PC에서 만든 값일 수 있음).")
        return _take(out)
else:  # pragma: no cover
    def dpapi_protect(data: bytes) -> bytes:
        raise SecretError("이 서버는 Windows가 아니어서 DPAPI로 키를 저장할 수 없습니다.")

    def dpapi_unprotect(blob: bytes) -> bytes:
        raise SecretError("이 서버는 Windows가 아니어서 DPAPI 키를 읽을 수 없습니다.")


def mask(key: str) -> str:
    k = key.strip()
    if len(k) <= 8:
        return "•" * 6
    return f"{k[:3]}•••••{k[-4:]}"


class SecretStore:
    def __init__(self, db, clock):
        self.db, self.clock = db, clock

    def put(self, name: str, value: str, actor: str) -> dict:
        if name not in SECRET_NAMES:
            raise SecretError("알 수 없는 키 종류입니다.")
        v = value.strip()
        if not v or len(v) > 4096 or any(ch.isspace() for ch in v):
            raise SecretError("키 형식이 올바르지 않습니다(공백 없이 한 줄).")
        blob = base64.b64encode(dpapi_protect(v.encode("utf-8"))).decode()
        self.db.execute("INSERT OR REPLACE INTO secrets(name,blob,hint,updated_at,updated_by) VALUES(?,?,?,?,?)",
                        (name, blob, mask(v), self.clock.iso(), actor))
        log.info("secret %s updated by %s", name, actor)  # name only, never the value
        return self.status(name)

    def delete(self, name: str, actor: str) -> None:
        self.db.execute("DELETE FROM secrets WHERE name=?", (name,))
        log.info("secret %s deleted by %s", name, actor)

    def get(self, name: str) -> str:
        r = self.db.one("SELECT blob FROM secrets WHERE name=?", (name,))
        if not r:
            return ""
        try:
            return dpapi_unprotect(base64.b64decode(r["blob"])).decode("utf-8")
        except (SecretError, ValueError):
            log.warning("secret %s could not be decrypted", name)
            return ""

    def status(self, name: str) -> dict:
        r = self.db.one("SELECT hint, updated_at FROM secrets WHERE name=?", (name,))
        return {"registered": bool(r), "masked": r["hint"] if r else "", "updated_at": r["updated_at"] if r else None}
