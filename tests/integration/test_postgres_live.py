"""Live PostgreSQL adapter integration tests.

The required CI job supplies real PostgreSQL 18 and 19 services through
``WAXPREP_TEST_POSTGRES_<MAJOR>_URL``. Local runs without those variables skip
rather than silently substituting a fake database.
"""

from __future__ import annotations

import asyncio
import os
from uuid import uuid4

import pytest

from waxprep.config import Settings
from waxprep.database.postgres import PostgresDatabase

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("major", (18, 19))
def test_real_postgres_startup_and_session_factory(major: int) -> None:
    """Prove the selected async driver connects and runs a real session query."""
    database_url = os.environ.get(f"WAXPREP_TEST_POSTGRES_{major}_URL")
    if not database_url:
        pytest.skip(f"PostgreSQL {major} service URL is not configured")

    settings = Settings(
        _env_file=None,
        database_enabled=True,
        database_url=database_url,
        # CI service containers do not configure TLS; production defaults remain
        # verify-full and are not modified for this isolated integration test.
        database_tls_mode="disable",
    )
    runtime = PostgresDatabase(settings)

    async def scenario() -> None:
        from sqlalchemy import text

        await runtime.start()
        try:
            assert runtime.active is True
            async with runtime.sessions() as session:
                result = await session.execute(
                    text("SELECT current_setting('server_version_num')::integer")
                )
                version_num = result.scalar_one()
                assert version_num // 10_000 == major
                assert (await session.execute(text("SELECT 1"))).scalar_one() == 1
        finally:
            await runtime.stop()
        assert runtime.active is False

    asyncio.run(scenario())


@pytest.mark.parametrize("major", (18, 19))
def test_real_postgres_transaction_commit_rollback_and_unique_race(major: int) -> None:
    """Prove atomic scopes and DB-enforced uniqueness on each supported major."""
    database_url = os.environ.get(f"WAXPREP_TEST_POSTGRES_{major}_URL")
    if not database_url:
        pytest.skip(f"PostgreSQL {major} service URL is not configured")

    settings = Settings(
        _env_file=None,
        database_enabled=True,
        database_url=database_url,
        database_tls_mode="disable",
    )
    runtime = PostgresDatabase(settings)
    table = f"waxprep_stage24_transaction_{uuid4().hex}"

    async def scenario() -> None:
        from sqlalchemy import text
        from sqlalchemy.exc import IntegrityError

        await runtime.start()
        try:
            async with runtime.transaction() as session:
                await session.execute(
                    text(f'CREATE TABLE "{table}" (id integer PRIMARY KEY, value text NOT NULL)')
                )
                await session.execute(
                    text(f'INSERT INTO "{table}" (id, value) VALUES (1, :value)'),
                    {"value": "committed"},
                )

            async with runtime.transaction() as session:
                assert await session.scalar(text(f'SELECT count(*) FROM "{table}"')) == 1

            arrivals = 0
            both_ready = asyncio.Event()

            async def insert_same_primary_key() -> None:
                nonlocal arrivals
                async with runtime.transaction() as session:
                    arrivals += 1
                    if arrivals == 2:
                        both_ready.set()
                    await both_ready.wait()
                    await session.execute(
                        text(f'INSERT INTO "{table}" (id, value) VALUES (2, :value)'),
                        {"value": "concurrent"},
                    )

            outcomes = await asyncio.gather(
                insert_same_primary_key(), insert_same_primary_key(), return_exceptions=True
            )
            assert sum(outcome is None for outcome in outcomes) == 1
            failures = [outcome for outcome in outcomes if isinstance(outcome, BaseException)]
            assert len(failures) == 1
            assert isinstance(failures[0], IntegrityError)

            class ExpectedRollbackError(Exception):
                pass

            try:
                async with runtime.transaction() as session:
                    await session.execute(
                        text(f'INSERT INTO "{table}" (id, value) VALUES (3, :value)'),
                        {"value": "must roll back"},
                    )
                    raise ExpectedRollbackError
            except ExpectedRollbackError:
                pass

            async with runtime.transaction() as session:
                result = await session.execute(text(f'SELECT id, value FROM "{table}" ORDER BY id'))
                assert result.all() == [(1, "committed"), (2, "concurrent")]
        finally:
            if runtime.active:
                from sqlalchemy import text

                async with runtime.engine.begin() as connection:
                    await connection.execute(text(f'DROP TABLE IF EXISTS "{table}"'))
                await runtime.stop()

    asyncio.run(scenario())
