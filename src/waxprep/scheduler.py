"""Independent scheduler process entrypoint.

This module is an outer entrypoint, like ``main.py`` and ``worker.py``. It may
import composition; the scheduling package does not.

The scheduler is a **third** process with its own lifecycle, not a mode of the
application or the worker:

* it decides *when* work is due and hands it to background execution;
* it does not accept HTTP requests and does not execute the work itself;
* it uses composition and the lifecycle manager rather than
  creating another lifecycle or dependency container.

Startup is ordered so no occurrence is claimed before the submission boundary it
depends on is ready:

1. ``configuration``  — validated settings identity (logged, never values);
2. ``composition``    — the scheduler bundle (store, manager, runtime, background);
3. ``store``           — schedule store started (connection/schema in a durable adapter);
4. ``materials``       — contributed schedules reconciled against it (idempotent);
5. ``background``      — background submission boundary started;
6. ``loop``            — the scheduling poll loop started through the lifecycle
   supervisor, so it has an owner and a bounded, recorded termination.

On stop the loop is cancelled first, then the submission boundary is closed, then
the store, then composition — reverse acquisition order, via the lifecycle manager.
"""

from __future__ import annotations

import argparse
import asyncio
import signal
from collections.abc import Sequence
from dataclasses import dataclass

import structlog

from waxprep.composition import CompositionRoot, SchedulerDependencies
from waxprep.config import settings
from waxprep.lifecycle import (
    ApplicationLifecycle,
    BackgroundTaskSupervisor,
    LifecycleComponent,
)
from waxprep.observability.logging import configure_logging

logger = structlog.get_logger()

_DEFAULT_POLL_SECONDS = 5.0


@dataclass(slots=True)
class _SchedulerState:
    dependencies: SchedulerDependencies | None = None


def _initialize_configuration() -> None:
    configure_logging(
        level=settings.log_level.value,
        json_output=settings.log_json,
        service_version="0.1.0",
        environment=settings.environment.value,
    )
    logger.info(
        "scheduler_configuration_loaded",
        environment=settings.environment.value,
        log_level=settings.log_level.value,
    )


def _compose(
    lifecycle: ApplicationLifecycle,
    supervisor: BackgroundTaskSupervisor,
    root: CompositionRoot,
    state: _SchedulerState,
) -> None:
    state.dependencies = root.build_scheduler(lifecycle=lifecycle, supervisor=supervisor)
    logger.info("scheduler_composition_assembled")


def _release_composition(state: _SchedulerState) -> None:
    state.dependencies = None


async def _materialise(state: _SchedulerState, root: CompositionRoot) -> None:
    if state.dependencies is None:
        raise RuntimeError("Scheduler dependencies are not composed")
    await state.dependencies.manager.materialise(root.schedule_specs())


async def _start_store(state: _SchedulerState) -> None:
    if state.dependencies is None:
        raise RuntimeError("Scheduler dependencies are not composed")
    await state.dependencies.store.start()


async def _stop_store(state: _SchedulerState) -> None:
    if state.dependencies is not None:
        await state.dependencies.store.stop()


async def _start_background(state: _SchedulerState) -> None:
    if state.dependencies is None:
        raise RuntimeError("Scheduler dependencies are not composed")
    try:
        await state.dependencies.background.start()
    except BaseException as error:
        try:
            await state.dependencies.background.stop()
        except BaseException as cleanup_error:
            error.add_note(
                f"Scheduler background cleanup after startup failure also failed: {cleanup_error!r}"
            )
        raise


async def _stop_background(state: _SchedulerState) -> None:
    if state.dependencies is not None:
        await state.dependencies.background.stop()


async def _poll(state: _SchedulerState, stop_event: asyncio.Event, poll_seconds: float) -> None:
    """Evaluate due occurrences until shutdown is requested.

    One evaluation error must not kill the loop permanently (a bad persisted
    definition, a transient store error); it is logged and the next poll retries.
    The loop only exits on the stop event or cancellation.
    """
    if state.dependencies is None:
        raise RuntimeError("Scheduler dependencies are not composed")
    runtime = state.dependencies.runtime
    while not stop_event.is_set():
        try:
            await runtime.tick()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - the poll loop must survive one bad tick
            logger.error("scheduler_tick_failed", error_type=type(exc).__name__)
        await runtime.wait_for_work(poll_seconds)


