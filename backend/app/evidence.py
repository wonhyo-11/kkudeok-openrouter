"""In-memory, per-case AES-GCM evidence store with a hard 30-minute lifetime from first receipt.

Nothing here touches disk, the DB or logs. Keys exist only inside this process.
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass, field

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


@dataclass
class _Entry:
    key: bytes
    first_mono: float
    parts: dict[str, tuple[bytes, bytes, str]] = field(default_factory=dict)  # kind -> (nonce, ct, mime)


class EvidenceStore:
    def __init__(self, clock, ttl_seconds: int):
        self.clock = clock
        self.ttl = ttl_seconds
        self._d: dict[str, _Entry] = {}
        self._lock = threading.Lock()
        self.nonces_seen: set[bytes] = set()  # test hook: proves nonce uniqueness within process

    def put(self, case_id: str, kind: str, data: bytes, mime: str) -> float:
        """Encrypt and store. Returns first-receipt monotonic time (never extended)."""
        with self._lock:
            e = self._d.get(case_id)
            if e is None:
                e = _Entry(key=AESGCM.generate_key(bit_length=256), first_mono=self.clock.monotonic())
                self._d[case_id] = e
            if self._expired(e):
                self._d.pop(case_id, None)
                raise TimeoutError("expired")
            nonce = os.urandom(12)
            while nonce in self.nonces_seen:
                nonce = os.urandom(12)
            self.nonces_seen.add(nonce)
            ct = AESGCM(e.key).encrypt(nonce, data, case_id.encode() + b"|" + kind.encode())
            e.parts[kind] = (nonce, ct, mime)
            return e.first_mono

    def _expired(self, e: _Entry) -> bool:
        return self.clock.monotonic() - e.first_mono >= self.ttl

    def get(self, case_id: str, kind: str) -> tuple[bytes, str] | None:
        with self._lock:
            e = self._d.get(case_id)
            if e is None:
                return None
            if self._expired(e):
                self._d.pop(case_id, None)
                return None
            p = e.parts.get(kind)
            if not p:
                return None
            nonce, ct, mime = p
            return AESGCM(e.key).decrypt(nonce, ct, case_id.encode() + b"|" + kind.encode()), mime

    def kinds(self, case_id: str) -> list[str]:
        with self._lock:
            e = self._d.get(case_id)
            if e is None or self._expired(e):
                return []
            return sorted(e.parts)

    def remaining_seconds(self, case_id: str) -> int:
        with self._lock:
            e = self._d.get(case_id)
            if e is None:
                return 0
            return max(0, int(self.ttl - (self.clock.monotonic() - e.first_mono)))

    def has(self, case_id: str) -> bool:
        return bool(self.kinds(case_id))

    def drop(self, case_id: str) -> bool:
        with self._lock:
            return self._d.pop(case_id, None) is not None

    def sweep(self) -> list[str]:
        with self._lock:
            gone = [cid for cid, e in self._d.items() if self._expired(e)]
            for cid in gone:
                self._d.pop(cid, None)
            return gone

    def raw_ciphertext_for_test(self, case_id: str, kind: str) -> bytes | None:
        e = self._d.get(case_id)
        return e.parts[kind][1] if e and kind in e.parts else None
