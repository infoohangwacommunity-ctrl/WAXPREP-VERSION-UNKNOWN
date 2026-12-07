"""Stage 20 — stateful exploration of the scheduler with a controllable clock.

Hypothesis generates create/pause/resume/delete/advance/tick sequences against
the real ``ScheduleManager`` + ``SchedulingRuntime`` (backed by
``InMemoryScheduleStore`` and ``FrozenClock``) and compares observable behaviour
to an *independent* model of the documented contract.

The model encodes the real **at-least-once** guarantee: with a single live
runtime and a monotonically advancing clock, an occurrence is not dispatched
twice. It deliberately does not assert exactly-once delivery, which the system
never promised.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

from tests.support.stores import started_store
from waxprep.contracts.envelopes import MessageEnvelope
from waxprep.scheduling.clock import FrozenClock
from waxprep.scheduling.dispatch import DueOccurrenceDispatcher
from waxprep.scheduling.memory import InMemoryScheduleStore
from waxprep.scheduling.models import (
    ScheduleDefinition,
    ScheduleKind,
    ScheduleState,
    ScheduleTarget,
)
from waxprep.scheduling.registry import ScheduleManager, ScheduleSpec
from waxprep.scheduling.runtime import SchedulingRuntime

pytestmark = pytest.mark.unit

START = datetime(2026, 1, 1, tzinfo=UTC)

MACHINE_SETTINGS = settings(
    max_examples=20,
    stateful_step_count=12,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)


class RecordingBackgroundRuntime:
    """Real implementation of the Stage 19 submission boundary (records only)."""

    def __init__(self) -> None:
        self.submitted: list[MessageEnvelope[object]] = []
        self.active = False

    async def start(self) -> None:
        self.active = True

    async def stop(self) -> None:
        self.active = False

    async def submit(self, envelope: MessageEnvelope[object]) -> str:
        self.submitted.append(envelope)
        return f"job-{len(self.submitted)}"


def _spec(name: str, interval_seconds: int, start_at: datetime) -> ScheduleSpec:
    return ScheduleSpec(
        name=name,
        definition=ScheduleDefinition(
            kind=ScheduleKind.INTERVAL, start_at=start_at, interval_seconds=interval_seconds
        ),
        target=ScheduleTarget(task_name="waxprep.test.run"),
    )


@MACHINE_SETTINGS
class SchedulerMachine(RuleBasedStateMachine):
    """Create/pause/resume/delete/advance/tick against the real scheduler."""

    def __init__(self) -> None:
        super().__init__()
        self._loop = asyncio.new_event_loop()
        self.background = RecordingBackgroundRuntime()
        self.clock = FrozenClock(START)
        self.store = started_store(InMemoryScheduleStore)
        self.manager = ScheduleManager(store=self.store, clock=self.clock)
        self.runtime = SchedulingRuntime(
            store=self.store,
            dispatcher=DueOccurrenceDispatcher(self.background),
            clock=self.clock,
            owner="machine",
            lease_seconds=300,
        )
        # Independent model.
        self.existing: dict[str, tuple[ScheduleState, datetime, int]] = {}
        self.incarnation: dict[str, int] = {}
        self.dispatched: set[tuple[str, int, str]] = set()

    def _run(self, coro) -> object:
        return self._loop.run_until_complete(coro)

    def teardown(self) -> None:
        self._loop.close()
        super().teardown()

    @rule(interval=st.integers(min_value=60, max_value=3600))
    def create_schedule(self, interval: int) -> None:
        name = f"waxprep.machine.s{len(self.existing)}"
        if name in self.existing:
            return
        # Anchor exactly one interval before 'now' so the next occurrence falls
        # on START itself and a tick at START is genuinely due. (A fixed offset
        # would land next_due_at *after* START for intervals that do not divide
        # it, and the dispatch invariants would never fire.)
        start_at = START - timedelta(seconds=interval)
        created = self._run(self.manager.create(_spec(name, interval, start_at)))
        self.existing[name] = (created.state, start_at, interval)
        # A re-created name starts a new incarnation; its occurrences are new.
        self.incarnation[name] = self.incarnation.get(name, -1) + 1

    @rule()
    def pause_some(self) -> None:
        candidates = [n for n, (s, _, _) in self.existing.items() if s is ScheduleState.ACTIVE]
        if not candidates:
            return
        name = sorted(candidates)[0]
        self._run(self.manager.pause(name))
        state, start, interval = self.existing[name]
        self.existing[name] = (ScheduleState.PAUSED, start, interval)

    @rule()
    def resume_some(self) -> None:
        candidates = [n for n, (s, _, _) in self.existing.items() if s is ScheduleState.PAUSED]
        if not candidates:
            return
        name = sorted(candidates)[0]
        # Generated schedules are unbounded intervals, so a paused schedule
        # always has a future occurrence. Do not hide unrelated resume defects.
        resumed = self._run(self.manager.resume(name))
        _, start, interval = self.existing[name]
        self.existing[name] = (resumed.state, start, interval)

    @rule()
    def delete_some(self) -> None:
        if not self.existing:
            return
        name = sorted(self.existing)[0]
        self._run(self.manager.delete(name))
        del self.existing[name]

    @rule(seconds=st.integers(min_value=1, max_value=7200))
    def advance_clock(self, seconds: int) -> None:
        self.clock.advance(seconds)

    @rule()
    def tick(self) -> None:
        before = {n: self._run(self.store.get_schedule(n)) for n in self.existing}
        acted = self._run(self.runtime.tick())
        for occurrence in acted:
            name = occurrence.schedule_name
            assert name in self.existing, "dispatch for a deleted schedule"
            state, _, _ = self.existing[name]
            assert state is ScheduleState.ACTIVE, "dispatch for a paused schedule"
            prior = before[name]
            assert prior is not None
            assert occurrence.scheduled_for <= self.clock.now(), (
                "runtime dispatched before due time"
            )
            assert occurrence.scheduled_for == prior.next_due_at, (
                "the default SKIP policy must dispatch exactly the stored due cursor"
            )
            # Uniqueness is scoped to one schedule incarnation: a deleted and
            # re-created schedule reuses its name and (identity-derived)
            # occurrence, so a re-dispatch there is the documented at-least-once
            # behaviour, not a defect.
            key = (name, self.incarnation[name], occurrence.scheduled_for.isoformat())
            assert key not in self.dispatched, "same occurrence dispatched twice"
            self.dispatched.add(key)
        for name, record in before.items():
            if record is None:
                continue
            after = self._run(self.store.get_schedule(name))
            assert after is not None
            if record.next_due_at is not None and after.next_due_at is not None:
                assert after.next_due_at >= record.next_due_at
            if record.next_due_at is not None and record.next_due_at > self.clock.now():
                assert not any(item.schedule_name == name for item in acted), (
                    "future schedule was dispatched early"
                )

    @invariant()
    def paused_stays_paused(self) -> None:
        for name, (state, _, _) in self.existing.items():
            record = self._run(self.store.get_schedule(name))
            if record is None:
                continue
            if state is ScheduleState.PAUSED:
                assert record.state is ScheduleState.PAUSED


TestSchedulerMachine = SchedulerMachine.TestCase
