"""PostgreSQL connection runtime built on SQLAlchemy 2 and asyncpg.

This module is imported only when database support is explicitly enabled. It
creates no connection at import time. The engine is verified at lifecycle start,
uses a bounded pool with pre-ping, exposes an async session factory, and is
explicitly disposed at shutdown. SQL/schema ownership is intentionally out of
scope for this connection adapter.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from typing import Any

from waxprep.config import Settings
from waxprep.database.errors import DatabaseConfigurationError, DatabaseConnectionError


class PostgresDatabase:
    """Manage one SQLAlchemy async engine and asyncpg session factory.

    The engine and session factory are constructed lazily at ``start()``. This
    keeps import/configuration safe when the optional database extra is absent,
    and ensures resources are created inside the owning application lifecycle.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        engine_factory: Callable[..., Any] | None = None,
        session_factory_builder: Callable[..., Any] | None = None,
    ) -> None:
        self._settings = settings
        self._engine_factory = engine_factory
        self._session_factory_builder = session_factory_builder
        self._engine: Any = None
        self._sessions: Any = None
        self._active = False

    @property
    def active(self) -> bool:
        """Whether startup connectivity verification has succeeded."""
        return self._active

    @property
    def engine(self) -> Any:
        """Return the started SQLAlchemy engine, or raise before startup."""
        if self._engine is None or not self._active:
            raise DatabaseConnectionError("The database runtime has not started")
        return self._engine

    @property
    def sessions(self) -> Any:
        """Return the async session factory, available only after startup."""
        if self._sessions is None or not self._active:
            raise DatabaseConnectionError("The database runtime has not started")
        return self._sessions

    @asynccontextmanager
    async def transaction(self) -> AsyncGenerator[Any]:
        """Yield a fresh session in one all-or-nothing transaction.

        A normal context exit commits. An exception or cancellation rolls back;
        SQLAlchemy's sessionmaker context also closes the task-local session.
        Retry policy is intentionally left to the caller because repeating a
        transaction is safe only when its operation is known to be repeatable.
        """
        async with self.sessions.begin() as session:
            yield session

    async def start(self) -> None:
        """Create the async engine, verify ``SELECT 1`` and prepare sessions.

        Driver/connectivity errors are wrapped in a stable, secret-free error;
        the underlying exception remains chained for diagnostics. Startup failure
        disposes any partially created engine before propagating.
        """
        if self._active:
            return
        if self._settings.database_url is None:
            raise DatabaseConfigurationError(
                "Database support is enabled but WAXPREP_DATABASE_URL is missing"
            )

        try:
            engine_factory, session_builder = self._factories()
            url = self._settings.database_url.get_secret_value()
            self._engine = engine_factory(
                url,
                pool_pre_ping=True,
                pool_size=self._settings.database_pool_size,
                max_overflow=self._settings.database_max_overflow,
                pool_timeout=self._settings.database_pool_timeout_seconds,
                pool_recycle=(
                    self._settings.database_pool_recycle_seconds
                    if self._settings.database_pool_recycle_seconds > 0
                    else -1
                ),
                connect_args={
                    "timeout": self._settings.database_connect_timeout_seconds,
                    "ssl": self._settings.database_tls_mode,
                },
            )
            self._sessions = session_builder(self._engine, expire_on_commit=False)
            from sqlalchemy import text

            async with self._engine.connect() as connection:
                result = await connection.execute(text("SELECT 1"))
                if result.scalar_one() != 1:
                    raise RuntimeError("database startup probe returned an unexpected result")
        except BaseException as exc:
            try:
                await self._dispose_after_failed_start()
            except Exception as cleanup_error:
                exc.add_note(
                    f"Database engine disposal after startup failure also failed: {cleanup_error!r}"
                )
            if isinstance(exc, DatabaseConfigurationError):
                raise
            if isinstance(exc, Exception):
                raise DatabaseConnectionError(
                    "The configured PostgreSQL service could not be reached during startup"
                ) from exc
            raise
        self._active = True

    async def stop(self) -> None:
        """Dispose the engine; safe to call repeatedly and after partial start."""
        engine, self._engine = self._engine, None
        self._sessions = None
        self._active = False
        if engine is not None:
            await engine.dispose()

    async def _dispose_after_failed_start(self) -> None:
        engine, self._engine = self._engine, None
        self._sessions = None
        self._active = False
        if engine is not None:
            await engine.dispose()

    def _factories(self) -> tuple[Callable[..., Any], Callable[..., Any]]:
        engine_factory = self._engine_factory
        session_builder = self._session_factory_builder
        if engine_factory is not None and session_builder is not None:
            return engine_factory, session_builder
        if engine_factory is not None or session_builder is not None:
            raise DatabaseConfigurationError(
                "Database test factories must be supplied as a complete pair"
            )
        try:
            import asyncpg  # noqa: F401 - fail clearly before constructing an engine
            from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
        except ImportError as exc:
            raise DatabaseConfigurationError(
                "Database support requires the optional 'database' extra, including asyncpg"
            ) from exc
        return create_async_engine, async_sessionmaker
