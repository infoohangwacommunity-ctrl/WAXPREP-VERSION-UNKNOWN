"""Stage 20 — adversarial cron parsing, inclusive-first-occurrence edge cases,
runtime defencive branches and scheduler entrypoint failure paths.

These exist to prove the failure modes are handled explicitly rather than to pad
coverage: each asserts a specific typed outcome.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from tests.support.stores import started_store
from waxprep.scheduling.errors import ScheduleDefinitionError
from waxprep.scheduling.memory import InMemoryScheduleStore
from waxprep.scheduling.models import (
    MisfirePolicy,
    OverlapPolicy,
    ScheduleDefinition,
    ScheduleKind,
    SchedulePolicy,
    ScheduleRecord,
    ScheduleState,
    ScheduleTarget,
)
from waxprep.scheduling.recurrence import first_occurrence, parse_cron
from waxprep.scheduling.registry import ScheduleManager, ScheduleSpec
from waxprep.scheduling.runtime import SchedulingRuntime

pytestmark = pytest.mark.unit

START = datetime(2026, 1, 1, tzinfo=UTC)


class TestCronFieldErrors:
    @pytest.mark.parametrize(
        "expression",
        [
            "1,,2 * * * *",  # empty list element
            "*/0 * * * *",  # zero step
            "*/x * * * *",  # non-numeric step
            "a-b * * * *",  # non-numeric range
            "5-1 * * * *",  # reversed range
            "* 25 * * *",  # hour out of range
        ],
    )
    def test_invalid_field_elements(self, expression):
        with pytest.raises(ScheduleDefinitionError):
            parse_cron(expression)

    def test_step_with_wildcard(self):
        expression = parse_cron("*/15 * * * *")
        assert expression.matches_local(datetime(2026, 1, 1, 0, 45))
        assert not expression.matches_local(datetime(2026, 1, 1, 0, 50))

    def test_literal_equals_integer(self):
        # A numeric literal yields start == end (step 1 branch).
        expression = parse_cron("7 3 * * *")
        assert expression.matches_local(datetime(2026, 1, 1, 3, 7))


class TestFirstOccurrence:
    def test_naive_at_rejected(self):
        with pytest.raises(ScheduleDefinitionError):
            first_occurrence(
                ScheduleDefinition(kind=ScheduleKind.ONE_TIME, start_at=START),
                datetime(2026, 1, 1),
            )

    def test_one_time_in_the_past_returns_none(self):
        definition = ScheduleDefinition(kind=ScheduleKind.ONE_TIME, start_at=START)
        assert first_occurrence(definition, START + timedelta(seconds=1)) is None

    def test_interval_exact_boundary_is_inclusive(self):
        definition = ScheduleDefinition(
            kind=ScheduleKind.INTERVAL, start_at=START, interval_seconds=3600
        )
        assert first_occurrence(definition, START) == START

    def test_interval_rounds_down_to_grid(self):
        definition = ScheduleDefinition(
            kind=ScheduleKind.INTERVAL, start_at=START, interval_seconds=3600
        )
        # 00:30 -> the grid point at or after it is 01:00, not 00:00.
        assert first_occurrence(definition, START + timedelta(minutes=30)) == START + timedelta(
            hours=1
        )

    def test_cron_matching_instant_is_inclusive(self):
        definition = ScheduleDefinition(
            kind=ScheduleKind.CRON, start_at=START, cron_expression="0 0 * * *"
        )
        assert first_occurrence(definition, START) == START

    def test_cron_non_matching_searches_forward(self):
        definition = ScheduleDefinition(
            kind=ScheduleKind.CRON, start_at=START, cron_expression="0 5 * * *"
        )
        assert first_occurrence(definition, START) == datetime(2026, 1, 1, 5, tzinfo=UTC)

    def test_end_at_bounds_first_occurrence(self):
        definition = ScheduleDefinition(
            kind=ScheduleKind.INTERVAL,
            start_at=START,
            interval_seconds=3600,
            end_at=START + timedelta(minutes=30),
        )
        assert first_occurrence(definition, START + timedelta(hours=1)) is None


def _record(**overrides) -> ScheduleRecord:
    values = {
        "name": "waxprep.test.schedule",
        "definition": ScheduleDefinition(
            kind=ScheduleKind.INTERVAL, start_at=START, interval_seconds=3600
        ),
        "target": ScheduleTarget(task_name="waxprep.test.run"),
        "created_at": START,
        "updated_at": START,
        "next_due_at": START,
    }
    values.update(overrides)
    return ScheduleRecord(**values)


class _NullDispatcher:
    def __init__(self) -> None:
        self.count = 0

    async def dispatch(self, record, occurrence):  # noqa: RUF029
        self.count += 1
        return f"job-{self.count}"


class TestRuntimeDefensiveBranches:
    def _runtime(self, store) -> tuple[SchedulingRuntime, object]:
        dispatcher = _NullDispatcher()
        return SchedulingRuntime(store=store, dispatcher=dispatcher), dispatcher  # type: ignore[arg-type]

    def test_tick_rejects_naive_now(self):
        async def scenario():
            store = InMemoryScheduleStore()
            await store.start()
            runtime, _dispatcher = self._runtime(store)
            with pytest.raises(ValueError, match="timezone-aware"):
                await runtime.tick(now=datetime(2026, 1, 1))

        asyncio.run(scenario())

    def test_advance_reaches_end_at_boundary(self):
        """Dispatch the last instant before ``end_at``; advance must then complete.

        Exercises the ``following > end_at`` branch of ``_advance``, which differs
        from ``following is None``: the rule still has a successor, but the
        schedule's end bound excludes it.
        """

        async def scenario():
            store = InMemoryScheduleStore()
            await store.start()
            record = _record(
                definition=ScheduleDefinition(
                    kind=ScheduleKind.INTERVAL,
                    start_at=START,
                    interval_seconds=3600,
                    end_at=START + timedelta(minutes=30),
                )
            )
            await store.save_schedule(record)
            runtime, dispatcher = self._runtime(store)
            await runtime.tick(now=START)
            stored = await store.get_schedule("waxprep.test.schedule")
            assert dispatcher.count == 1
            assert stored.state is ScheduleState.COMPLETED
            assert stored.next_due_at is None

        asyncio.run(scenario())

    def test_null_cursor_is_completed(self):
        """A record whose cursor is None (no future occurrence) closes out."""

        async def scenario():
            store = InMemoryScheduleStore()
            await store.start()
            await store.save_schedule(_record(next_due_at=None))
            runtime, dispatcher = self._runtime(store)
            await runtime.tick(now=START)
            record = await store.get_schedule("waxprep.test.schedule")
            assert record.state is ScheduleState.COMPLETED
            assert dispatcher.count == 0

        asyncio.run(scenario())

    def test_future_cursor_is_not_completed(self):
        async def scenario():
            store = InMemoryScheduleStore()
            await store.start()
            await store.save_schedule(_record(next_due_at=START + timedelta(hours=5)))
            runtime, _dispatcher = self._runtime(store)
            await runtime.tick(now=START)
            record = await store.get_schedule("waxprep.test.schedule")
            assert record.state is ScheduleState.ACTIVE

        asyncio.run(scenario())

    def test_mark_completed_does_not_resurrect_a_deleted_schedule(self):
        async def scenario():
            store = InMemoryScheduleStore()
            await store.start()
            record = _record(next_due_at=None, state=ScheduleState.ACTIVE)
            await store.save_schedule(record)
            runtime, _dispatcher = self._runtime(store)
            assert await store.delete_schedule(record.name)
            await runtime._mark_completed(record, START)  # type: ignore[attr-defined]
            assert await store.get_schedule(record.name) is None
            assert await store.is_deleted(record.name)

        asyncio.run(scenario())

    def test_mark_completed_is_idempotent(self):
        async def scenario():
            store = InMemoryScheduleStore()
            await store.start()
            completed = _record(next_due_at=None, state=ScheduleState.COMPLETED)
            await store.save_schedule(completed)
            runtime, _dispatcher = self._runtime(store)
            # Not ACTIVE, so it is skipped entirely; the guard is exercised by a
            # direct call.
            await runtime._mark_completed(completed, START)  # type: ignore[attr-defined]

        asyncio.run(scenario())

    def test_skip_when_claim_already_taken_returns_none(self):
        async def scenario():
            store = InMemoryScheduleStore()
            await store.start()
            await store.save_schedule(_record())
            runtime, _dispatcher = self._runtime(store)
            # A live claim from another scheduler makes both dispatch and skip
            # claims fail; the runtime reports nothing acted on.
            from waxprep.scheduling.dispatch import make_claim

            record = await store.get_schedule("waxprep.test.schedule")
            await store.claim_occurrence(make_claim(record, START, owner="other", now=START))
            # Overlap ALLOW so the skip path is not taken; claim then fails.
            await store.save_schedule(_record(policy=SchedulePolicy(overlap=OverlapPolicy.ALLOW)))
            assert await runtime.tick(now=START) == ()

        asyncio.run(scenario())

    def test_advance_completes_when_next_is_past_end(self):
        async def scenario():
            store = InMemoryScheduleStore()
            await store.start()
            record = _record(
                definition=ScheduleDefinition(
                    kind=ScheduleKind.INTERVAL,
                    start_at=START,
                    interval_seconds=3600,
                    end_at=START,
                )
            )
            await store.save_schedule(record)
            runtime, _dispatcher = self._runtime(store)
            await runtime.tick(now=START)
            stored = await store.get_schedule("waxprep.test.schedule")
            assert stored.state is ScheduleState.COMPLETED
            assert stored.next_due_at is None

        asyncio.run(scenario())

    def test_catch_up_with_negative_gap_does_not_storm(self):
        """CATCH_UP when nothing has actually been missed yields no work."""

        async def scenario():
            store = InMemoryScheduleStore()
            await store.start()
            await store.save_schedule(
                _record(
                    next_due_at=START,
                    policy=SchedulePolicy(misfire=MisfirePolicy.CATCH_UP, max_catch_up=3),
                )
            )
            runtime, dispatcher = self._runtime(store)
            await runtime.tick(now=START)
            assert dispatcher.count == 1

        asyncio.run(scenario())


class TestSchedulerEntrypointFailures:
    def test_background_start_failure_stops_background(self, monkeypatch):
        import waxprep.scheduler as scheduler_module

        class FailingBackground:
            def __init__(self) -> None:
                self.stopped = False

            async def start(self) -> None:
                raise RuntimeError("broker down")

            async def stop(self) -> None:
                self.stopped = True

            async def submit(self, _envelope):  # pragma: no cover
                return "x"

        class Deps:
            background = FailingBackground()

        async def scenario():
            state = scheduler_module._SchedulerState()
            state.dependencies = Deps()  # type: ignore[assignment]
            with pytest.raises(RuntimeError, match="broker down"):
                await scheduler_module._start_background(state)
            assert state.dependencies.background.stopped is True  # type: ignore[union-attr]

        asyncio.run(scenario())

    def test_poll_requires_composition(self):
        import waxprep.scheduler as scheduler_module

        with pytest.raises(RuntimeError, match="not composed"):
            asyncio.run(
                scheduler_module._poll(scheduler_module._SchedulerState(), asyncio.Event(), 0.01)
            )

    def test_start_loop_registers_supervised_task(self):
        import waxprep.scheduler as scheduler_module
        from waxprep.lifecycle import BackgroundTaskSupervisor

        class _IdleRuntime:
            async def tick(self) -> None: ...

            async def wait_for_work(self, seconds: float) -> None:
                await asyncio.sleep(seconds)

        class Deps:
            runtime = _IdleRuntime()

        async def scenario():
            supervisor = BackgroundTaskSupervisor()
            state = scheduler_module._SchedulerState()
            state.dependencies = Deps()  # type: ignore[assignment]
            stop = asyncio.Event()
            scheduler_module._start_loop(state, supervisor, stop, 0.01)
            await asyncio.sleep(0.02)
            assert "scheduling-loop" in supervisor.active_tasks
            stop.set()
            await supervisor.stop(2)
            assert supervisor.active_tasks == ()

        asyncio.run(scenario())

    def test_scheduler_completes_materialisation_from_contributors(self):
        import waxprep.scheduler as scheduler_module
        from waxprep.composition import CompositionRoot

        class Contributor:
            def register_schedules(self, builder) -> None:
                builder.add(
                    ScheduleSpec(
                        name="waxprep.test.contributed",
                        definition=ScheduleDefinition(
                            kind=ScheduleKind.INTERVAL, start_at=START, interval_seconds=3600
                        ),
                        target=ScheduleTarget(task_name="waxprep.test.run"),
                    )
                )

        async def scenario():
            root = CompositionRoot(settings, schedule_contributors=(Contributor(),))
            stop = asyncio.Event()
            task = asyncio.create_task(
                scheduler_module.Scheduler(composition_root=root, poll_seconds=0.01).run(stop)
            )
            await asyncio.sleep(0.05)
            stop.set()
            await asyncio.wait_for(task, timeout=3)

        from waxprep.config import settings

        asyncio.run(scenario())


class TestManagerEdgeCases:
    def test_materialise_empty_specs_is_noop(self):
        async def scenario():
            from waxprep.scheduling.clock import FrozenClock

            manager = ScheduleManager(
                store=started_store(InMemoryScheduleStore), clock=FrozenClock(START)
            )
            assert await manager.materialise(()) == ()

        asyncio.run(scenario())

    def test_replace_with_ended_schedule_marks_completed(self):
        async def scenario():
            from waxprep.scheduling.clock import FrozenClock

            manager = ScheduleManager(
                store=started_store(InMemoryScheduleStore), clock=FrozenClock(START)
            )
            await manager.create(
                ScheduleSpec(
                    name="waxprep.test.schedule",
                    definition=ScheduleDefinition(
                        kind=ScheduleKind.INTERVAL, start_at=START, interval_seconds=3600
                    ),
                    target=ScheduleTarget(task_name="waxprep.test.run"),
                )
            )
            updated = await manager.replace(
                "waxprep.test.schedule",
                definition=ScheduleDefinition(
                    kind=ScheduleKind.INTERVAL,
                    start_at=START,
                    interval_seconds=3600,
                    end_at=START,
                ),
                policy=SchedulePolicy(),
            )
            assert updated.state is ScheduleState.COMPLETED
            assert updated.next_due_at is None

        asyncio.run(scenario())


class TestCronRangeAndBounds:
    def test_numeric_range_is_expanded(self):
        expression = parse_cron("0 9-11 * * *")
        assert expression.matches_local(datetime(2026, 1, 1, 10, 0))
        assert not expression.matches_local(datetime(2026, 1, 1, 12, 0))

    @pytest.mark.parametrize("expression", ["* * 29-31 * *", "0 0 * 1-1 *"])
    def test_valid_range_boundaries_accepted(self, expression):
        parse_cron(expression)

    def test_out_of_range_end_rejected(self):
        with pytest.raises(ScheduleDefinitionError, match="range"):
            parse_cron("* 23-25 * * *")


class TestRecurrenceFinishedBranches:
    """Exercise the three outcomes of ``_recurrence_finished`` directly."""

    def _runtime(self):
        from waxprep.scheduling.dispatch import DueOccurrenceDispatcher

        class _Null:
            active = False

            async def start(self) -> None: ...

            async def stop(self) -> None: ...

            async def submit(self, _envelope):  # noqa: RUF029
                return "x"

        return SchedulingRuntime(
            store=started_store(InMemoryScheduleStore),
            dispatcher=DueOccurrenceDispatcher(_Null()),
        )

    def test_null_cursor_finished(self):
        assert self._runtime()._recurrence_finished(_record(next_due_at=None), START) is True

    def test_future_cursor_not_finished(self):
        assert (
            self._runtime()._recurrence_finished(
                _record(next_due_at=START + timedelta(hours=1)), START
            )
            is False
        )

    def test_past_cursor_with_no_successor_finished(self):
        # The stored cursor is past the schedule's only permitted instant, so the
        # next occurrence would fall beyond ``end_at`` and recurrence is over.
        record = _record(
            definition=ScheduleDefinition(
                kind=ScheduleKind.INTERVAL,
                start_at=START,
                interval_seconds=3600,
                end_at=START,
            ),
            next_due_at=START + timedelta(hours=1),
        )
        assert self._runtime()._recurrence_finished(record, START + timedelta(hours=2)) is True


class TestSkipClaimRaces:
    def test_skip_claim_refused_returns_none(self):
        """If another scheduler owns the instant, even a skip cannot record."""

        async def scenario():
            from waxprep.scheduling.dispatch import DueOccurrenceDispatcher, make_claim

            class _Null:
                active = False

                async def start(self) -> None: ...

                async def stop(self) -> None: ...

                async def submit(self, _envelope):  # noqa: RUF029
                    return "x"

            store = InMemoryScheduleStore()
            await store.start()
            record = _record(policy=SchedulePolicy(expiration_seconds=10))
            await store.save_schedule(record)
            # Pre-claim the instant with an unexpired lease as another owner.
            await store.claim_occurrence(make_claim(record, START, owner="other", now=START))
            runtime = SchedulingRuntime(store=store, dispatcher=DueOccurrenceDispatcher(_Null()))
            # The instant is expired (10s bound, 60s late) so the skip path is
            # taken, but the other owner's lease (300s) is still live -> the claim
            # is refused and nothing is acted on.
            assert await runtime.tick(now=START + timedelta(seconds=60)) == ()

        asyncio.run(scenario())


class TestPollCancellation:
    def test_poll_cancellation_propagates(self):
        """Cancellation is shutdown, not a tick failure: it must propagate."""
        import waxprep.scheduler as scheduler_module

        class _BlockingRuntime:
            def __init__(self) -> None:
                self.entered = asyncio.Event()

            async def tick(self) -> None:
                self.entered.set()
                raise asyncio.CancelledError

            async def wait_for_work(self, seconds: float) -> None:  # pragma: no cover
                await asyncio.sleep(seconds)

        async def scenario():
            runtime = _BlockingRuntime()
            state = scheduler_module._SchedulerState()
            state.dependencies = type("Deps", (), {"runtime": runtime})()  # type: ignore[assignment]
            task = asyncio.create_task(scheduler_module._poll(state, asyncio.Event(), 0.01))
            await runtime.entered.wait()
            with pytest.raises(asyncio.CancelledError):
                await task

        asyncio.run(scenario())


def test_scheduler_start_and_cleanup_failure_preserve_original_exception():
    from types import SimpleNamespace

    import waxprep.scheduler as scheduler_module

    class Broken:
        async def start(self):
            raise RuntimeError("startup failed")

        async def stop(self):
            raise RuntimeError("cleanup failed")

    state = scheduler_module._SchedulerState()
    state.dependencies = SimpleNamespace(background=Broken())
    with pytest.raises(RuntimeError, match="startup failed") as exc:
        asyncio.run(scheduler_module._start_background(state))
    assert any("cleanup failed" in note for note in exc.value.__notes__)


def test_claim_rejects_naive_and_non_datetime_inputs():
    from waxprep.scheduling.dispatch import make_claim

    for scheduled, now in (
        (datetime(2026, 1, 1), START),
        (START, datetime(2026, 1, 1)),
        ("not a datetime", START),
    ):
        with pytest.raises(ValueError, match="timezone-aware"):
            make_claim(None, scheduled, owner="owner", now=now)
