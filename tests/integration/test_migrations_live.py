"""Live Alembic upgrade, concurrency-lock, version, and downgrade checks."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from subprocess import PIPE, Popen, TimeoutExpired

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from waxprep.database.migration_lock import MIGRATION_LOCK_KEY

pytestmark = pytest.mark.integration

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def _migration_environment(major: int) -> dict[str, str]:
    url = os.environ.get(f"WAXPREP_TEST_POSTGRES_{major}_URL")
    if not url:
        pytest.skip(f"PostgreSQL {major} service URL is not configured")
    environment = os.environ.copy()
    environment.update({
        "WAXPREP_DATABASE_ENABLED": "true",
        "WAXPREP_DATABASE_URL": url,
        "WAXPREP_DATABASE_TLS_MODE": "disable",
    })
    return environment


def _run_alembic(environment: dict[str, str], *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "alembic.ini", *arguments],
        check=True,
        capture_output=True,
        text=True,
        cwd=REPOSITORY_ROOT,
        env=environment,
        timeout=45,
    )


def _run_migration_scenario(major: int, tmp_path: Path) -> None:
    """Run competing upgrades, verify revision state, then downgrade safely."""
    environment = _migration_environment(major)
    signal_file = tmp_path / f"postgres-{major}-migration-lock-held"
    holder_environment = environment | {"WAXPREP_TEST_LOCK_SIGNAL": str(signal_file)}
    namespace, lock = MIGRATION_LOCK_KEY
    holder_script = f"""
import asyncio
import os
from pathlib import Path
import asyncpg

async def main():
    connection = await asyncpg.connect(
        os.environ["WAXPREP_DATABASE_URL"].replace(
            "postgresql+asyncpg://", "postgresql://", 1
        ),
        ssl="disable",
        timeout=5
    )
    try:
        await connection.execute(
            "SELECT pg_advisory_lock($1, $2)", {namespace}, {lock}
        )
        Path(os.environ["WAXPREP_TEST_LOCK_SIGNAL"]).touch()
        await asyncio.sleep(1.5)
        await connection.execute(
            "SELECT pg_advisory_unlock($1, $2)", {namespace}, {lock}
        )
    finally:
        await connection.close()

asyncio.run(main())
"""
    holder = Popen(
        [sys.executable, "-c", holder_script],
        cwd=REPOSITORY_ROOT,
        env=holder_environment,
        stdout=PIPE,
        stderr=PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 10
        while not signal_file.exists():
            if holder.poll() is not None:
                stdout, stderr = holder.communicate()
                raise RuntimeError(f"migration lock holder exited early: {stdout}\n{stderr}")
            if time.monotonic() >= deadline:
                raise TimeoutError("migration lock holder did not acquire its lock")
            time.sleep(0.02)

        # Separate Alembic processes now start while another session definitely
        # holds the lock; after release, both upgrades must complete successfully.
        with ThreadPoolExecutor(max_workers=2) as executor:
            runs = tuple(
                executor.submit(_run_alembic, environment, "upgrade", "head") for _ in range(2)
            )
            for future in runs:
                future.result(timeout=60)
    finally:
        try:
            stdout, stderr = holder.communicate(timeout=10)
        except TimeoutExpired:
            holder.kill()
            stdout, stderr = holder.communicate()
            raise RuntimeError(f"migration lock holder timed out: {stdout}\n{stderr}")
        if holder.returncode != 0:
            raise RuntimeError(f"migration lock holder failed: {stdout}\n{stderr}")
        assert holder.returncode == 0

    url = environment["WAXPREP_DATABASE_URL"]

    async def inspect_revision() -> None:
        engine = create_async_engine(url, connect_args={"ssl": "disable", "timeout": 5})
        try:
            async with engine.connect() as connection:
                schema_exists = await connection.scalar(
                    text("SELECT to_regnamespace('waxprep') IS NOT NULL")
                )
                revision = await connection.scalar(
                    text("SELECT version_num FROM public.alembic_version")
                )
                assert schema_exists is True
                assert revision == "22a000000000"
        finally:
            await engine.dispose()

    asyncio.run(inspect_revision())

    _run_alembic(environment, "check")
    _run_alembic(environment, "downgrade", "base")

    async def inspect_downgrade() -> None:
        engine = create_async_engine(url, connect_args={"ssl": "disable", "timeout": 5})
        try:
            async with engine.connect() as connection:
                schema_exists = await connection.scalar(
                    text("SELECT to_regnamespace('waxprep') IS NOT NULL")
                )
                revision_table_exists = await connection.scalar(
                    text("SELECT to_regclass('public.alembic_version') IS NOT NULL")
                )
                assert schema_exists is False
                assert revision_table_exists is True
        finally:
            await engine.dispose()

    asyncio.run(inspect_downgrade())


@pytest.mark.parametrize("major", (18, 19))
def test_live_migrations_run_on_supported_postgres(major: int, tmp_path: Path) -> None:
    """Exercise each major with an isolated service and temporary lock signal."""
    _run_migration_scenario(major, tmp_path)
