"""Stage 20 — schedule manager, contributions, lifecycle, entrypoint and adversarial input."""

from __future__ import annotations

import asyncio
import runpy
import signal
import sys
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from tests.support.stores import started_store
from waxprep.composition import CompositionRoot
from waxprep.config import Settings, settings
from waxprep.contracts.envelopes import MessageEnvelope
from waxprep.lifecycle import ApplicationLifecycle, BackgroundTaskSupervisor
from waxprep.scheduling.clock import FrozenClock
from waxprep.scheduling.errors import (
    ScheduleConflictError,
    ScheduleNotFoundError,
    ScheduleRegistrationError,
    UnsafeSchedulingConfigurationError,
)
from waxprep.scheduling.memory import InMemoryScheduleStore
from waxprep.scheduling.models import (
    OverlapPolicy,
    ScheduleDefinition,
    ScheduleKind,
    SchedulePolicy,
    ScheduleState,
    ScheduleTarget,
)
from waxprep.scheduling.registry import (
    MaterialiseReport,
    ScheduleBuilder,
    ScheduleManager,
    ScheduleSpec,
)
from waxprep.scheduling.runtime import SchedulingRuntime

pytestmark = pytest.mark.unit

START = datetime(2026, 1, 1, tzinfo=UTC)


def target() -> ScheduleTarget:
    return ScheduleTarget(task_name="waxprep.test.run")


def interval_spec(name: str = "waxprep.test.schedule", seconds: int = 3600) -> ScheduleSpec:
    return ScheduleSpec(
        name=name,
        definition=ScheduleDefinition(
            kind=ScheduleKind.INTERVAL, start_at=START, interval_seconds=seconds
        ),
        target=target(),
    )


def manager(clock: FrozenClock | None = None) -> ScheduleManager:
    """A manager over a *started* store.

    Lifecycle ordering is covered by its own test; these tests exercise manager
    behaviour, so they hand the manager a store that is already started.
    """
    return ScheduleManager(
        store=started_store(InMemoryScheduleStore), clock=clock or FrozenClock(START)
    )


class TestScheduleBuilder:
    def test_duplicate_identity_rejected(self):
        builder = ScheduleBuilder()
        builder.add(interval_spec())
        with pytest.raises(ScheduleRegistrationError, match="same schedule identity"):
            builder.add(interval_spec())

    def test_specs_are_sorted(self):
        builder = ScheduleBuilder()
        builder.add(interval_spec("waxprep.test.zebra"))
        builder.add(interval_spec("waxprep.test.alpha"))
        assert [s.name for s in builder.specs] == ["waxprep.test.alpha", "waxprep.test.zebra"]


class TestManager:
    def test_create_and_get(self):
        async def scenario():
            m = manager()
            record = await m.create(interval_spec())
            assert record.state is ScheduleState.ACTIVE
            assert record.next_due_at == START
            assert await m.get("waxprep.test.schedule") is not None

        asyncio.run(scenario())

    def test_create_duplicate_conflicts(self):
        async def scenario():
            m = manager()
            await m.create(interval_spec())
            with pytest.raises(ScheduleConflictError):
                await m.create(interval_spec())

        asyncio.run(scenario())

    def test_materialise_is_idempotent(self):
        async def scenario():
            m = manager()
            created = await m.materialise((interval_spec(),))
            assert created == ("waxprep.test.schedule",)
            again = await m.materialise((interval_spec(),))
            assert again == ()
            assert len(await m.list()) == 1

        asyncio.run(scenario())

    def test_materialise_does_not_reactivate_a_paused_schedule(self):
        async def scenario():
            m = manager()
            await m.materialise((interval_spec(),))
            await m.pause("waxprep.test.schedule")
            await m.materialise((interval_spec(),))
            record = await m.get("waxprep.test.schedule")
            assert record.state is ScheduleState.PAUSED  # type: ignore[union-attr]

        asyncio.run(scenario())

    def test_materialise_updates_a_drifted_definition(self):
        """A changed declaration is applied, not silently ignored."""

        async def scenario():
            m = manager()
            await m.materialise((interval_spec(seconds=3600),))
            before = await m.get("waxprep.test.schedule")
            assert before is not None

            report = await m.reconcile((interval_spec(seconds=60),))
            assert report.updated == ("waxprep.test.schedule",)
            assert report.created == ()
            after = await m.get("waxprep.test.schedule")
            assert after is not None
            # Identity and progress survive; only the declaration changed.
            assert after.definition.interval_seconds == 60
            assert after.created_at == before.created_at

        asyncio.run(scenario())

    def test_materialise_detects_drift_in_target_and_policy(self):
        async def scenario():
            m = manager()
            await m.materialise((interval_spec(),))
            changed = ScheduleSpec(
                name="waxprep.test.schedule",
                definition=interval_spec().definition,
                target=ScheduleTarget(task_name="waxprep.test.other", payload={"k": "v"}),
                policy=SchedulePolicy(overlap=OverlapPolicy.ALLOW),
            )
            report = await m.reconcile((changed,))
            assert report.updated == ("waxprep.test.schedule",)
            record = await m.get("waxprep.test.schedule")
            assert record is not None
            assert record.target == changed.target
            assert record.policy == changed.policy

        asyncio.run(scenario())

    def test_materialise_leaves_an_unchanged_schedule_alone(self):
        async def scenario():
            m = manager()
            await m.materialise((interval_spec(),))
            report = await m.reconcile((interval_spec(),))
            assert report == MaterialiseReport(
                created=(), updated=(), unchanged=("waxprep.test.schedule",)
            )

        asyncio.run(scenario())

    def test_materialise_preserves_a_paused_schedule_that_drifted(self):
        """Drift fixes identity, not operator intent: the pause survives."""

        async def scenario():
            m = manager()
            await m.materialise((interval_spec(seconds=3600),))
            await m.pause("waxprep.test.schedule")
            await m.reconcile((interval_spec(seconds=60),))
            record = await m.get("waxprep.test.schedule")
            assert record is not None
            assert record.definition.interval_seconds == 60
            assert record.state is ScheduleState.PAUSED

        asyncio.run(scenario())

    def test_materialise_never_deletes_a_schedule_absent_from_the_specs(self):
        """Reconciliation cannot tell "removed from code" from "made by an operator"."""

        async def scenario():
            m = manager()
            await m.materialise((interval_spec(),))
            report = await m.reconcile(())
            assert report.changed == ()
            assert await m.get("waxprep.test.schedule") is not None

        asyncio.run(scenario())

    def test_a_deleted_schedule_is_not_resurrected_by_materialise(self):
        """An operator's deliberate deletion must survive a restart.

        A contributor still declares the schedule; without a tombstone the next
        materialise would silently re-create it.
        """

        async def scenario():
            store = started_store(InMemoryScheduleStore)
            m = ScheduleManager(store=store, clock=FrozenClock(START))
            await m.materialise((interval_spec(seconds=3600),))
            await m.delete("waxprep.test.schedule")
            report = await m.reconcile((interval_spec(seconds=3600),))
            assert report.deleted == ("waxprep.test.schedule",)
            assert report.created == ()
            assert await m.get("waxprep.test.schedule") is None

        asyncio.run(scenario())

    def test_a_deleted_schedule_can_be_deliberately_recreated(self):
        async def scenario():
            store = started_store(InMemoryScheduleStore)
            m = ScheduleManager(store=store, clock=FrozenClock(START))
            await m.materialise((interval_spec(seconds=3600),))
            await m.delete("waxprep.test.schedule")
            created = await m.create(interval_spec(seconds=3600))
            assert created.name == "waxprep.test.schedule"
            assert await store.is_deleted("waxprep.test.schedule") is False
            report = await m.reconcile((interval_spec(seconds=3600),))
            assert report.deleted == ()
            assert report.unchanged == ("waxprep.test.schedule",)

        asyncio.run(scenario())

    def test_never_materialised_schedule_is_still_created(self):
        """A name that was never materialised and never deleted must be created."""

        async def scenario():
            store = started_store(InMemoryScheduleStore)
            m = ScheduleManager(store=store, clock=FrozenClock(START))
            assert await store.is_deleted("waxprep.test.schedule") is False
            report = await m.reconcile((interval_spec(seconds=3600),))
            assert report.created == ("waxprep.test.schedule",)

        asyncio.run(scenario())

    def test_materialise_gives_up_when_the_record_changed_underneath(self):
        """Reconciliation must not clobber a concurrent operator change."""

        class RacingStore(InMemoryScheduleStore):
            def __init__(self) -> None:
                super().__init__()
                self.races = 0

            async def compare_and_swap_schedule(self, record, *, expected_revision):
                self.races += 1
                # Simulate the operator winning the race.
                return False

        async def scenario():
            store = started_store(RacingStore)
            m = ScheduleManager(store=store, clock=FrozenClock(START))
            await m.materialise((interval_spec(seconds=3600),))
            report = await m.reconcile((interval_spec(seconds=60),))
            assert store.races == 1
            assert report.updated == ()
            assert report.created == ()
            # The original declaration is untouched.
            record = await m.get("waxprep.test.schedule")
            assert record is not None
            assert record.definition.interval_seconds == 3600

        asyncio.run(scenario())

    def test_replace_recomputes_cursor(self):
        async def scenario():
            m = manager(FrozenClock(START))
            await m.create(interval_spec(seconds=3600))
            updated = await m.replace(
                "waxprep.test.schedule",
                definition=ScheduleDefinition(
                    kind=ScheduleKind.INTERVAL, start_at=START, interval_seconds=60
                ),
                policy=SchedulePolicy(),
            )
            assert updated.definition.interval_seconds == 60
            assert updated.next_due_at == START + timedelta(minutes=1)

        asyncio.run(scenario())

    def test_replace_missing_schedule(self):
        async def scenario():
            with pytest.raises(ScheduleNotFoundError):
                await manager().replace(
                    "waxprep.test.absent",
                    definition=ScheduleDefinition(
                        kind=ScheduleKind.INTERVAL, start_at=START, interval_seconds=60
                    ),
                    policy=SchedulePolicy(),
                )

        asyncio.run(scenario())

    def test_pause_rejects_a_concurrent_schedule_revision(self):
        async def scenario():
            m = manager()
            await m.create(interval_spec())

            async def lose_compare_and_swap(record, *, expected_revision):
                await asyncio.sleep(0)
                return False

            m._store.compare_and_swap_schedule = lose_compare_and_swap
            with pytest.raises(ScheduleConflictError, match="changed while"):
                await m.pause("waxprep.test.schedule")
            stored = await m.get("waxprep.test.schedule")
            assert stored.state is ScheduleState.ACTIVE
            assert stored.revision == 0

        asyncio.run(scenario())

    def test_pause_is_idempotent(self):
        async def scenario():
            m = manager()
            await m.create(interval_spec())
            first = await m.pause("waxprep.test.schedule")
            second = await m.pause("waxprep.test.schedule")
            assert first.state is ScheduleState.PAUSED
            assert second.state is ScheduleState.PAUSED

        asyncio.run(scenario())

    def test_resume_recomputes_cursor_from_now(self):
        async def scenario():
            clock = FrozenClock(START)
            m = manager(clock)
            await m.create(interval_spec(seconds=3600))
            await m.pause("waxprep.test.schedule")
            clock.advance(10 * 3600)
            resumed = await m.resume("waxprep.test.schedule")
            # From 10h later, the next hourly occurrence is 11h after start.
            assert resumed.next_due_at == START + timedelta(hours=11)
            assert resumed.state is ScheduleState.ACTIVE

        asyncio.run(scenario())

    def test_resume_active_is_noop(self):
        async def scenario():
            m = manager()
            await m.create(interval_spec())
            record = await m.resume("waxprep.test.schedule")
            assert record.state is ScheduleState.ACTIVE

        asyncio.run(scenario())

    def test_resume_with_no_future_occurrence_raises(self):
        async def scenario():
            clock = FrozenClock(START)
            m = manager(clock)
            await m.create(
                ScheduleSpec(
                    name="waxprep.test.once",
                    definition=ScheduleDefinition(kind=ScheduleKind.ONE_TIME, start_at=START),
                    target=target(),
                )
            )
            await m.pause("waxprep.test.once")
            clock.advance(3600)
            with pytest.raises(ScheduleNotFoundError, match="no future occurrence"):
                await m.resume("waxprep.test.once")

        asyncio.run(scenario())

    def test_pause_missing(self):
        async def scenario():
            with pytest.raises(ScheduleNotFoundError):
                await manager().pause("waxprep.test.absent")

        asyncio.run(scenario())

    def test_delete(self):
        async def scenario():
            m = manager()
            await m.create(interval_spec())
            assert await m.delete("waxprep.test.schedule") is True
            assert await m.delete("waxprep.test.schedule") is False

        asyncio.run(scenario())


class _Contributor:
    def __init__(self, *specs: ScheduleSpec) -> None:
        self._specs = specs

    def register_schedules(self, builder: ScheduleBuilder) -> None:
        for spec in self._specs:
            builder.add(spec)


class TestCompositionScheduling:
    def test_schedule_specs_are_collected_from_contributors(self):
        root = CompositionRoot(settings, schedule_contributors=(_Contributor(interval_spec()),))
        assert [s.name for s in root.schedule_specs()] == ["waxprep.test.schedule"]

    def test_build_scheduler_owns_store_manager_runtime(self):
        bundle = CompositionRoot(settings).build_scheduler(
            lifecycle=ApplicationLifecycle(),
            supervisor=BackgroundTaskSupervisor(),
        )
        assert isinstance(bundle.store, InMemoryScheduleStore)
        assert isinstance(bundle.manager, ScheduleManager)
        assert isinstance(bundle.runtime, SchedulingRuntime)
        assert bundle.settings is settings

    def test_build_scheduler_accepts_explicit_store_and_background(self):
        from waxprep.background import UnavailableBackgroundRuntime

        store = InMemoryScheduleStore()
        background = UnavailableBackgroundRuntime()
        bundle = CompositionRoot(settings).build_scheduler(
            lifecycle=ApplicationLifecycle(),
            supervisor=BackgroundTaskSupervisor(),
            store=store,
            background=background,
        )
        assert bundle.store is store
        assert bundle.background is background

    @pytest.mark.parametrize("environment", ["staging", "production"])
    def test_durable_environment_refuses_in_memory_store(self, environment):
        configured = Settings(
            _env_file=None,
            environment=environment,
            host="0.0.0.0",
            port=8000,
            log_level="INFO",
        )
        with pytest.raises(UnsafeSchedulingConfigurationError, match="in-memory"):
            CompositionRoot(configured).build_scheduler(
                lifecycle=ApplicationLifecycle(),
                supervisor=BackgroundTaskSupervisor(),
            )

    def test_durable_environment_rejects_volatile_store_from_factory(self):
        """Supplying a factory must not bypass the durability requirement.

        A factory that returns the in-memory store in production is exactly the
        loophole this guards: restarting the scheduler would silently lose every
        schedule.
        """
        configured = Settings(
            _env_file=None,
            environment="production",
            host="0.0.0.0",
            port=8000,
            log_level="INFO",
        )
        with pytest.raises(UnsafeSchedulingConfigurationError):
            CompositionRoot(
                configured, schedule_store_factory=InMemoryScheduleStore
            ).build_scheduler(
                lifecycle=ApplicationLifecycle(),
                supervisor=BackgroundTaskSupervisor(),
            )

    def test_durable_environment_accepts_durable_store_from_factory(self):
        configured = Settings(
            _env_file=None,
            environment="production",
            host="0.0.0.0",
            port=8000,
            log_level="INFO",
        )
        store = _DurableMemoryScheduleStore()
        bundle = CompositionRoot(configured, schedule_store_factory=lambda: store).build_scheduler(
            lifecycle=ApplicationLifecycle(),
            supervisor=BackgroundTaskSupervisor(),
        )
        assert bundle.store is store


