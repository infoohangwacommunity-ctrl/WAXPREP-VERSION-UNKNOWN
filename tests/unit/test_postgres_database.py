"""Stage 21 PostgreSQL runtime lifecycle contract (offline fake engine)."""

from __future__ import annotations

import asyncio
import builtins
from types import SimpleNamespace
from typing import Any

import pytest

from waxprep.config import Settings
from waxprep.database.errors import DatabaseConfigurationError, DatabaseConnectionError
from waxprep.database.postgres import PostgresDatabase
from waxprep.database.runtime import DatabaseRuntime


def test_application_database_runtime_contract_exposes_lifecycle_only() -> None:
    """Application bundles cannot type-check against raw engine/session access."""
    assert {"active", "start", "stop"}.issubset(DatabaseRuntime.__dict__)
    assert "engine" not in DatabaseRuntime.__dict__
    assert "sessions" not in DatabaseRuntime.__dict__


class FakeResult:
    def __init__(self, value: int = 1) -> None:
        self.value = value

    def scalar_one(self) -> int:
        return self.value


class FakeConnection:
    def __init__(
        self,
        *,
        failure: BaseException | None = None,
        result_value: int = 1,
    ) -> None:
        self.failure = failure
        self.result_value = result_value
        self.statements: list[str] = []

    async def __aenter__(self) -> FakeConnection:
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None

    async def execute(self, statement: Any) -> FakeResult:
        self.statements.append(str(statement))
        if self.failure is not None:
            raise self.failure
        return FakeResult(self.result_value)


class FakeEngine:
    def __init__(self, connection: FakeConnection) -> None:
        self.connection_value = connection
        self.disposed = False

    def connect(self) -> FakeConnection:
        return self.connection_value

    async def dispose(self) -> None:
        self.disposed = True


class FailingDisposeEngine(FakeEngine):
    async def dispose(self) -> None:
        raise RuntimeError("cleanup refused")


class FakeTransactionSession:
    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0


class FakeTransactionContext:
    def __init__(self, session: FakeTransactionSession) -> None:
        self.session = session

    async def __aenter__(self) -> FakeTransactionSession:
        return self.session

    async def __aexit__(self, exc_type: object, *_args: object) -> bool:
        if exc_type is None:
            self.session.commits += 1
        else:
            self.session.rollbacks += 1
        return False


class FakeTransactionalSessionFactory:
    def __init__(self) -> None:
        self.sessions: list[FakeTransactionSession] = []

    def begin(self) -> FakeTransactionContext:
        session = FakeTransactionSession()
        self.sessions.append(session)
        return FakeTransactionContext(session)


def make_settings(*, recycle_seconds: int = 0) -> Settings:
    return Settings(
        _env_file=None,
        database_enabled=True,
        database_url="postgresql://waxprep:secret@localhost/waxprep",
        database_pool_size=3,
        database_max_overflow=2,
        database_pool_timeout_seconds=7.5,
        database_pool_recycle_seconds=recycle_seconds,
        database_connect_timeout_seconds=4,
        database_tls_mode="verify-full",
    )


def test_runtime_builds_bounded_engine_and_verifies_connectivity() -> None:
    captured: dict[str, Any] = {}
    connection = FakeConnection()
    engine = FakeEngine(connection)

    def engine_factory(url: str, **kwargs: Any) -> FakeEngine:
        captured.update(url=url, **kwargs)
        return engine

    def session_builder(actual_engine: FakeEngine, **kwargs: Any) -> object:
        captured["session_engine"] = actual_engine
        captured["session_kwargs"] = kwargs
        return object()

    runtime = PostgresDatabase(
        make_settings(),
        engine_factory=engine_factory,
        session_factory_builder=session_builder,
    )

    async def scenario() -> None:
        assert runtime.active is False
        with pytest.raises(DatabaseConnectionError, match="not started"):
            _ = runtime.engine
        with pytest.raises(DatabaseConnectionError, match="not started"):
            _ = runtime.sessions
        await runtime.start()
        await runtime.start()
        assert runtime.active is True
        assert runtime.engine is engine
        assert runtime.sessions is not None
        assert captured["url"] == "postgresql+asyncpg://waxprep:secret@localhost/waxprep"
        assert captured["pool_pre_ping"] is True
        assert captured["pool_size"] == 3
        assert captured["max_overflow"] == 2
        assert captured["pool_timeout"] == 7.5
        assert captured["pool_recycle"] == -1
        assert captured["connect_args"] == {"timeout": 4, "ssl": "verify-full"}
        assert captured["session_engine"] is engine
        assert captured["session_kwargs"] == {"expire_on_commit": False}
        assert connection.statements == ["SELECT 1"]
        await runtime.stop()
        await runtime.stop()
        assert engine.disposed is True
        assert runtime.active is False

    asyncio.run(scenario())


