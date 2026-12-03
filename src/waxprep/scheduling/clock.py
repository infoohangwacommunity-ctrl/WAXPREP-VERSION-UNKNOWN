"""Injected time source for scheduling and lease evaluation.

Recurrence, lease expiry and misfire detection are all functions of "now". To
test them without sleeping or patching the global clock, the runtime reads time
through this small seam. The system clock is the production adapter; tests supply
a controllable one.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Protocol


class Clock(Protocol):
    """Capability required by the scheduling runtime."""

    def now(self) -> datetime:
        """Return the current timezone-aware UTC instant."""
        ...


class SystemClock:
    """Production adapter backed by the operating-system clock."""

    def now(self) -> datetime:
        return datetime.now(UTC)


class FrozenClock:
    """Deterministic adapter for tests and replay.

    Not exported from the package's public surface for application code; tests
    import it directly. ``advance`` moves the clock forward explicitly.
    """

    def __init__(self, start: datetime) -> None:
        if start.tzinfo is None or start.utcoffset() is None:
            raise ValueError("FrozenClock requires a timezone-aware start instant")
        self._now = start.astimezone(UTC)

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> datetime:
        from datetime import timedelta

        self._now = self._now + timedelta(seconds=seconds)
        return self._now

    def set(self, instant: datetime) -> datetime:
        if instant.tzinfo is None or instant.utcoffset() is None:
            raise ValueError("FrozenClock requires a timezone-aware instant")
        self._now = instant.astimezone(UTC)
        return self._now
