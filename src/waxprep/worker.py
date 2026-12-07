"""Independent background worker process entrypoint.

This module is an outer entrypoint, like ``main.py``. It may import composition;
the background infrastructure package does not depend on composition.

The worker is not a second FastAPI application and does not create a second
lifecycle/DI system. It:

1. loads validated settings;
2. assembles a worker-specific bundle through the composition root;
3. starts the selected Taskiq broker/runtime through an owned lifecycle component;
4. waits for termination and shuts down in reverse order.

The selected execution framework owns worker consumption mechanics for a real
broker deployment. The in-memory foundation adapter executes submitted tasks in
the process that submits them; a durable broker deployment supplies its broker
implementation through composition. No product job handlers are registered here.
"""

from __future__ import annotations

import asyncio
import signal
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import structlog

from waxprep.background.errors import JobRegistrationError
from waxprep.background.registry import JobRegistry
from waxprep.composition import CompositionRoot, WorkerDependencies
from waxprep.config import Settings, settings
from waxprep.embeddings import LifecycleManagedEmbeddingProvider
from waxprep.lifecycle import (
    ApplicationLifecycle,
    BackgroundTaskSupervisor,
    LifecycleComponent,
    LifecycleTimeouts,
)
from waxprep.observability.logging import configure_logging

logger = structlog.get_logger()
_FAILED_START_CLEANUP_SECONDS = LifecycleTimeouts().component_seconds


@dataclass(slots=True)
class _WorkerState:
    dependencies: WorkerDependencies | None = None


def _initialize_configuration(config: Settings) -> None:
    configure_logging(
        level=config.log_level.value,
        json_output=config.log_json,
        service_version="0.1.0",
        environment=config.environment.value,
    )
    logger.info(
        "worker_configuration_loaded",
        environment=config.environment.value,
        log_level=config.log_level.value,
    )


def _compose_worker(
    lifecycle: ApplicationLifecycle,
    supervisor: BackgroundTaskSupervisor,
    root: CompositionRoot,
    registry: JobRegistry | None,
    state: _WorkerState,
) -> None:
    state.dependencies = root.build_worker(
        lifecycle=lifecycle,
        supervisor=supervisor,
        registry=registry,
    )
    logger.info(
        "worker_composition_assembled",
        tasks=list(state.dependencies.job_registry.task_names),
    )


def _release_worker(state: _WorkerState) -> None:
    state.dependencies = None


async def _start_with_cleanup(
    start: Callable[[], Awaitable[None]],
    stop: Callable[[], Awaitable[None]],
    *,
    resource: str,
) -> None:
    """Release partial startup before lifecycle rollback, preserving the failure."""
    try:
        await start()
    except BaseException as error:
        try:
            async with asyncio.timeout(_FAILED_START_CLEANUP_SECONDS):
                await stop()
        except asyncio.CancelledError:
            if not isinstance(error, asyncio.CancelledError):
                raise
            error.add_note(f"Worker {resource} cleanup was cancelled")
        except Exception as cleanup_error:
            error.add_note(
                f"Worker {resource} cleanup after startup failure also failed "
                f"({type(cleanup_error).__name__})"
            )
        raise


async def _start_database(state: _WorkerState) -> None:
    if state.dependencies is not None and state.dependencies.database is not None:
        database = state.dependencies.database
        await _start_with_cleanup(database.start, database.stop, resource="database")


async def _stop_database(state: _WorkerState) -> None:
    if state.dependencies is not None and state.dependencies.database is not None:
        await state.dependencies.database.stop()


async def _start_embedding_adapter(state: _WorkerState) -> None:
    if state.dependencies is None:
        raise RuntimeError("Worker dependencies are not composed")
    adapter = state.dependencies.adapters.embedding
    if isinstance(adapter, LifecycleManagedEmbeddingProvider):
        await _start_with_cleanup(adapter.start, adapter.stop, resource="embedding adapter")


async def _stop_embedding_adapter(state: _WorkerState) -> None:
    if state.dependencies is None:
        return
    adapter = state.dependencies.adapters.embedding
    if isinstance(adapter, LifecycleManagedEmbeddingProvider):
        await adapter.stop()


async def _start_background(state: _WorkerState) -> None:
    if state.dependencies is None:
        raise RuntimeError("Worker dependencies are not composed")
    background = state.dependencies.background
    await _start_with_cleanup(background.start, background.stop, resource="background")


async def _stop_background(state: _WorkerState) -> None:
    if state.dependencies is not None:
        await state.dependencies.background.stop()


class BackgroundWorker:
    """Run one worker lifecycle without importing FastAPI."""

    def __init__(
        self,
        *,
        composition_root: CompositionRoot | None = None,
        registry: JobRegistry | None = None,
    ) -> None:
        self._root = composition_root or CompositionRoot(settings)
        self._registry = registry

    async def run(self, stop_event: asyncio.Event) -> None:
        supervisor = BackgroundTaskSupervisor()
        lifecycle = ApplicationLifecycle(background=supervisor)
        state = _WorkerState()

        lifecycle.register(
            LifecycleComponent(
                name="configuration",
                initialize=lambda: _initialize_configuration(self._root.settings),
                description="Validated worker settings",
            )
        )
        lifecycle.register(
            LifecycleComponent(
                name="composition",
                initialize=lambda: _compose_worker(
                    lifecycle, supervisor, self._root, self._registry, state
                ),
                release=lambda: _release_worker(state),
                depends_on=("configuration",),
                description="Worker-specific typed dependency bundle",
            )
        )
        lifecycle.register(
            LifecycleComponent(
                name="database",
                initialize=lambda: _start_database(state),
                release=lambda: _stop_database(state),
                depends_on=("composition",),
                mandatory=bool(self._root.settings.database_enabled),
                description="Worker PostgreSQL runtime for owner-authorized durable jobs",
            )
        )
        lifecycle.register(
            LifecycleComponent(
                name="embedding-adapter",
                initialize=lambda: _start_embedding_adapter(state),
                release=lambda: _stop_embedding_adapter(state),
                depends_on=("composition",),
                mandatory=bool(self._root.settings.embedding_gateway_enabled),
                description="Selected independent embedding provider transport",
            )
        )
        lifecycle.register(
            LifecycleComponent(
                name="background",
                initialize=lambda: _start_background(state),
                release=lambda: _stop_background(state),
                depends_on=("database", "embedding-adapter"),
                description="Taskiq runtime startup and graceful shutdown",
            )
        )

        await lifecycle.start()
        logger.info("background_worker_started")
        try:
            dependencies = state.dependencies
            assert dependencies is not None
            if not dependencies.job_registry.task_names:
                raise JobRegistrationError(
                    "A background worker requires at least one registered job contributor"
                )
            # Receive until shutdown begins; the lifecycle then stops the broker
            # and releases resources in reverse order.
            await dependencies.background.consume(stop_event)
        finally:
            logger.info("background_worker_stopping")
            await lifecycle.shutdown()
            state.dependencies = None
            logger.info("background_worker_stopped")


async def _run_until_signal() -> None:
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            continue
    worker = BackgroundWorker()
    await worker.run(stop_event)


def run() -> None:
    """Console entrypoint: ``python -m waxprep.worker`` / ``waxprep-worker``."""
    asyncio.run(_run_until_signal())


if __name__ == "__main__":
    run()