def test_positive_pool_recycle_is_applied() -> None:
    settings = make_settings(recycle_seconds=1200)
    captured: dict[str, Any] = {}
    engine = FakeEngine(FakeConnection())
    runtime = PostgresDatabase(
        settings,
        engine_factory=lambda _url, **kwargs: captured.update(kwargs) or engine,
        session_factory_builder=lambda *_args, **_kwargs: object(),
    )

    async def scenario() -> None:
        await runtime.start()
        assert captured["pool_recycle"] == 1200
        await runtime.stop()

    asyncio.run(scenario())


def test_start_failure_disposes_partial_engine_and_exposes_safe_error() -> None:
    engine = FakeEngine(FakeConnection(failure=OSError("password=secret")))
    runtime = PostgresDatabase(
        make_settings(),
        engine_factory=lambda *_args, **_kwargs: engine,
        session_factory_builder=lambda *_args, **_kwargs: object(),
    )

    async def scenario() -> None:
        with pytest.raises(DatabaseConnectionError) as captured:
            await runtime.start()
        assert "secret" not in str(captured.value)
        assert engine.disposed is True
        assert runtime.active is False

    asyncio.run(scenario())


def test_cleanup_failure_is_not_allowed_to_mask_startup_failure() -> None:
    engine = FailingDisposeEngine(FakeConnection(failure=OSError("connect failed")))
    runtime = PostgresDatabase(
        make_settings(),
        engine_factory=lambda *_args, **_kwargs: engine,
        session_factory_builder=lambda *_args, **_kwargs: object(),
    )

    async def scenario() -> None:
        with pytest.raises(DatabaseConnectionError) as captured:
            await runtime.start()
        assert captured.value.__cause__ is not None
        assert "cleanup refused" in captured.value.__cause__.__notes__[0]
        assert runtime.active is False

    asyncio.run(scenario())


def test_cancelled_start_disposes_engine_and_propagates_cancellation() -> None:
    engine = FakeEngine(FakeConnection(failure=asyncio.CancelledError()))
    runtime = PostgresDatabase(
        make_settings(),
        engine_factory=lambda *_args, **_kwargs: engine,
        session_factory_builder=lambda *_args, **_kwargs: object(),
    )

    async def scenario() -> None:
        with pytest.raises(asyncio.CancelledError):
            await runtime.start()
        assert engine.disposed is True
        assert runtime.active is False

    asyncio.run(scenario())


def test_unexpected_probe_result_disposes_engine() -> None:
    engine = FakeEngine(FakeConnection(result_value=0))
    runtime = PostgresDatabase(
        make_settings(),
        engine_factory=lambda *_args, **_kwargs: engine,
        session_factory_builder=lambda *_args, **_kwargs: object(),
    )

    async def scenario() -> None:
        with pytest.raises(DatabaseConnectionError, match="could not be reached"):
            await runtime.start()
        assert engine.disposed is True
        assert runtime.active is False

    asyncio.run(scenario())


