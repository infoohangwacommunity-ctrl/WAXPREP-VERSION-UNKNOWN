"""Open-world schedule contribution and management.

Two operations are deliberately separate, because they are not the same thing:

* **Contributing** a schedule *capability* — a component implements
  ``ScheduleContributor`` and, during composition, declares the schedules it
  offers. Like the background ``JobContributor``, this is how the scheduler stays open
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


@dataclass(frozen=True, slots=True)
class MaterialiseReport:
    """What reconciliation actually changed.

    ``changed`` is the union of ``created`` and ``updated``, which is what the
    historical ``materialise`` return value meant. Keeping the detail separately
    makes an unintended rewrite visible instead of silent.
    """

    created: tuple[str, ...] = ()
    updated: tuple[str, ...] = ()
    unchanged: tuple[str, ...] = ()
    deleted: tuple[str, ...] = ()

    @property
    def changed(self) -> tuple[str, ...]:
        return tuple(sorted((*self.created, *self.updated)))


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

    ``materialise`` reconciles contributed specs against persisted state instead
    of blindly inserting. That distinction matters on every restart:

    * a **new** spec is created;
    * an **unchanged** spec is left exactly as it is, so its cursor and progress
      are never reset;
    * a spec whose **definition, target or policy changed** is updated in place and
      reported, so a deployment that edits a schedule actually takes effect;
    * a persisted schedule that is ``PAUSED`` or ``COMPLETED`` keeps that state:
      those are operator/runtime decisions, not drift;
    * a schedule contributed earlier is **never deleted**, because materialise
      cannot distinguish "removed from the code" from "created by an operator";
    * a schedule an operator **deliberately deleted** stays deleted even though a
      contributor still declares it. The store records a tombstone, so
      ``materialise`` can tell "never materialised" from "intentionally removed"
      and refuses to resurrect the latter. Re-creating it explicitly (through
      ``create``) clears the tombstone, so a real revival is always deliberate.

    The returned :class:`MaterialiseReport` makes every one of those outcomes
    observable rather than silent.
    """

    def __init__(self, *, store: ScheduleStore, clock: Clock | None = None) -> None:
        self._store = store
        self._clock: Clock = clock or SystemClock()

    async def materialise(self, specs: tuple[ScheduleSpec, ...]) -> tuple[str, ...]:
        """Reconcile contributed schedules; return the names created or updated."""
        report = await self.reconcile(specs)
        return report.changed

    async def reconcile(self, specs: tuple[ScheduleSpec, ...]) -> MaterialiseReport:
        """Reconcile contributed specs against persisted state and report drift."""
        created: list[str] = []
        updated: list[str] = []
        unchanged: list[str] = []
        deleted: list[str] = []
        now = self._clock.now()
        for spec in specs:
            existing = await self._store.get_schedule(spec.name)
            if existing is None:
                if await self._store.is_deleted(spec.name):
                    # An operator removed this schedule on purpose; a contributor
                    # still declaring it must not bring it back.
                    deleted.append(spec.name)
                    logger.info("schedule_reconcile_respects_delete", schedule=spec.name)
                    continue
                await self._store.save_schedule(self._record_from_spec(spec, now))
                created.append(spec.name)
                continue
            if not self._drifted(existing, spec):
                unchanged.append(spec.name)
                continue
            reconciled = evolve(
                existing,
                definition=spec.definition,
                policy=spec.policy,
                target=spec.target,
                updated_at=now,
            )
            if not await self._store.compare_and_swap_schedule(
                reconciled, expected_revision=existing.revision
            ):
                # Changed underneath us (operator pause/replace/delete raced the
                # startup reconciliation). Leave the newer state alone.
                logger.info("schedule_reconcile_skipped", schedule=spec.name)
                continue
            updated.append(spec.name)
        if created or updated or deleted:
            logger.info(
                "schedules_materialised",
                created=created,
                updated=updated,
                deleted=deleted,
            )
        return MaterialiseReport(
            created=tuple(created),
            updated=tuple(updated),
            unchanged=tuple(unchanged),
            deleted=tuple(deleted),
        )

    @staticmethod
    def _drifted(existing: ScheduleRecord, spec: ScheduleSpec) -> bool:
        """True when the persisted schedule no longer matches its declaration."""
        return (
            existing.definition != spec.definition
            or existing.target != spec.target
            or existing.policy != spec.policy
        )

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
        updated = await self._save_if_current(existing, updated, operation="replace")
        logger.info("schedule_replaced", schedule=name)
        return updated

    async def pause(self, name: str) -> ScheduleRecord:
        existing = await self._require(name)
        if existing.state is ScheduleState.PAUSED:
            return existing
        updated = evolve(existing, state=ScheduleState.PAUSED, updated_at=self._clock.now())
        updated = await self._save_if_current(existing, updated, operation="pause")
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
        updated = await self._save_if_current(existing, updated, operation="resume")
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

    async def _save_if_current(
        self, existing: ScheduleRecord, updated: ScheduleRecord, *, operation: str
    ) -> ScheduleRecord:
        """CAS an operator mutation so a concurrent tick/delete is never overwritten."""
        if not await self._store.compare_and_swap_schedule(
            updated, expected_revision=existing.revision
        ):
            raise ScheduleConflictError(
                "The schedule changed while this update was being applied",
                context={"schedule": existing.name, "operation": operation},
            )
        return evolve(updated, revision=existing.revision + 1)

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
