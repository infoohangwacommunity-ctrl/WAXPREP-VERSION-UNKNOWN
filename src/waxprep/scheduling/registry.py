"""Open-world schedule registration and management (Stage 20).

Two operations are deliberately separate, because they are not the same thing:

* **Contributing** a schedule *capability* — a component implements
  ``ScheduleContributor`` and, during composition, declares the schedules it
  offers. Like Stage 19's ``JobContributor``, this is how the scheduler stays open
  to future components without any central catalogue of business schedules.
* **Creating / changing** an individual persisted schedule — done at runtime
  through ``ScheduleManager``, which is also how contributed schedules are
  materialised on startup and how an operator pauses, resumes or removes one.

The scheduler never contains a hardcoded list of student reminders, reports or
maintenance jobs. It only understands ``ScheduleSpec`` values handed to it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol

import structlog

from waxprep.scheduling.clock import Clock, SystemClock
from waxprep.scheduling.errors import (
    ScheduleConflictError,
    ScheduleNotFoundError,
    ScheduleRegistrationError,
)
from waxprep.scheduling.models import (
    ScheduleDefinition,
    SchedulePolicy,
    ScheduleRecord,
    ScheduleState,
    ScheduleTarget,
    evolve,
)
from waxprep.scheduling.recurrence import first_occurrence, next_occurrence
from waxprep.scheduling.store import ScheduleStore

logger = structlog.get_logger()


@dataclass(frozen=True, slots=True)
class ScheduleSpec:
    """A declarative schedule offered by a contributor (no persistence fields)."""

    name: str
    definition: ScheduleDefinition
    target: ScheduleTarget
    policy: SchedulePolicy = field(default_factory=SchedulePolicy)


class ScheduleBuilder:
    """Collects contributed specs, rejecting duplicate identities eagerly."""

    def __init__(self) -> None:
        self._specs: dict[str, ScheduleSpec] = {}

    def add(self, spec: ScheduleSpec) -> None:
        if spec.name in self._specs:
            raise ScheduleRegistrationError(
                "Two contributors declared the same schedule identity",
                context={"schedule": spec.name},
            )
        self._specs[spec.name] = spec

    @property
    def specs(self) -> tuple[ScheduleSpec, ...]:
        return tuple(self._specs[name] for name in sorted(self._specs))


class ScheduleContributor(Protocol):
    """A component that contributes one or more schedules."""

    def register_schedules(self, builder: ScheduleBuilder) -> None: ...


class ScheduleManager:
    """Create, change and inspect persisted schedules.

    ``materialise`` is idempotent: a contributed spec that already exists is left
    untouched, so restarting the process does not reset a schedule's progress or
    resurrect one an operator paused or deleted.
    """

    def __init__(self, *, store: ScheduleStore, clock: Clock | None = None) -> None:
        self._store = store
        self._clock: Clock = clock or SystemClock()

    async def materialise(self, specs: tuple[ScheduleSpec, ...]) -> tuple[str, ...]:
        """Persist contributed schedules that are new; return the new names."""
        created: list[str] = []
        now = self._clock.now()
        for spec in specs:
            if await self._store.get_schedule(spec.name) is not None:
                continue
            await self._store.save_schedule(self._record_from_spec(spec, now))
            created.append(spec.name)
        if created:
            logger.info("schedules_materialised", schedules=created)
        return tuple(created)

    async def create(self, spec: ScheduleSpec) -> ScheduleRecord:
        if await self._store.get_schedule(spec.name) is not None:
            raise ScheduleConflictError(
                "A schedule with this identity already exists",
                context={"schedule": spec.name},
            )
        record = self._record_from_spec(spec, self._clock.now())
        await self._store.save_schedule(record)
        logger.info("schedule_created", schedule=spec.name)
        return record

    async def replace(
        self, name: str, *, definition: ScheduleDefinition, policy: SchedulePolicy
    ) -> ScheduleRecord:
        """Change a schedule's timing without losing its identity or target.

        ``next_due_at`` is recomputed from ``now`` so the new rule takes effect
        forward-only; occurrences already dispatched are never rewritten.
        """
        existing = await self._require(name)
        now = self._clock.now()
        following = next_occurrence(definition, now)
        updated = evolve(
            existing,
            definition=definition,
            policy=policy,
            next_due_at=following,
            updated_at=now,
            state=ScheduleState.ACTIVE if following is not None else ScheduleState.COMPLETED,
        )
        await self._store.save_schedule(updated)
        logger.info("schedule_replaced", schedule=name)
        return updated

    async def pause(self, name: str) -> ScheduleRecord:
        existing = await self._require(name)
        if existing.state is ScheduleState.PAUSED:
            return existing
        updated = evolve(existing, state=ScheduleState.PAUSED, updated_at=self._clock.now())
        await self._store.save_schedule(updated)
        logger.info("schedule_paused", schedule=name)
        return updated

    async def resume(self, name: str) -> ScheduleRecord:
        """Resume a paused schedule.

        The cursor is recomputed from ``now`` rather than from the instant it was
        paused, so a long pause does not produce a burst of catch-up occurrences.
        """
        existing = await self._require(name)
        if existing.state is ScheduleState.ACTIVE:
            return existing
        now = self._clock.now()
        following = next_occurrence(existing.definition, now)
        if following is None:
            raise ScheduleNotFoundError(
                "The schedule has no future occurrence to resume",
                context={"schedule": name},
            )
        updated = evolve(
            existing, state=ScheduleState.ACTIVE, next_due_at=following, updated_at=now
        )
        await self._store.save_schedule(updated)
        logger.info("schedule_resumed", schedule=name)
        return updated

    async def delete(self, name: str) -> bool:
        removed = await self._store.delete_schedule(name)
        if removed:
            logger.info("schedule_deleted", schedule=name)
        return removed

    async def get(self, name: str) -> ScheduleRecord | None:
        return await self._store.get_schedule(name)

    async def list(self) -> tuple[ScheduleRecord, ...]:
        return await self._store.list_schedules()

    async def _require(self, name: str) -> ScheduleRecord:
        record = await self._store.get_schedule(name)
        if record is None:
            raise ScheduleNotFoundError("The schedule does not exist", context={"schedule": name})
        return record

    def _record_from_spec(self, spec: ScheduleSpec, now: datetime) -> ScheduleRecord:
        instant = now.astimezone(UTC)
        following = first_occurrence(spec.definition, instant)
        # A schedule with no future occurrence (e.g. a one-time instant already
        # past) is created already COMPLETED rather than left ACTIVE with a null
        # cursor, which would otherwise be indistinguishable from "not yet due".
        return ScheduleRecord(
            name=spec.name,
            definition=spec.definition,
            policy=spec.policy,
            target=spec.target,
            state=ScheduleState.ACTIVE if following is not None else ScheduleState.COMPLETED,
            created_at=instant,
            updated_at=instant,
            next_due_at=following,
            last_occurrence_at=None,
        )