def test_missing_optional_driver_extra_fails_clearly(monkeypatch: pytest.MonkeyPatch) -> None:
    original_import = builtins.__import__

    def import_without_asyncpg(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "asyncpg":
            raise ImportError("driver intentionally hidden for test")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", import_without_asyncpg)
    runtime = PostgresDatabase(make_settings())

    async def scenario() -> None:
        with pytest.raises(DatabaseConfigurationError, match="optional 'database' extra"):
            await runtime.start()
        assert runtime.active is False

    asyncio.run(scenario())


def test_default_factories_use_async_sqlalchemy_dialect(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}
    engine = FakeEngine(FakeConnection())
    original_import = builtins.__import__

    def engine_factory(url: str, **kwargs: Any) -> FakeEngine:
        captured.update(url=url, **kwargs)
        return engine

    def import_for_default_runtime(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "asyncpg":
            return SimpleNamespace(__name__="asyncpg")
        if name == "sqlalchemy.ext.asyncio":
            return SimpleNamespace(
                create_async_engine=engine_factory,
                async_sessionmaker=lambda *_args, **_kwargs: object(),
            )
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", import_for_default_runtime)
    runtime = PostgresDatabase(make_settings())

    async def scenario() -> None:
        await runtime.start()
        assert captured["url"].startswith("postgresql+asyncpg://")
        await runtime.stop()

    asyncio.run(scenario())


def test_missing_database_url_fails_before_import_or_connect() -> None:
    runtime = PostgresDatabase(
        Settings(_env_file=None),
        engine_factory=lambda *_args, **_kwargs: pytest.fail("engine must not be created"),
        session_factory_builder=lambda *_args, **_kwargs: pytest.fail(
            "session factory must not be built"
        ),
    )

    async def scenario() -> None:
        with pytest.raises(DatabaseConfigurationError, match="DATABASE_URL is missing"):
            await runtime.start()

    asyncio.run(scenario())


def test_engine_and_session_factories_must_be_supplied_together() -> None:
    runtime = PostgresDatabase(
        make_settings(),
        engine_factory=lambda *_args, **_kwargs: object(),
    )

    async def scenario() -> None:
        with pytest.raises(DatabaseConfigurationError, match="complete pair"):
            await runtime.start()

    asyncio.run(scenario())


@pytest.mark.unit
def test_transaction_commits_and_closes_on_normal_exit() -> None:
    sessions = FakeTransactionalSessionFactory()
    runtime = PostgresDatabase(
        make_settings(),
        engine_factory=lambda *_args, **_kwargs: FakeEngine(FakeConnection()),
        session_factory_builder=lambda *_args, **_kwargs: sessions,
    )

    async def scenario() -> None:
        await runtime.start()
        async with runtime.transaction() as session:
            assert session is sessions.sessions[0]
        await runtime.stop()

    asyncio.run(scenario())
    assert len(sessions.sessions) == 1
    assert sessions.sessions[0].commits == 1
    assert sessions.sessions[0].rollbacks == 0


@pytest.mark.unit
def test_transaction_rolls_back_and_propagates_failure() -> None:
    sessions = FakeTransactionalSessionFactory()
    runtime = PostgresDatabase(
        make_settings(),
        engine_factory=lambda *_args, **_kwargs: FakeEngine(FakeConnection()),
        session_factory_builder=lambda *_args, **_kwargs: sessions,
    )
    expected = ValueError("operation failed")

    async def scenario() -> None:
        await runtime.start()
        with pytest.raises(ValueError, match="operation failed") as captured:
            async with runtime.transaction():
                raise expected
        assert captured.value is expected
        await runtime.stop()

    asyncio.run(scenario())
    assert len(sessions.sessions) == 1
    assert sessions.sessions[0].commits == 0
    assert sessions.sessions[0].rollbacks == 1


@pytest.mark.unit
def test_concurrent_transactions_receive_distinct_sessions() -> None:
    sessions = FakeTransactionalSessionFactory()
    runtime = PostgresDatabase(
        make_settings(),
        engine_factory=lambda *_args, **_kwargs: FakeEngine(FakeConnection()),
        session_factory_builder=lambda *_args, **_kwargs: sessions,
    )

    async def scenario() -> None:
        await runtime.start()
        ready = asyncio.Event()

        async def use_transaction() -> FakeTransactionSession:
            async with runtime.transaction() as session:
                if len(sessions.sessions) == 2:
                    ready.set()
                await ready.wait()
                return session

        first, second = await asyncio.gather(use_transaction(), use_transaction())
        assert first is not second
        await runtime.stop()

    asyncio.run(scenario())
    assert len(sessions.sessions) == 2
    assert all(session.commits == 1 for session in sessions.sessions)


@pytest.mark.unit
def test_transaction_requires_started_database_runtime() -> None:
    runtime = PostgresDatabase(
        make_settings(),
        engine_factory=lambda *_args, **_kwargs: FakeEngine(FakeConnection()),
        session_factory_builder=lambda *_args, **_kwargs: FakeTransactionalSessionFactory(),
    )

    async def scenario() -> None:
        with pytest.raises(DatabaseConnectionError, match="not started"):
            async with runtime.transaction():
                pytest.fail("transaction body must not run")

    asyncio.run(scenario())
