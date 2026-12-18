"""NFC UID normalisation shared by the app (NfcUid.normalize in Logic.kt) and the server.

Rule: strip whitespace, ':' and '-' separators, upper-case, keep the byte order exactly as Android Tag.id reported it
(leading zeros preserved). Valid UIDs are 4–10 bytes of hex. The UID is a demo visit check only — it is never
user authentication, an NHIS-certified tag or billing evidence.
"""
from __future__ import annotations

import re

VALID_BYTES = range(4, 11)  # ISO 14443 4·7·10, ISO 15693·FeliCa 8 bytes
_SEP = re.compile(r"[\s:\-]")
_HEX = re.compile(r"^[0-9A-F]+$")

# Physical demo tags owned by the user (initial demo assignment; admins may change it later).
DEMO_NFC_TAGS = [
    ("255AD700", "cl-kim"),   # 25:5A:D7:00 → 김순자 D-1001
    ("5946DE8B", "cl-lee"),   # 59:46:DE:8B → 이영희 D-1002
    ("FA714C19", "cl-choi"),  # FA:71:4C:19 → 최복남 D-1004
]
NFC_LABEL = "시연용 실물 NFC 태그 (방문 확인 테스트 · 공단 인증 아님)"


class UidError(ValueError):
    pass


def normalize_uid(raw: str | None) -> str:
    s = _SEP.sub("", raw or "").upper()
    if not s:
        raise UidError("태그 번호가 비어 있습니다.")
    if not _HEX.match(s):
        raise UidError("태그 번호는 16진수(0-9, A-F)여야 합니다.")
    if len(s) % 2:
        raise UidError("태그 번호의 자릿수가 올바르지 않습니다.")
    if len(s) // 2 not in VALID_BYTES:
        raise UidError("태그 번호 길이(4~10바이트)가 올바르지 않습니다.")
    return s


def pretty(uid: str) -> str:
    return ":".join(uid[i:i + 2] for i in range(0, len(uid), 2))


def ensure_demo_nfc_tags(db, now_iso: str) -> list[dict]:
    """Idempotent, data-preserving registration of the three physical demo tags.
    Runs once per DB (meta flag) so later admin changes survive restarts; never overwrites a UID that already
    belongs to another client and never creates clients."""
    if db.one("SELECT v FROM meta WHERE k='nfc_demo_tags_v1'"):
        return []
    report = []
    for uid, client_id in DEMO_NFC_TAGS:
        if not db.one("SELECT 1 AS x FROM clients WHERE id=?", (client_id,)):
            report.append({"uid": uid, "result": "client_missing"})
            continue
        ex = db.one("SELECT * FROM tags WHERE uid=?", (uid,))
        if ex is None:
            db.execute("INSERT INTO tags(uid,client_id,label,kind) VALUES(?,?,?,?)", (uid, client_id, NFC_LABEL, "nfc_test"))
            report.append({"uid": uid, "result": "registered"})
        elif ex["client_id"] == client_id:
            report.append({"uid": uid, "result": "already"})
        else:
            report.append({"uid": uid, "result": "kept_other_client"})  # never overwritten
    import json
    db.execute("INSERT OR REPLACE INTO meta(k,v) VALUES(?,?)", ("nfc_demo_tags_v1", json.dumps({"at": now_iso, "report": report})))
    return report
