"""Alembic environment for the single WaxPrep PostgreSQL migration stream.

Connection details come only from validated WAXPREP_* settings. This file is
invoked explicitly by Alembic; application startup never imports or runs it.
"""

from __future__ import annotations

import asyncio
from collections.abc import MutableMapping
from logging.config import fileConfig
from typing import Literal

from alembic import context
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

import waxprep.database.conversation_schema  # noqa: F401
import waxprep.database.embedding_profiles_schema  # noqa: F401
import waxprep.database.embedding_schema  # noqa: F401
import waxprep.database.embedding_work_schema  # noqa: F401
import waxprep.database.identity_schema  # noqa: F401
import waxprep.database.notebook_knowledge_schema  # noqa: F401
import waxprep.database.notebook_schema  # noqa: F401
import waxprep.database.object_schema  # noqa: F401
import waxprep.database.relationship_discovery_infrastructure_schema  # noqa: F401
import waxprep.database.relationship_discovery_schema  # noqa: F401
from waxprep.config import Settings
from waxprep.database.migration_lock import run_with_migration_lock
from waxprep.database.schema import (
    APPLICATION_SCHEMA,
    MIGRATION_VERSION_SCHEMA,
    MIGRATION_VERSION_TABLE,
    metadata,
)

config = context.config
IncludeNameType = Literal[
    "schema",
    "table",
    "column",
    "index",
    "unique_constraint",
    "foreign_key_constraint",
    "check_constraint",
]
IncludeNameParents = MutableMapping[
    Literal["schema_name", "table_name", "schema_qualified_table_name"], str | None
]

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)


def _load_settings() -> Settings:
    """Require explicit DB enablement and URL without exposing secret values."""
    settings = Settings()
    if not settings.database_enabled:
        raise RuntimeError(
            "Database migrations require WAXPREP_DATABASE_ENABLED=true; "
            "the application does not run migrations automatically"
        )
    if settings.database_url is None:
        raise RuntimeError("Database migrations require WAXPREP_DATABASE_URL")
    return settings


def _include_name(
    name: str | None,
    type_: IncludeNameType,
    parent_names: IncludeNameParents,
) -> bool:
    """Limit autogenerate reflection to WaxPrep-owned objects only."""
    if type_ == "schema":
        return name == APPLICATION_SCHEMA
    schema_name = parent_names.get("schema_name")
    return schema_name == APPLICATION_SCHEMA


def _configure(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=metadata,
        include_schemas=True,
        include_name=_include_name,
        compare_type=True,
        compare_server_default=False,
        version_table=MIGRATION_VERSION_TABLE,
        version_table_schema=MIGRATION_VERSION_SCHEMA,
        transactional_ddl=True,
        transaction_per_migration=True,
    )


def _run_sync_migrations(connection: Connection) -> None:
    _configure(connection)

    def migrate() -> None:
        with context.begin_transaction():
            context.run_migrations()

    run_with_migration_lock(connection, migrate)


def run_migrations_offline() -> None:
    """Render SQL without opening a connection (no lock or execution occurs)."""
    settings = _load_settings()
    assert settings.database_url is not None
    context.configure(
        url=settings.database_url.get_secret_value(),
        target_metadata=metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_schemas=True,
        include_name=_include_name,
        compare_type=True,
        compare_server_default=False,
        version_table=MIGRATION_VERSION_TABLE,
        version_table_schema=MIGRATION_VERSION_SCHEMA,
        transactional_ddl=True,
        transaction_per_migration=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def _run_async_migrations() -> None:
    settings = _load_settings()
    assert settings.database_url is not None
    engine = create_async_engine(
        settings.database_url.get_secret_value(),
        poolclass=NullPool,
        connect_args={
            "timeout": settings.database_connect_timeout_seconds,
            "ssl": settings.database_tls_mode,
        },
    )
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_run_sync_migrations)
    finally:
        await engine.dispose()


def run_migrations_online() -> None:
    """Run migrations over one non-pooled connection and release it reliably."""
    asyncio.run(_run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