def _start_loop(
    state: _SchedulerState,
    supervisor: BackgroundTaskSupervisor,
    stop_event: asyncio.Event,
    poll_seconds: float,
) -> None:
    supervisor.start("scheduling-loop", _poll(state, stop_event, poll_seconds))


class Scheduler:
    """Run one scheduler lifecycle without importing FastAPI."""

    def __init__(
        self,
        *,
        composition_root: CompositionRoot | None = None,
        poll_seconds: float = _DEFAULT_POLL_SECONDS,
    ) -> None:
        if poll_seconds <= 0:
            raise ValueError("poll_seconds must be positive")
        self._root = composition_root or CompositionRoot(settings)
        self._poll_seconds = poll_seconds

    async def run(self, stop_event: asyncio.Event) -> None:
        supervisor = BackgroundTaskSupervisor()
        lifecycle = ApplicationLifecycle(background=supervisor)
        state = _SchedulerState()

        lifecycle.register(
            LifecycleComponent(
                name="configuration",
                initialize=_initialize_configuration,
                description="Validated scheduler settings",
            )
        )
        lifecycle.register(
            LifecycleComponent(
                name="composition",
                initialize=lambda: _compose(lifecycle, supervisor, self._root, state),
                release=lambda: _release_composition(state),
                depends_on=("configuration",),
                description="Scheduler-scope typed dependency bundle",
            )
        )
        lifecycle.register(
            LifecycleComponent(
                name="store",
                initialize=lambda: _start_store(state),
                release=lambda: _stop_store(state),
                depends_on=("composition",),
                description="Schedule store startup and shutdown",
            )
        )
        lifecycle.register(
            LifecycleComponent(
                name="materials",
                initialize=lambda: _materialise(state, self._root),
                depends_on=("composition", "store"),
                description="Reconcile contributed schedules (idempotent)",
            )
        )
        lifecycle.register(
            LifecycleComponent(
                name="background",
                initialize=lambda: _start_background(state),
                release=lambda: _stop_background(state),
                depends_on=("composition",),
                description="Background submission boundary startup and shutdown",
            )
        )
        lifecycle.register(
            LifecycleComponent(
                name="loop",
                initialize=lambda: _start_loop(state, supervisor, stop_event, self._poll_seconds),
                depends_on=("store", "materials", "background"),
                description="Scheduling poll loop (owned by the task supervisor)",
            )
        )

        await lifecycle.start()
        logger.info("scheduler_started")
        try:
            await stop_event.wait()
        finally:
            logger.info("scheduler_stopping")
            await lifecycle.shutdown()
            state.dependencies = None
            logger.info("scheduler_stopped")


async def _run_until_signal(*, poll_seconds: float = _DEFAULT_POLL_SECONDS) -> None:
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            continue
    await Scheduler(poll_seconds=poll_seconds).run(stop_event)


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="waxprep-scheduler",
        description="Run the WaxPrep scheduler as a standalone process.",
    )
    parser.add_argument(
        "--poll-seconds",
        type=float,
        default=_DEFAULT_POLL_SECONDS,
        help="Seconds to sleep between due-occurrence evaluations (default: %(default)s).",
    )
    return parser.parse_args(argv)


def run(argv: Sequence[str] | None = None) -> None:
    """Console entrypoint: ``python -m waxprep.scheduler`` / ``waxprep-scheduler``.

    Operational knobs are parsed rather than ignored: a flag an operator passes
    must take effect or fail loudly, never be silently discarded.
    """
    args = _parse_args(argv)
    if args.poll_seconds <= 0:
        raise SystemExit("--poll-seconds must be positive")
    asyncio.run(_run_until_signal(poll_seconds=args.poll_seconds))


if __name__ == "__main__":
    run()
