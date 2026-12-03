"""Stage 21 database selection and application lifecycle wiring."""

from __future__ import annotations

import asyncio

import pytest

from waxprep.composition import CompositionRoot
from waxprep.composition.application import _start_database, register_application_components
from waxprep.composition.errors import CompositionError
from waxprep.composition.state import AppState
from waxprep.config import Settings
from waxprep.database.errors import DatabaseConfigurationError, DatabaseConnectionError
from waxprep.database.postgres import PostgresDatabase
from waxprep.database.runtime import DatabaseRuntime
from waxprep.lifecycle import ApplicationLifecycle, BackgroundTaskSupervisor


class FakeDatabase:
    def __init__(self, *, fail_start: bool = False, fail_stop: bool = False) -> None:
        self.started = 0
        self.stopped = 0
        self.fail_start = fail_start
        self.fail_stop = fail_stop

    @property
    def active(self) -> bool:
        return self.started > self.stopped

    @property
    def engine(self) -> object:
        return object()

    @property
    def sessions(self) -> object:
        return object()

    async def start(self) -> None:
        self.started += 1
        if self.fail_start:
            raise DatabaseConnectionError("test database unavailable")

    async def stop(self) -> None:
        self.stopped += 1
        if self.fail_stop:
            raise RuntimeError("fake database disposal failed")


def enabled_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_enabled=True,
        database_url="postgresql://waxprep:local-only@localhost/waxprep",
    )


def test_composition_disables_database_by_default() -> None:
    root = CompositionRoot(Settings(_env_file=None))
    lifecycle = ApplicationLifecycle(background=BackgroundTaskSupervisor())
    dependencies = root.build(
        lifecycle=lifecycle,
        supervisor=BackgroundTaskSupervisor(),
    )
    assert dependencies.database is None


def test_composition_selects_default_lazy_postgres_runtime_when_enabled() -> None:
    root = CompositionRoot(enabled_settings())
    supervisor = BackgroundTaskSupervisor()
    dependencies = root.build(
        lifecycle=ApplicationLifecycle(background=supervisor),
        supervisor=supervisor,
    )
    assert isinstance(dependencies.database, PostgresDatabase)
    assert dependencies.database.active is False


def test_composition_rejects_factory_that_returns_no_runtime() -> None:
    root = CompositionRoot(enabled_settings(), database_factory=lambda _settings: None)  # type: ignore[arg-type]
    supervisor = BackgroundTaskSupervisor()

    with pytest.raises(DatabaseConfigurationError, match="returned no runtime"):
        root.build(
            lifecycle=ApplicationLifecycle(background=supervisor),
            supervisor=supervisor,
        )


def test_application_lifecycle_starts_and_stops_injected_database() -> None:
    runtime = FakeDatabase()
    settings = enabled_settings()
    root = CompositionRoot(settings, database_factory=lambda _settings: runtime)
    supervisor = BackgroundTaskSupervisor()
    lifecycle = ApplicationLifecycle(background=supervisor)
    register_application_components(lifecycle, AppState(), supervisor, root)

    async def scenario() -> None:
        report = await lifecycle.start()
        assert report.final_state.value == "ready"
        assert runtime.started == 1
        await lifecycle.shutdown()
        assert runtime.stopped == 1

    asyncio.run(scenario())


def test_database_startup_failure_aborts_lifecycle_without_leaking_runtime() -> None:
    runtime = FakeDatabase(fail_start=True)
    settings = enabled_settings()
    root = CompositionRoot(settings, database_factory=lambda _settings: runtime)
    supervisor = BackgroundTaskSupervisor()
    lifecycle = ApplicationLifecycle(background=supervisor)
    register_application_components(lifecycle, AppState(), supervisor, root)

    async def scenario() -> None:
        with pytest.raises(DatabaseConnectionError):
            await lifecycle.start()
        assert runtime.started == 1
        assert runtime.stopped == 1

    asyncio.run(scenario())


def test_failed_database_cleanup_is_attached_without_masking_startup_error() -> None:
    runtime = FakeDatabase(fail_start=True, fail_stop=True)
    root = CompositionRoot(enabled_settings(), database_factory=lambda _settings: runtime)
    supervisor = BackgroundTaskSupervisor()
    lifecycle = ApplicationLifecycle(background=supervisor)
    register_application_components(lifecycle, AppState(), supervisor, root)

    async def scenario() -> None:
        with pytest.raises(DatabaseConnectionError, match="test database unavailable") as captured:
            await lifecycle.start()
        assert "fake database disposal failed" in captured.value.__notes__[0]

    asyncio.run(scenario())


def test_missing_composed_dependencies_fail_database_startup() -> None:
    async def scenario() -> None:
        with pytest.raises(CompositionError, match="without composed dependencies"):
            await _start_database(AppState())

    asyncio.run(scenario())


def test_enabled_database_cannot_be_silently_omitted_by_override() -> None:
    root = CompositionRoot(enabled_settings(), overrides={DatabaseRuntime: None})
    supervisor = BackgroundTaskSupervisor()
    lifecycle = ApplicationLifecycle(background=supervisor)
    register_application_components(lifecycle, AppState(), supervisor, root)

    async def scenario() -> None:
        with pytest.raises(DatabaseConfigurationError, match="no database runtime"):
            await lifecycle.start()

    asyncio.run(scenario())
