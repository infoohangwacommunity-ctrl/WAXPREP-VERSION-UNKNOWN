"""Live PostgreSQL adapter integration tests.

The required CI job supplies real PostgreSQL 18 and 19 services through
``WAXPREP_TEST_POSTGRES_<MAJOR>_URL``. Local runs without those variables skip
rather than silently substituting a fake database.
"""

from __future__ import annotations

import asyncio
import os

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
