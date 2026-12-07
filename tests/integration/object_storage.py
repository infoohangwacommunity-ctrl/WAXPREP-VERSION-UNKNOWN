"""Live PostgreSQL checks for Stage 27 owner-private object metadata."""

from __future__ import annotations

import asyncio
from secrets import token_hex
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import make_url, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from waxprep.config import Settings
from waxprep.database.object_storage import PostgresObjectMetadataRepository
from waxprep.database.postgres import PostgresDatabase
from waxprep.identity import TenantAccessDeniedError
from waxprep.security import SecurityContext
from waxprep.storage import (
    ObjectNotFoundError,
    ObjectState,
    ObjectStateConflictError,
    VerifiedObjectReceipt,
)


async def exercise_live_object_metadata(url: str) -> None:
    """Test owner isolation, idempotency and immutable finalization under RLS."""
    admin_engine = create_async_engine(url, connect_args={"ssl": "disable", "timeout": 5})
    role = f"w27_{uuid4().hex[:12]}"
    password = token_hex(32)
    database: PostgresDatabase | None = None

    principal_a, principal_b, principal_c = uuid4(), uuid4(), uuid4()
    tenant_shared, tenant_other = uuid4(), uuid4()
    context_a = SecurityContext(principal_a, tenant_shared)
    context_b = SecurityContext(principal_b, tenant_shared)
    context_c = SecurityContext(principal_c, tenant_other)
    objects: list[tuple[SecurityContext, UUID]] = []

    try:
        async with admin_engine.begin() as connection:
            await connection.execute(
                text(
                    f'''CREATE ROLE "{role}" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
                    NOINHERIT NOBYPASSRLS PASSWORD '{password}' '''
                )
            )
            await connection.execute(text(f'GRANT USAGE ON SCHEMA waxprep TO "{role}"'))
            await connection.execute(
                text(f'''GRANT SELECT (id, status) ON waxprep.principals TO "{role}"''')
            )
            await connection.execute(
                text(
                    f'''GRANT SELECT (principal_id, tenant_id, status)
                    ON waxprep.tenant_memberships TO "{role}"'''
                )
            )
            await connection.execute(
                text(f'GRANT SELECT, INSERT ON waxprep.stored_objects TO "{role}"')
            )
            await connection.execute(
                text(
                    f'''GRANT UPDATE (state, storage_generation, size_bytes,
                    checksum_algorithm, checksum_value, available_at)
                    ON waxprep.stored_objects TO "{role}"'''
                )
            )
            result = await connection.execute(
                text(
                    "SELECT rolsuper, rolbypassrls, rolcreatedb, rolcreaterole, "
                    "pg_get_userbyid(relowner) = :role, "
                    "has_any_column_privilege(:role, 'waxprep.principals', 'UPDATE'), "
                    "has_table_privilege(:role, 'waxprep.stored_objects', 'DELETE') "
                    "FROM pg_roles CROSS JOIN pg_class "
                    "WHERE rolname=:role AND relname='stored_objects' "
                    "AND relnamespace='waxprep'::regnamespace"
                ),
                {"role": role},
            )
            assert result.one() == (False, False, False, False, False, False, False)
            row_security = await connection.execute(
                text(
                    "SELECT relrowsecurity, relforcerowsecurity "
                    "FROM pg_class WHERE oid='waxprep.stored_objects'::regclass"
                )
            )
            assert row_security.one() == (True, True)
            policy = await connection.execute(
                text(
                    "SELECT policyname, permissive, roles, qual, with_check "
                    "FROM pg_policies WHERE schemaname='waxprep' AND tablename='stored_objects'"
                )
            )
            policy_row = policy.one()
            assert policy_row.policyname == "stored_objects_owner_scope"
            assert policy_row.permissive == "PERMISSIVE"
            assert "tenant_id" in policy_row.qual and "owner_principal_id" in policy_row.qual
            assert (
                "tenant_id" in policy_row.with_check
                and "owner_principal_id" in policy_row.with_check
            )
            await connection.execute(
                text("INSERT INTO waxprep.principals (id, status) VALUES (:id, 'active')"),
                [{"id": principal_a}, {"id": principal_b}, {"id": principal_c}],
            )
            await connection.execute(
                text("INSERT INTO waxprep.tenants (id) VALUES (:id)"),
                [{"id": tenant_shared}, {"id": tenant_other}],
            )
            await connection.execute(
                text(
                    "INSERT INTO waxprep.tenant_memberships "
                    "(tenant_id, principal_id, role, status) "
                    "VALUES (:tenant, :principal, 'member', 'active')"
                ),
                [
                    {"tenant": tenant_shared, "principal": principal_a},
                    {"tenant": tenant_shared, "principal": principal_b},
                    {"tenant": tenant_other, "principal": principal_c},
                ],
            )

        app_url = (
            make_url(url)
            .set(username=role, password=password)
            .render_as_string(hide_password=False)
        )
        database = PostgresDatabase(
            Settings(
                database_enabled=True,
                database_url=SecretStr(app_url),
                database_tls_mode="disable",
                database_pool_size=2,
                database_max_overflow=0,
            )
        )
        await database.start()
        repository = PostgresObjectMetadataRepository(database)

        idempotency_a, idempotency_b = uuid4(), uuid4()
        intent_a, intent_a_retry = await asyncio.gather(
            repository.create_pending(
                context_a,
                idempotency_a,
                display_name="diagram.unknown",
                content_type_hint="application/x-untrusted",
            ),
            repository.create_pending(
                context_a,
                idempotency_a,
                display_name="diagram.unknown",
                content_type_hint="application/x-untrusted",
            ),
        )
        assert intent_a.object_id == intent_a_retry.object_id
        assert intent_a.state is ObjectState.PENDING
        assert not hasattr(intent_a, "storage_key")
        assert "storage_key" not in repr(intent_a)
        assert "diagram.unknown" == intent_a.display_name
        objects.append((context_a, intent_a.object_id))
        with pytest.raises(ObjectStateConflictError):
            await repository.create_pending(context_a, idempotency_a, display_name="changed.bin")

        intent_b = await repository.create_pending(context_b, idempotency_b)
        objects.append((context_b, intent_b.object_id))
        intent_c = await repository.create_pending(context_c, uuid4())
        objects.append((context_c, intent_c.object_id))

        async with database.authorized_transaction(context_a) as session:
            visible = (
                (await session.execute(text("SELECT id FROM waxprep.stored_objects ORDER BY id")))
                .scalars()
                .all()
            )
            assert visible == [intent_a.object_id]

        verified = VerifiedObjectReceipt("provider-generation-A", 123, "CRC32C", "c2VudGluZWw=")
        first, replay = await asyncio.gather(
            repository.finalize(context_a, intent_a.object_id, verified),
            repository.finalize(context_a, intent_a.object_id, verified),
        )
        assert first.object_id == replay.object_id == intent_a.object_id
        assert first.state is ObjectState.AVAILABLE
        assert first.storage_generation == "provider-generation-A"
        assert await repository.get_available(context_a, intent_a.object_id) == first
        for column, malformed in (
            ("size_bytes", None),
            ("storage_generation", ""),
            ("checksum_algorithm", ""),
            ("checksum_value", ""),
        ):
            with pytest.raises(DBAPIError):
                async with database.authorized_transaction(context_a) as session:
                    await session.execute(
                        text(f"UPDATE waxprep.stored_objects SET {column}=:value WHERE id=:id"),
                        {"value": malformed, "id": intent_a.object_id},
                    )
        with pytest.raises(ObjectStateConflictError):
            await repository.finalize(
                context_a,
                intent_a.object_id,
                VerifiedObjectReceipt("provider-generation-B", 123, "CRC32C", "c2VudGluZWw="),
            )
        with pytest.raises(ObjectNotFoundError):
            await repository.get_available(context_b, intent_a.object_id)
        with pytest.raises(TenantAccessDeniedError):
            await repository.get_available(
                SecurityContext(principal_a, tenant_other), intent_a.object_id
            )

        # A pending object is not retrievable even by its owner.
        with pytest.raises(ObjectNotFoundError):
            await repository.get_available(context_b, intent_b.object_id)

        # No private object bytes or user-controlled provider key exists in this
        # control-plane implementation; the provider adapter remains a later gate.
    finally:
        if database is not None:
            await database.stop()
        async with admin_engine.begin() as connection:
            for context, object_id in objects:
                await connection.execute(
                    text(
                        "DELETE FROM waxprep.stored_objects "
                        "WHERE id=:id AND tenant_id=:tenant AND owner_principal_id=:owner"
                    ),
                    {
                        "id": object_id,
                        "tenant": context.tenant_id,
                        "owner": context.principal_id,
                    },
                )
            await connection.execute(
                text(
                    "DELETE FROM waxprep.tenant_memberships "
                    "WHERE (tenant_id=:shared AND principal_id IN (:a, :b)) "
                    "OR (tenant_id=:other AND principal_id=:c)"
                ),
                {
                    "shared": tenant_shared,
                    "other": tenant_other,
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
                {"shared": tenant_shared, "other": tenant_other},
            )
            role_exists = await connection.scalar(
                text("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname=:role)"),
                {"role": role},
            )
            if role_exists:
                await connection.execute(text(f'DROP OWNED BY "{role}"'))
                await connection.execute(text(f'DROP ROLE "{role}"'))
        await admin_engine.dispose()
