"""In-memory schedule store (Stage 20) — development/test only.

This is the reference implementation of the :class:`~waxprep.scheduling.store.
ScheduleStore` contract. It is deliberately **not** durable: state lives in the
process and disappears on restart. The composition root refuses to select it
outside development/testing, so production cannot silently start with volatile
scheduling.

It still implements the atomic claim semantics correctly, with a single
``asyncio.Lock`` standing in for the database transaction a real adapter would
use. That makes it a genuine behavioural test double: the concurrency and
de-duplication tests exercise the same contract a PostgreSQL adapter must honour.

Occurrence records are bounded to avoid unbounded growth in long test runs;
finalised occurrences beyond the retention window are pruned oldest-first.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from waxprep.scheduling.models import (
    OccurrenceStatus,
    ScheduleOccurrence,
    ScheduleRecord,
)

_DEFAULT_RETENTION = 10_000
_EPOCH = datetime.min.replace(tzinfo=UTC)


def _key(schedule_name: str, scheduled_for: datetime) -> tuple[str, datetime]:
    return schedule_name, scheduled_for.astimezone(UTC)


class InMemoryScheduleStore:
    """Volatile, lock-protected, atomically-claiming schedule store."""

    def __init__(self, *, retention: int = _DEFAULT_RETENTION) -> None:
        if retention < 1:
            raise ValueError("retention must be at least 1")
        self._schedules: dict[str, ScheduleRecord] = {}
        self._occurrences: dict[tuple[str, datetime], ScheduleOccurrence] = {}
        self._lock = asyncio.Lock()
        self._retention = retention
        self._started = False

    # ── lifecycle ───────────────────────────────────────────────────────────
    async def start(self) -> None:
        self._started = True

    async def stop(self) -> None:
        self._started = False

    @property
    def started(self) -> bool:
        return self._started

    # ── schedules ───────────────────────────────────────────────────────────
    async def save_schedule(self, record: ScheduleRecord) -> None:
        async with self._lock:
            self._schedules[record.name] = record

    async def get_schedule(self, name: str) -> ScheduleRecord | None:
        async with self._lock:
            return self._schedules.get(name)

    async def list_schedules(self) -> tuple[ScheduleRecord, ...]:
        async with self._lock:
            return tuple(self._schedules[name] for name in sorted(self._schedules))

    async def delete_schedule(self, name: str) -> bool:
        async with self._lock:
            existed = self._schedules.pop(name, None) is not None
            for key in [key for key in self._occurrences if key[0] == name]:
                del self._occurrences[key]
            return existed

    # ── occurrences ─────────────────────────────────────────────────────────
    async def claim_occurrence(self, occurrence: ScheduleOccurrence) -> bool:
        async with self._lock:
            # The store judges lease liveness from the claimer's own clock stamp
            # (``claimed_at``), never from ambient time. That keeps claim
            # atomicity a pure function of the data the runtime supplied, so the
            # same contract holds under a frozen test clock and in production.
            now = occurrence.claimed_at or _EPOCH
            key = _key(occurrence.schedule_name, occurrence.scheduled_for)
            existing = self._occurrences.get(key)
            if existing is not None:
                if existing.status in {OccurrenceStatus.DISPATCHED, OccurrenceStatus.SKIPPED}:
                    return False
                # A live, unexpired claim belongs to another scheduler: refuse.
                if (
                    existing.status is OccurrenceStatus.CLAIMED
                    and existing.lease_expires_at is not None
                    and existing.lease_expires_at > now
                ):
                    return False
                # Otherwise the previous claim is FAILED or its lease expired: reclaim.
            self._occurrences[key] = occurrence
            self._prune_locked()
            return True

    async def finalise_occurrence(self, occurrence: ScheduleOccurrence) -> None:
        async with self._lock:
            key = _key(occurrence.schedule_name, occurrence.scheduled_for)
            if key not in self._occurrences:
                raise KeyError(
                    f"occurrence {occurrence.schedule_name}@{occurrence.scheduled_for} "
                    "was never claimed"
                )
            self._occurrences[key] = occurrence

    async def get_occurrence(
        self, schedule_name: str, scheduled_for: datetime
    ) -> ScheduleOccurrence | None:
        async with self._lock:
            return self._occurrences.get(_key(schedule_name, scheduled_for))

    async def has_unsettled_occurrence(self, schedule_name: str) -> bool:
        async with self._lock:
            return any(
                occurrence.schedule_name == schedule_name
                and occurrence.status is OccurrenceStatus.CLAIMED
                for occurrence in self._occurrences.values()
            )

    def _prune_locked(self) -> None:
        if len(self._occurrences) <= self._retention:
            return
        terminal = sorted(
            (
                (key, occurrence)
                for key, occurrence in self._occurrences.items()
                if occurrence.terminal
            ),
            key=lambda item: item[0][1],
        )
        overflow = len(self._occurrences) - self._retention
        for key, _occurrence in terminal[:overflow]:
            del self._occurrences[key]
