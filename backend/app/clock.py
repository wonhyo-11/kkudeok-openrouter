"""Clock abstraction. All business time is Korea Standard Time; tests inject FakeClock."""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9), "KST")


class Clock:
    def now(self) -> datetime:
        return datetime.now(KST)

    def monotonic(self) -> float:
        return time.monotonic()

    def today(self) -> str:
        return self.now().date().isoformat()

    def iso(self) -> str:
        return self.now().isoformat(timespec="seconds")


class FakeClock(Clock):
    def __init__(self, start: datetime | None = None):
        self._now = start or datetime(2026, 12, 18, 8, 30, tzinfo=KST)
        self._mono = 1000.0

    def now(self) -> datetime:
        return self._now

    def monotonic(self) -> float:
        return self._mono

    def advance(self, seconds: float = 0, minutes: float = 0) -> None:
        delta = seconds + minutes * 60
        self._now = self._now + timedelta(seconds=delta)
        self._mono += delta

    def set(self, dt: datetime) -> None:
        delta = (dt - self._now).total_seconds()
        self._now = dt
        self._mono += max(delta, 0)


def parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt
