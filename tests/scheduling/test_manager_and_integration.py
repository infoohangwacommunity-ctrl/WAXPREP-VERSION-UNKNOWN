"""Stage 20 — schedule manager, contributions, lifecycle, entrypoint and adversarial input."""

from __future__ import annotations

import asyncio
import runpy
import signal
import sys
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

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
    ScheduleDefinition,
    ScheduleKind,
    SchedulePolicy,
    ScheduleState,
    ScheduleTarget,
)
from waxprep.scheduling.registry import (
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
    return ScheduleManager(store=InMemoryScheduleStore(), clock=clock or FrozenClock(START))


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

    def test_durable_environment_accepts_explicit_store(self):
        configured = Settings(
            _env_file=None,
            environment="production",
            host="0.0.0.0",
            port=8000,
            log_level="INFO",
        )
        store = InMemoryScheduleStore()
        bundle = CompositionRoot(configured, schedule_store_factory=lambda: store).build_scheduler(
            lifecycle=ApplicationLifecycle(),
            supervisor=BackgroundTaskSupervisor(),
        )
        assert bundle.store is store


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
        scheduler_module.run()
        assert len(calls) == 1

    def test_main_guard_is_wired(self, monkeypatch):
        calls: list[Any] = []

        def fake_run(coro):
            calls.append(coro)
            coro.close()

        monkeypatch.setattr("asyncio.run", fake_run)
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