class _DurableMemoryScheduleStore(InMemoryScheduleStore):
    """Test double that claims durability, so a durable env can be exercised.

    It inherits every atomic guarantee from the in-memory reference adapter; only
    the durability *capability* differs. That is all the composition root checks.
    """

    @property
    def durable(self) -> bool:
        return True


class TestSchedulerEntrypoint:
    def test_scheduler_runs_and_stops(self):
        from waxprep.scheduler import Scheduler

        async def scenario():
            stop = asyncio.Event()
            scheduler = Scheduler(poll_seconds=0.01)
            task = asyncio.create_task(scheduler.run(stop))
            await asyncio.sleep(0.05)
            stop.set()
            await asyncio.wait_for(task, timeout=3)

        asyncio.run(scenario())

    def test_startup_starts_the_store_before_materialising(self):
        """Regression: materialising against a not-yet-started store used to run first.

        The store adapter now refuses use before ``start()``, so this test fails
        unless the lifecycle really initialises the store first. It then also
        proves the contributed schedule was actually persisted.
        """

        class Contributor:
            def register_schedules(self, builder) -> None:
                builder.add(interval_spec())

        async def scenario():
            from waxprep.scheduler import Scheduler

            store = InMemoryScheduleStore()
            root = CompositionRoot(
                settings,
                schedule_contributors=(Contributor(),),
                schedule_store_factory=lambda: store,
            )
            stop = asyncio.Event()
            scheduler = Scheduler(poll_seconds=0.01, composition_root=root)
            task = asyncio.create_task(scheduler.run(stop))
            try:
                await asyncio.sleep(0.1)
                persisted = await store.list_schedules()
            finally:
                stop.set()
                await asyncio.wait_for(task, timeout=3)
            assert [record.name for record in persisted] == ["waxprep.test.schedule"]

        asyncio.run(scenario())

    def test_poll_seconds_must_be_positive(self):
        from waxprep.scheduler import Scheduler

        with pytest.raises(ValueError, match="poll_seconds"):
            Scheduler(poll_seconds=0)

    def test_materialise_requires_composition(self):
        from waxprep.scheduler import _materialise, _SchedulerState

        with pytest.raises(RuntimeError, match="not composed"):
            asyncio.run(_materialise(_SchedulerState(), CompositionRoot(settings)))

    def test_start_helpers_require_composition(self):
        from waxprep.scheduler import _SchedulerState, _start_background, _start_store

        for helper in (_start_store, _start_background):
            with pytest.raises(RuntimeError, match="not composed"):
                asyncio.run(helper(_SchedulerState()))

    def test_stop_helpers_tolerate_missing_dependencies(self):
        from waxprep.scheduler import _SchedulerState, _stop_background, _stop_store

        async def scenario():
            state = _SchedulerState()
            await _stop_store(state)
            await _stop_background(state)

        asyncio.run(scenario())

    def test_poll_survives_a_failing_tick(self, monkeypatch):
        from waxprep.scheduler import _poll, _SchedulerState

        class FailingRuntime:
            def __init__(self) -> None:
                self.calls = 0

            async def tick(self) -> None:
                self.calls += 1
                raise RuntimeError("bad persisted definition")

            async def wait_for_work(self, seconds: float) -> None:
                # Faithful to the real contract: it awaits, yielding to the loop.
                await asyncio.sleep(seconds)

        class Deps:
            runtime = FailingRuntime()

        async def scenario():
            stop = asyncio.Event()
            state = _SchedulerState()
            state.dependencies = Deps()  # type: ignore[assignment]
            task = asyncio.create_task(_poll(state, stop, 0.01))
            await asyncio.sleep(0.05)
            stop.set()
            await asyncio.wait_for(task, timeout=2)
            assert state.dependencies.runtime.calls >= 2  # type: ignore[union-attr]

        asyncio.run(scenario())

    def test_signal_registration_tolerates_unsupported_platform(self, monkeypatch):
        """``add_signal_handler`` is unavailable on some platforms (e.g. Windows).

        The entrypoint must keep the remaining handlers and still run.
        """
        import waxprep.scheduler as scheduler_module

        class FakeLoop:
            def __init__(self) -> None:
                self.requested: list[int] = []

            def add_signal_handler(self, sig, callback):
                self.requested.append(sig)
                if sig is signal.SIGINT:
                    raise NotImplementedError

        fake_loop = FakeLoop()
        ran: list[Any] = []

        async def fake_run(self, stop_event):  # noqa: RUF029
            ran.append(stop_event)

        monkeypatch.setattr("waxprep.scheduler.asyncio.get_running_loop", lambda: fake_loop)
        monkeypatch.setattr(scheduler_module.Scheduler, "run", fake_run)
        asyncio.run(scheduler_module._run_until_signal())
        assert fake_loop.requested == [signal.SIGTERM, signal.SIGINT]
        assert len(ran) == 1

    def test_signal_entrypoint_sets_stop(self, monkeypatch):
        import waxprep.scheduler as scheduler_module

        async def fake_run(self, stop_event):  # noqa: RUF029
            stop_event.set()

        original = scheduler_module.Scheduler.run
        try:
            scheduler_module.Scheduler.run = fake_run  # type: ignore[method-assign]
            asyncio.run(scheduler_module._run_until_signal())
        finally:
            scheduler_module.Scheduler.run = original  # type: ignore[method-assign]

    def test_run_wires_asyncio_run(self, monkeypatch):
        import waxprep.scheduler as scheduler_module

        calls: list[Any] = []

        def fake_run(coro):
            calls.append(coro)
            coro.close()

        monkeypatch.setattr("waxprep.scheduler.asyncio.run", fake_run)
        scheduler_module.run([])
        assert len(calls) == 1

    def test_cli_parses_poll_seconds(self):
        """An operator flag must take effect, not be silently discarded."""
        import waxprep.scheduler as scheduler_module

        args = scheduler_module._parse_args(["--poll-seconds", "0.25"])
        assert args.poll_seconds == 0.25

    def test_cli_default_is_the_module_default(self):
        import waxprep.scheduler as scheduler_module

        args = scheduler_module._parse_args([])
        assert args.poll_seconds == scheduler_module._DEFAULT_POLL_SECONDS

    def test_cli_passes_poll_seconds_into_the_runner(self, monkeypatch):
        import waxprep.scheduler as scheduler_module

        seen: list[float] = []

        async def fake_until_signal(*, poll_seconds):  # noqa: RUF029 - awaited by run()
            seen.append(poll_seconds)

        monkeypatch.setattr(scheduler_module, "_run_until_signal", fake_until_signal)
        scheduler_module.run(["--poll-seconds", "0.5"])
        assert seen == [0.5]

    def test_cli_help_exits_without_starting_the_scheduler(self, monkeypatch):
        """`--help` must print usage and stop; it must not boot a daemon."""
        import waxprep.scheduler as scheduler_module

        started: list[Any] = []
        monkeypatch.setattr("asyncio.run", lambda coro: started.append(coro))
        with pytest.raises(SystemExit) as excinfo:
            scheduler_module.run(["--help"])
        assert excinfo.value.code == 0
        assert started == [], "help must not start the scheduler"

    def test_cli_rejects_non_positive_poll_seconds(self, monkeypatch):
        import waxprep.scheduler as scheduler_module

        started: list[Any] = []
        monkeypatch.setattr("asyncio.run", lambda coro: started.append(coro))
        with pytest.raises(SystemExit):
            scheduler_module.run(["--poll-seconds", "0"])
        assert started == []

    def test_signal_runner_forwards_poll_seconds(self, monkeypatch):
        import waxprep.scheduler as scheduler_module

        captured: list[float] = []

        class FakeScheduler:
            def __init__(self, *, poll_seconds):
                captured.append(poll_seconds)

            async def run(self, stop_event):
                stop_event.set()

        monkeypatch.setattr(scheduler_module, "Scheduler", FakeScheduler)
        asyncio.run(scheduler_module._run_until_signal(poll_seconds=1.5))
        assert captured == [1.5]

    def test_main_guard_is_wired(self, monkeypatch):
        calls: list[Any] = []

        def fake_run(coro):
            calls.append(coro)
            coro.close()

        monkeypatch.setattr("asyncio.run", fake_run)
        monkeypatch.setattr(sys, "argv", ["waxprep-scheduler"])
        monkeypatch.delitem(sys.modules, "waxprep.scheduler", raising=False)
        runpy.run_module("waxprep.scheduler", run_name="__main__")
        assert len(calls) == 1

    def test_scheduler_does_not_import_fastapi(self):
        import subprocess

        code = (
            "import sys; import waxprep.scheduler; "
            "print('fastapi' in sys.modules, 'waxprep.main' in sys.modules)"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.stdout.strip() == "False False"


class TestAdversarialInput:
    """Malformed persisted data and hostile configuration must fail loudly."""

    def test_malformed_record_is_rejected_on_reconstruction(self):
        from pydantic import ValidationError

        from waxprep.scheduling.models import ScheduleRecord

        payload = {
            "name": "waxprep.test.bad",
            "definition": {
                "kind": "cron",
                "start_at": "2026-01-01T00:00:00Z",
                "cron_expression": "not a real cron",
            },
            "target": {"task_name": "waxprep.test.run"},
            "created_at": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-01T00:00:00Z",
        }
        with pytest.raises((ValidationError, Exception)):
            ScheduleRecord.model_validate(payload)

    def test_naive_persisted_instant_rejected(self):
        from pydantic import ValidationError

        from waxprep.scheduling.models import ScheduleRecord

        with pytest.raises((ValidationError, Exception)):
            ScheduleRecord.model_validate({
                "name": "waxprep.test.bad",
                "definition": {
                    "kind": "one_time",
                    "start_at": "2026-01-01T00:00:00",
                },
                "target": {"task_name": "waxprep.test.run"},
                "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-01-01T00:00:00Z",
            })

    def test_unknown_fields_are_rejected(self):
        from pydantic import ValidationError

        from waxprep.scheduling.models import ScheduleTarget

        with pytest.raises(ValidationError):
            ScheduleTarget.model_validate({"task_name": "waxprep.test.run", "injected": "x"})

    def test_repeated_dispatch_of_same_instant_is_deduplicated(self):
        """A redelivered occurrence never produces a second submission."""
        from waxprep.scheduling.dispatch import DueOccurrenceDispatcher

        class Counting:
            def __init__(self) -> None:
                self.count = 0
                self.active = False

            async def start(self) -> None:
                self.active = True

            async def stop(self) -> None:
                self.active = False

            async def submit(self, _envelope: MessageEnvelope[Any]) -> str:
                self.count += 1
                return f"job-{self.count}"

        async def scenario():
            store = InMemoryScheduleStore()
            await store.start()
            m = ScheduleManager(store=store, clock=FrozenClock(START))
            background = Counting()
            runtime = SchedulingRuntime(
                store=store,
                dispatcher=DueOccurrenceDispatcher(background),  # type: ignore[arg-type]
                clock=FrozenClock(START),
            )
            await m.create(interval_spec(seconds=60))
            await runtime.tick(now=START)
            # A second scheduler discovering the same instant must not resubmit.
            await runtime.tick(now=START)
            assert background.count == 1

        asyncio.run(scenario())
