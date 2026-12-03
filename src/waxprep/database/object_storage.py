"""PostgreSQL control-plane adapter for private opaque-object metadata."""

from __future__ import annotations

from secrets import token_urlsafe
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from waxprep.database.object_schema import stored_objects
from waxprep.database.postgres import PostgresDatabase
from waxprep.id import generate_id
from waxprep.security import SecurityContext
from waxprep.storage import (
    ObjectNotFoundError,
    ObjectRecord,
    ObjectState,
    ObjectStateConflictError,
    VerifiedObjectReceipt,
)


class PostgresObjectMetadataRepository:
    """Persist owner-only object intents and immutable available generations.

    Object bytes are not stored in PostgreSQL. Provider transfer, exact-version
    inspection and signed-capability creation belong to a separately selected
    object-storage adapter. The application must supply a SecurityContext only
    after trusted upstream authentication; constructing it is not authentication.
    """

    def __init__(self, database: PostgresDatabase) -> None:
        self._database = database

    async def create_pending(
        self,
        context: SecurityContext,
        idempotency_key: UUID,
        *,
        display_name: str | None = None,
        content_type_hint: str | None = None,
    ) -> ObjectRecord:
        """Create or replay one owner-scoped pending intent idempotently."""
        self._validate_hint("display_name", display_name)
        self._validate_hint("content_type_hint", content_type_hint)
        object_id = UUID(generate_id())
        storage_key = token_urlsafe(32)
        async with self._database.authorized_transaction(context) as session:
            statement = (
                pg_insert(stored_objects)
                .values(
                    id=object_id,
                    tenant_id=context.tenant_id,
                    owner_principal_id=context.principal_id,
                    created_by_principal_id=context.principal_id,
                    idempotency_key=idempotency_key,
                    state=ObjectState.PENDING,
                    storage_key=storage_key,
                    display_name=display_name,
                    content_type_hint=content_type_hint,
                )
                .on_conflict_do_nothing(
                    index_elements=(
                        stored_objects.c.tenant_id,
                        stored_objects.c.owner_principal_id,
                        stored_objects.c.idempotency_key,
                    )
                )
                .returning(stored_objects.c.id)
            )
            inserted_id = await session.scalar(statement)
            record = await self._load_by_idempotency(
                session,
                context,
                idempotency_key,
            )
            if record is None:
                raise ObjectNotFoundError("object intent is unavailable")
            if record.display_name != display_name or record.content_type_hint != content_type_hint:
                raise ObjectStateConflictError("idempotency key was reused with different metadata")
            if inserted_id is not None and (
                inserted_id != object_id or record.object_id != object_id
            ):
                raise ObjectStateConflictError("object intent creation returned an inconsistent id")
            return record

    async def finalize(
        self,
        context: SecurityContext,
        object_id: UUID,
        receipt: VerifiedObjectReceipt,
    ) -> ObjectRecord:
        """Mark the pending record available once, or accept the exact same retry."""
        async with self._database.authorized_transaction(context) as session:
            row = (
                (
                    await session.execute(
                        update(stored_objects)
                        .where(
                            stored_objects.c.id == object_id,
                            stored_objects.c.tenant_id == context.tenant_id,
                            stored_objects.c.owner_principal_id == context.principal_id,
                            stored_objects.c.state == ObjectState.PENDING,
                        )
                        .values(
                            state=ObjectState.AVAILABLE,
                            storage_generation=receipt.generation,
                            size_bytes=receipt.size_bytes,
                            checksum_algorithm=receipt.checksum_algorithm,
                            checksum_value=receipt.checksum_value,
                            available_at=func.now(),
                        )
                        .returning(*stored_objects.c)
                    )
                )
                .mappings()
                .one_or_none()
            )
            if row is not None:
                return self._to_record(row)
            existing = await session.execute(
                select(stored_objects).where(
                    stored_objects.c.id == object_id,
                    stored_objects.c.tenant_id == context.tenant_id,
                    stored_objects.c.owner_principal_id == context.principal_id,
                )
            )
            record_row = existing.mappings().one_or_none()
            if record_row is None:
                raise ObjectNotFoundError("object intent is unavailable")
            record = self._to_record(record_row)
            if record.matches(receipt):
                return record
            raise ObjectStateConflictError("object is already finalized or receipt conflicts")

    async def get_available(self, context: SecurityContext, object_id: UUID) -> ObjectRecord:
        """Return available metadata only to the exact owner in the same tenant."""
        async with self._database.authorized_transaction(context) as session:
            result = await session.execute(
                select(stored_objects).where(
                    stored_objects.c.id == object_id,
                    stored_objects.c.tenant_id == context.tenant_id,
                    stored_objects.c.owner_principal_id == context.principal_id,
                    stored_objects.c.state == ObjectState.AVAILABLE,
                )
            )
            row = result.mappings().one_or_none()
            if row is None:
                raise ObjectNotFoundError("object is unavailable")
            return self._to_record(row)

    @staticmethod
    def _validate_hint(name: str, value: str | None) -> None:
        if value is None:
            return
        if not isinstance(value, str) or not value or len(value) > 255 or "\x00" in value:
            raise ValueError(f"{name} must be absent or non-empty text of at most 255 characters")

    async def _load_by_idempotency(
        self,
        session: AsyncSession,
        context: SecurityContext,
        idempotency_key: UUID,
    ) -> ObjectRecord | None:
        row = (
            (
                await session.execute(
                    select(stored_objects).where(
                        stored_objects.c.tenant_id == context.tenant_id,
                        stored_objects.c.owner_principal_id == context.principal_id,
                        stored_objects.c.idempotency_key == idempotency_key,
                    )
                )
            )
            .mappings()
            .one_or_none()
        )
        return None if row is None else self._to_record(row)

    @staticmethod
    def _to_record(row: RowMapping) -> ObjectRecord:
        return ObjectRecord(
            object_id=row["id"],
            tenant_id=row["tenant_id"],
            owner_principal_id=row["owner_principal_id"],
            created_by_principal_id=row["created_by_principal_id"],
            state=ObjectState(row["state"]),
            storage_generation=row["storage_generation"],
            size_bytes=row["size_bytes"],
            checksum_algorithm=row["checksum_algorithm"],
            checksum_value=row["checksum_value"],
            display_name=row["display_name"],
            content_type_hint=row["content_type_hint"],
            created_at=row["created_at"],
            available_at=row["available_at"],
        )
