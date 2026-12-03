"""PostgreSQL-backed security boundary fixture used by live migration tests.

The probe table is created and dropped per test run. It is not a product table
and does not imply RLS policies have been installed on future learning data.
"""

from __future__ import annotations

import asyncio
from secrets import token_hex
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import make_url, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from waxprep.config import Settings
from waxprep.database.postgres import PostgresDatabase
from waxprep.identity import TenantAccessDeniedError
from waxprep.security import SecurityContext


async def exercise_live_security_boundary(url: str) -> None:
    """Prove active membership, connection reuse and RLS under a restricted role."""
    admin_engine = create_async_engine(url, connect_args={"ssl": "disable", "timeout": 5})
    role = f"w26_{uuid4().hex[:12]}"
    schema = f"w26_{uuid4().hex[:12]}"
    password = token_hex(32)
    app_engine: PostgresDatabase | None = None

    principal_a, principal_b, principal_c = uuid4(), uuid4(), uuid4()
    shared_tenant, other_tenant = uuid4(), uuid4()
    context_a = SecurityContext(principal_a, shared_tenant)
    context_b = SecurityContext(principal_b, shared_tenant)
    context_c = SecurityContext(principal_c, other_tenant)

    try:
        async with admin_engine.begin() as connection:
            await connection.execute(
                text(
                    f'''CREATE ROLE "{role}" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
                    NOINHERIT NOBYPASSRLS PASSWORD '{password}' '''
                )
            )
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            await connection.execute(
                text(
                    f'''CREATE TABLE "{schema}".probe (
                        id integer PRIMARY KEY,
                        tenant_id uuid NOT NULL,
                        owner_principal_id uuid NOT NULL,
                        payload text NOT NULL
                    )'''
                )
            )
            await connection.execute(
                text(f'ALTER TABLE "{schema}".probe ENABLE ROW LEVEL SECURITY')
            )
            await connection.execute(text(f'ALTER TABLE "{schema}".probe FORCE ROW LEVEL SECURITY'))
            await connection.execute(
                text(
                    f'''CREATE POLICY student_scope ON "{schema}".probe TO "{role}"
                    USING (
                        tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
                        AND owner_principal_id = NULLIF(
                            current_setting('waxprep.principal_id', true), ''
                        )::uuid
                    )
                    WITH CHECK (
                        tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
                        AND owner_principal_id = NULLIF(
                            current_setting('waxprep.principal_id', true), ''
                        )::uuid
                    )'''
                )
            )
            await connection.execute(text(f'GRANT USAGE ON SCHEMA "{schema}" TO "{role}"'))
            await connection.execute(
                text(f'GRANT SELECT, INSERT, UPDATE, DELETE ON "{schema}".probe TO "{role}"')
            )
            await connection.execute(text('GRANT USAGE ON SCHEMA waxprep TO "' + role + '"'))
            await connection.execute(
                text('GRANT SELECT (id, status) ON waxprep.principals TO "' + role + '"')
            )
            await connection.execute(
                text(
                    "GRANT SELECT (principal_id, tenant_id, status) "
                    'ON waxprep.tenant_memberships TO "' + role + '"'
                )
            )
            result = await connection.execute(
                text(
                    "SELECT rolsuper, rolbypassrls, rolcreatedb, rolcreaterole, "
                    "has_any_column_privilege(rolname, 'waxprep.principals', 'UPDATE'), "
                    "has_any_column_privilege(rolname, 'waxprep.tenant_memberships', 'UPDATE') "
                    "FROM pg_roles WHERE rolname=:role"
                ),
                {"role": role},
            )
            assert result.one() == (False, False, False, False, False, False)
            owner = await connection.scalar(
                text(
                    "SELECT tableowner FROM pg_tables WHERE schemaname=:schema AND tablename=:table"
                ),
                {"schema": schema, "table": "probe"},
            )
            assert owner != role

            await connection.execute(
                text("INSERT INTO waxprep.principals (id, status) VALUES (:id, 'active')"),
                [{"id": principal_a}, {"id": principal_b}, {"id": principal_c}],
            )
            await connection.execute(
                text("INSERT INTO waxprep.tenants (id) VALUES (:id)"),
                [{"id": shared_tenant}, {"id": other_tenant}],
            )
            await connection.execute(
                text(
                    "INSERT INTO waxprep.tenant_memberships "
                    "(tenant_id, principal_id, role, status) "
                    "VALUES (:tenant, :principal, 'member', 'active')"
                ),
                [
                    {"tenant": shared_tenant, "principal": principal_a},
                    {"tenant": shared_tenant, "principal": principal_b},
                    {"tenant": other_tenant, "principal": principal_c},
                ],
            )
            await connection.execute(
                text(
                    f'''INSERT INTO "{schema}".probe
                    (id, tenant_id, owner_principal_id, payload)
                    VALUES (:id, :tenant, :owner, :payload)'''
                ),
                [
                    {
                        "id": 1,
                        "tenant": shared_tenant,
                        "owner": principal_a,
                        "payload": "A_PRIVATE",
                    },
                    {
                        "id": 2,
                        "tenant": shared_tenant,
                        "owner": principal_b,
                        "payload": "B_PRIVATE",
                    },
                    {"id": 3, "tenant": other_tenant, "owner": principal_c, "payload": "C_PRIVATE"},
                ],
            )

        app_url = (
            make_url(url)
            .set(username=role, password=password)
            .render_as_string(hide_password=False)
        )
        app_engine = PostgresDatabase(
            Settings(
                database_enabled=True,
                database_url=SecretStr(app_url),
                database_tls_mode="disable",
                database_pool_size=2,
                database_max_overflow=0,
            )
        )
        await app_engine.start()
        try:
            probe = f'"{schema}".probe'
            async with app_engine.authorized_transaction(context_a) as session:
                rows = (
                    await session.execute(text(f"SELECT id, payload FROM {probe} ORDER BY id"))
                ).all()
                assert rows == [(1, "A_PRIVATE")]
                updated = await session.execute(
                    text(f"UPDATE {probe} SET payload='ATTACKED' WHERE id=2")
                )
                deleted = await session.execute(text(f"DELETE FROM {probe} WHERE id=2"))
                assert updated.rowcount == 0
                assert deleted.rowcount == 0
                with pytest.raises(DBAPIError):
                    async with session.begin_nested():
                        await session.execute(
                            text(
                                f"INSERT INTO {probe} (id, tenant_id, owner_principal_id, payload) "
                                "VALUES (4, :tenant, :owner, 'FORGED')"
                            ),
                            {"tenant": shared_tenant, "owner": principal_b},
                        )

            async with app_engine.authorized_transaction(context_b) as session:
                rows = (
                    await session.execute(text(f"SELECT id, payload FROM {probe} ORDER BY id"))
                ).all()
                assert rows == [(2, "B_PRIVATE")]

            with pytest.raises(TenantAccessDeniedError):
                async with app_engine.authorized_transaction(
                    SecurityContext(principal_a, other_tenant)
                ):
                    pytest.fail("non-member must not enter an authorized transaction")

            async with app_engine.transaction() as session:
                rows = (await session.execute(text(f"SELECT id FROM {probe}"))).all()
                assert rows == []
                values = (
                    await session.execute(
                        text(
                            "SELECT current_setting('waxprep.principal_id', true), "
                            "current_setting('waxprep.tenant_id', true)"
                        )
                    )
                ).one()
                assert values[0] in (None, "")
                assert values[1] in (None, "")

            both_started = asyncio.Event()
            started = 0

            async def read_scoped(
                context: SecurityContext,
            ) -> tuple[int, tuple[tuple[int, str], ...]]:
                nonlocal started
                async with app_engine.authorized_transaction(context) as session:
                    backend_pid = await session.scalar(text("SELECT pg_backend_pid()"))
                    started += 1
                    if started == 2:
                        both_started.set()
                    await both_started.wait()
                    rows = (
                        await session.execute(text(f"SELECT id, payload FROM {probe} ORDER BY id"))
                    ).all()
                    return backend_pid, tuple(rows)

            result_a, result_b = await asyncio.wait_for(
                asyncio.gather(read_scoped(context_a), read_scoped(context_b)), timeout=10
            )
            assert result_a[0] != result_b[0]
            assert result_a[1] == ((1, "A_PRIVATE"),)
            assert result_b[1] == ((2, "B_PRIVATE"),)

            # Force actual pooled-connection reuse and verify each new scope
            # replaces the previous request's transaction-local settings.
            await app_engine.stop()
            app_engine = PostgresDatabase(
                Settings(
                    database_enabled=True,
                    database_url=SecretStr(app_url),
                    database_tls_mode="disable",
                    database_pool_size=1,
                    database_max_overflow=0,
                )
            )
            await app_engine.start()

            async def read_sequential(context: SecurityContext) -> tuple[int, tuple[int, ...]]:
                async with app_engine.authorized_transaction(context) as session:
                    pid = await session.scalar(text("SELECT pg_backend_pid()"))
                    ids = tuple(
                        (
                            await session.execute(text(f"SELECT id FROM {probe} ORDER BY id"))
                        ).scalars()
                    )
                    return pid, ids

            sequential_a = await read_sequential(context_a)
            sequential_b = await read_sequential(context_b)
            assert sequential_a[0] == sequential_b[0]
            assert sequential_a[1] == (1,)
            assert sequential_b[1] == (2,)
            async with app_engine.transaction() as session:
                assert (await session.execute(text(f"SELECT id FROM {probe}"))).all() == []
                settings = (
                    await session.execute(
                        text(
                            "SELECT current_setting('waxprep.principal_id', true), "
                            "current_setting('waxprep.tenant_id', true)"
                        )
                    )
                ).one()
                assert settings[0] in (None, "")
                assert settings[1] in (None, "")

            with pytest.raises(RuntimeError, match="operation aborted"):
                async with app_engine.authorized_transaction(context_a):
                    raise RuntimeError("operation aborted")
            async with app_engine.transaction() as session:
                assert (await session.execute(text(f"SELECT id FROM {probe}"))).all() == []

            async with admin_engine.begin() as connection:
                await connection.execute(
                    text(
                        "UPDATE waxprep.tenant_memberships SET status='revoked' "
                        "WHERE tenant_id=:tenant AND principal_id=:principal"
                    ),
                    {"tenant": shared_tenant, "principal": principal_a},
                )
            with pytest.raises(TenantAccessDeniedError):
                async with app_engine.authorized_transaction(context_a):
                    pytest.fail("revoked membership must be denied")

            async with admin_engine.begin() as connection:
                await connection.execute(
                    text("UPDATE waxprep.principals SET status='suspended' WHERE id=:principal"),
                    {"principal": principal_c},
                )
            with pytest.raises(TenantAccessDeniedError):
                async with app_engine.authorized_transaction(context_c):
                    pytest.fail("suspended principal must be denied")
        finally:
            await app_engine.stop()
    finally:
        async with admin_engine.begin() as connection:
            await connection.execute(
                text(
                    "DELETE FROM waxprep.tenant_memberships "
                    "WHERE (tenant_id=:shared AND principal_id IN (:a, :b)) "
                    "OR (tenant_id=:other AND principal_id=:c)"
                ),
                {
                    "shared": shared_tenant,
                    "other": other_tenant,
                    "a": principal_a,
                    "b": principal_b,
                    "c": principal_c,
                },
            )
            await connection.execute(
                text("DELETE FROM waxprep.principals WHERE id IN (:a, :b, :c)"),
                {"a": principal_a, "b": principal_b, "c": principal_c},
            )
            await connection.execute(
                text("DELETE FROM waxprep.tenants WHERE id IN (:shared, :other)"),
                {"shared": shared_tenant, "other": other_tenant},
            )
            await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            role_exists = await connection.scalar(
                text("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname=:role)"),
                {"role": role},
            )
            if role_exists:
                await connection.execute(text(f'DROP OWNED BY "{role}"'))
                await connection.execute(text(f'DROP ROLE "{role}"'))
        await admin_engine.dispose()
