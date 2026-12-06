"""Stage 21 database selection and application lifecycle wiring."""

from __future__ import annotations

import asyncio

import pytest

from waxprep.adapters.fake_channel import FakeChannelAdapter
from waxprep.adapters.fake_model import FakeModelAdapter
from waxprep.adapters.fake_tool import FakeTool
from waxprep.composition import CompositionRoot
from waxprep.composition.application import _start_database, register_application_components
from waxprep.composition.bundles import AdapterSelection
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

    async def start(self) -> None:
        self.started += 1
        if self.fail_start:
            raise DatabaseConnectionError("test database unavailable")

    async def stop(self) -> None:
        self.stopped += 1
        if self.fail_stop:
            raise RuntimeError("fake database disposal failed")


class FakeSession:
    def __init__(self) -> None:
        self.statements: list[str] = []

    async def __aenter__(self) -> FakeSession:
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None

    async def execute(self, statement: str) -> int:
        self.statements.append(statement)
        return 1


class FakeSessionFactory:
    def __init__(self) -> None:
        self.sessions: list[FakeSession] = []

    def __call__(self) -> FakeSession:
        session = FakeSession()
        self.sessions.append(session)
        return session


class FakeInfrastructureDatabase(FakeDatabase):
    """Test-only concrete provider with a factory private to composition."""

    def __init__(self) -> None:
        super().__init__()
        self.sessions = FakeSessionFactory()


class SessionProbeAdapter:
    """Test-only adapter receives the provider capability, not app dependencies."""

    def __init__(self, sessions: FakeSessionFactory) -> None:
        self._sessions = sessions

    async def read_probe(self) -> int:
        async with self._sessions() as session:
            return await session.execute("SELECT 1")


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
    assert dependencies.database is not None
    assert callable(dependencies.database.start)
    assert callable(dependencies.database.stop)
    assert not isinstance(dependencies.database, PostgresDatabase)
    assert not hasattr(dependencies.database, "engine")
    assert not hasattr(dependencies.database, "sessions")
    assert dependencies.database.active is False


def test_infrastructure_adapter_receives_sessions_while_application_gets_lifecycle_only() -> None:
    """Prove the selected provider can back an adapter without leaking into app DI."""
    provider = FakeInfrastructureDatabase()
    root = CompositionRoot(enabled_settings(), database_factory=lambda _settings: provider)
    supervisor = BackgroundTaskSupervisor()
    dependencies = root.build(
        lifecycle=ApplicationLifecycle(background=supervisor),
        supervisor=supervisor,
    )
    application_database = dependencies.database
    assert application_database is not None
    assert callable(application_database.start)
    assert callable(application_database.stop)
    assert application_database is not provider
    assert not hasattr(application_database, "sessions")
    adapter = SessionProbeAdapter(provider.sessions)

    async def scenario() -> None:
        await application_database.start()
        assert await adapter.read_probe() == 1
        assert len(provider.sessions.sessions) == 1
        assert provider.sessions.sessions[0].statements == ["SELECT 1"]
        await application_database.stop()

    asyncio.run(scenario())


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


def test_stage33b_pipeline_uses_the_selected_model_adapter_without_local_semantic_fallback() -> (
    None
):
    adapter = FakeModelAdapter()
    root = CompositionRoot(
        Settings(_env_file=None),
        adapters=AdapterSelection(
            channel=FakeChannelAdapter(),
            model=adapter,
            tool=FakeTool(),
        ),
    )
    # Composition owns this concrete provider; keeping it unstarted proves that
    # building ports does not call the model, database or source owner.
    root._database_resource = PostgresDatabase.__new__(PostgresDatabase)
    processor, verifier = root.build_relationship_discovery_model_pipeline()
    assert processor._model is adapter
    assert verifier.model is adapter
    assert processor.provider_name == "configured_waxprep_model_adapter"


def test_stage33b_model_pipeline_requires_composed_database_and_text_adapter() -> None:
    root = CompositionRoot(Settings(_env_file=None))
    with pytest.raises(DatabaseConfigurationError, match="composed PostgreSQL"):
        root.build_relationship_discovery_model_pipeline()

    root._database_resource = PostgresDatabase.__new__(PostgresDatabase)

    class NoTextModel:
        name = "no-text-model"

        async def generate(self, request):
            return None

    root._adapters = AdapterSelection(
        channel=FakeChannelAdapter(),
        model=NoTextModel(),
        tool=FakeTool(),
    )
    with pytest.raises(TypeError, match="text-generation port"):
        root.build_relationship_discovery_model_pipeline()
