"""Tests for provider-neutral object values and metadata repository semantics."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from typing import cast
from uuid import uuid4

import pytest

from waxprep.database.object_schema import stored_objects
from waxprep.database.object_storage import PostgresObjectMetadataRepository
from waxprep.security import SecurityContext
from waxprep.storage import (
    ObjectNotFoundError,
    ObjectRecord,
    ObjectState,
    ObjectStateConflictError,
    ObjectStorageProvider,
    TransferCapability,
    TransferOperation,
    VerifiedObjectReceipt,
)


@pytest.mark.asyncio
async def test_storage_protocol_preserves_the_required_upload_size_keyword() -> None:
    # Exercise the interface stub without constructing a concrete storage provider.
    with pytest.raises(NotImplementedError):
        await ObjectStorageProvider.create_upload_capability(
            cast(ObjectStorageProvider, None),
            "key",
            expires_at=datetime.now(UTC),
            maximum_bytes=10,
        )


def test_available_object_check_requires_every_nonnullable_receipt_field() -> None:
    constraint = next(
        item
        for item in stored_objects.constraints
        if getattr(item, "name", None) == "ck_stored_objects_stored_object_state_fields"
    )
    sql = str(constraint.sqltext)
    # size_bytes is nullable at the table level because pending rows have no
    # receipt; the AVAILABLE branch must explicitly require it and meaningful
    # generation/checksum values. Zero bytes remain valid via >= 0.
    assert "size_bytes >= 0" in sql
    assert "size_bytes IS NOT NULL" not in sql  # covered by the added constraint below
    extra = next(
        item
        for item in stored_objects.constraints
        if getattr(item, "name", None)
        == "ck_stored_objects_stored_object_available_fields_nonempty"
    )
    extra_sql = str(extra.sqltext)
    assert "size_bytes IS NOT NULL" in extra_sql
    assert "length(storage_generation) > 0" in extra_sql
    assert "length(checksum_algorithm) > 0" in extra_sql
    assert "length(checksum_value) > 0" in extra_sql


def test_transfer_capability_keeps_bearer_material_out_of_repr() -> None:
    expiry = datetime(2026, 12, 4, tzinfo=UTC)
    capability = TransferCapability(
        TransferOperation.UPLOAD,
        expiry,
        "https://storage.example.test/signed?token=secret",
        (("x-checksum", "sensitive-value"),),
    )
    rendered = repr(capability)
    assert capability.expires_at == expiry
    assert "https://" not in rendered
    assert "secret" not in rendered
    assert "sensitive-value" not in rendered


@pytest.mark.parametrize(
    ("operation", "expires_at", "url", "headers"),
    [
        (TransferOperation.UPLOAD, datetime(2026, 12, 4), "https://x.test/u", ()),
        (TransferOperation.UPLOAD, datetime(2026, 12, 4, tzinfo=UTC), "http://x.test/u", ()),
        (TransferOperation.UPLOAD, datetime(2026, 12, 4, tzinfo=UTC), 1, ()),
        (
            TransferOperation.UPLOAD,
            datetime(2026, 12, 4, tzinfo=UTC),
            "https://x.test/u",
            (("", "x"),),
        ),
        (
            TransferOperation.UPLOAD,
            datetime(2026, 12, 4, tzinfo=UTC),
            "https://x.test/u",
            (("bad\nname", "x"),),
        ),
        (
            TransferOperation.UPLOAD,
            datetime(2026, 12, 4, tzinfo=UTC),
            "https://x.test/u",
            (("bad\rname", "x"),),
        ),
        (
            TransferOperation.UPLOAD,
            datetime(2026, 12, 4, tzinfo=UTC),
            "https://x.test/u",
            (("x", "bad\rvalue"),),
        ),
        (
            TransferOperation.UPLOAD,
            datetime(2026, 12, 4, tzinfo=UTC),
            "https://x.test/u",
            (("x", "bad\nvalue"),),
        ),
        (TransferOperation.UPLOAD, datetime(2026, 12, 4, tzinfo=UTC), "https://x.test/u\n", ()),
        (TransferOperation.UPLOAD, datetime(2026, 12, 4, tzinfo=UTC), "https://x.test/u\r", ()),
    ],
)
def test_transfer_capability_rejects_unsafe_urls_expiry_and_headers(
    operation: TransferOperation,
    expires_at: datetime,
    url: object,
    headers: tuple[tuple[str, str], ...],
) -> None:
    with pytest.raises(ValueError):
        TransferCapability(operation, expires_at, cast(str, url), headers)


def receipt(
    *, generation: str = "generation-1", size: int = 17, checksum: str = "YWJjZA=="
) -> VerifiedObjectReceipt:
    return VerifiedObjectReceipt(generation, size, "CRC32C", checksum)


def record(
    *,
    state: ObjectState = ObjectState.PENDING,
    generation: str | None = None,
    size: int | None = None,
    algorithm: str | None = None,
    digest: str | None = None,
    display_name: str | None = "worksheet.bin",
    content_type_hint: str | None = None,
) -> ObjectRecord:
    return ObjectRecord(
        object_id=uuid4(),
        tenant_id=uuid4(),
        owner_principal_id=uuid4(),
        created_by_principal_id=uuid4(),
        state=state,
        storage_generation=generation,
        size_bytes=size,
        checksum_algorithm=algorithm,
        checksum_value=digest,
        display_name=display_name,
        content_type_hint=content_type_hint,
        created_at=datetime.now(UTC),
        available_at=datetime.now(UTC) if state is ObjectState.AVAILABLE else None,
    )


class FakeMappings:
    def __init__(self, row: object) -> None:
        self.row = row

    def one_or_none(self) -> object:
        return self.row


class FakeResult:
    def __init__(self, row: object = None) -> None:
        self.row = row

    def mappings(self) -> FakeMappings:
        return FakeMappings(self.row)


class FakeSession:
    def __init__(self, *, scalar: object = None, rows: list[object] | None = None) -> None:
        self.scalar_values = [scalar]
        self.rows = list(rows or [])
        self.statements: list[object] = []

    async def scalar(self, statement: object) -> object:
        self.statements.append(statement)
        return self.scalar_values.pop(0)

    async def execute(self, statement: object) -> FakeResult:
        self.statements.append(statement)
        return FakeResult(self.rows.pop(0) if self.rows else None)


class FakeDatabase:
    def __init__(self, session: FakeSession) -> None:
        self.session = session
        self.contexts: list[SecurityContext] = []

    @asynccontextmanager
    async def authorized_transaction(self, context: SecurityContext):
        self.contexts.append(context)
        yield self.session


def test_receipt_validates_integrity_metadata_and_rejects_bad_sizes() -> None:
    valid = receipt(size=0)
    assert valid.size_bytes == 0
    assert valid.checksum_algorithm == "CRC32C"
    for invalid in (-1, True, 1.0):
        with pytest.raises((TypeError, ValueError)):
            VerifiedObjectReceipt("generation", cast(int, invalid), "CRC32C", "AQ==")
    for generation in ("", "  ", "x\x00y", "x" * 513, cast(str, 7)):
        with pytest.raises(ValueError):
            VerifiedObjectReceipt(generation, 1, "CRC32C", "AQ==")
    for algorithm in ("", "bad algorithm!", "x" * 65, "é", cast(str, 9)):
        with pytest.raises(ValueError):
            VerifiedObjectReceipt("generation", 1, algorithm, "AQ==")
    for checksum in ("", "x\x00y", "x" * 257, cast(str, 5)):
        with pytest.raises(ValueError):
            VerifiedObjectReceipt("generation", 1, "CRC32C", checksum)
    assert (
        VerifiedObjectReceipt("generation", 1, "CRC-32_C", "AQ==").checksum_algorithm == "CRC-32_C"
    )


def test_record_receipt_match_requires_available_exact_generation_checksum_and_size() -> None:
    current = receipt()
    base = record(
        state=ObjectState.AVAILABLE,
        generation=current.generation,
        size=current.size_bytes,
        algorithm=current.checksum_algorithm,
        digest=current.checksum_value,
    )
    assert base.matches(current)
    assert not record().matches(current)
    assert not record(
        state=ObjectState.AVAILABLE,
        generation="other",
        size=17,
        algorithm="CRC32C",
        digest="YWJjZA==",
    ).matches(current)
    assert not record(
        state=ObjectState.AVAILABLE,
        generation="generation-1",
        size=18,
        algorithm="CRC32C",
        digest="YWJjZA==",
    ).matches(current)
    assert not record(
        state=ObjectState.AVAILABLE,
        generation="generation-1",
        size=17,
        algorithm="SHA256",
        digest="YWJjZA==",
    ).matches(current)
    assert not record(
        state=ObjectState.AVAILABLE,
        generation="generation-1",
        size=17,
        algorithm="CRC32C",
        digest="other",
    ).matches(current)


def test_object_record_repr_does_not_disclose_checksum_or_generation() -> None:
    value = record(
        state=ObjectState.AVAILABLE,
        generation="provider-generation-secret",
        size=17,
        algorithm="CRC32C",
        digest="private-checksum",
    )
    rendered = repr(value)
    assert "private-checksum" not in rendered
    assert "provider-generation-secret" not in rendered


def as_row(value: ObjectRecord) -> dict[str, object]:
    return {
        "id": value.object_id,
        "tenant_id": value.tenant_id,
        "owner_principal_id": value.owner_principal_id,
        "created_by_principal_id": value.created_by_principal_id,
        "state": value.state.value,
        "storage_generation": value.storage_generation,
        "size_bytes": value.size_bytes,
        "checksum_algorithm": value.checksum_algorithm,
        "checksum_value": value.checksum_value,
        "display_name": value.display_name,
        "content_type_hint": value.content_type_hint,
        "created_at": value.created_at,
        "available_at": value.available_at,
    }


def test_create_pending_inserts_random_opaque_key_and_returns_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = SecurityContext(uuid4(), uuid4())
    object_id = uuid4()
    monkeypatch.setattr("waxprep.database.object_storage.generate_id", lambda: str(object_id))
    value = replace(
        record(),
        object_id=object_id,
        display_name="notes.bin",
        content_type_hint="application/octet-stream",
    )
    session = FakeSession(scalar=value.object_id, rows=[as_row(value)])
    database = FakeDatabase(session)
    result = asyncio.run(
        PostgresObjectMetadataRepository(database).create_pending(
            context, uuid4(), display_name="notes.bin", content_type_hint="application/octet-stream"
        )
    )
    assert result == value
    assert database.contexts == [context]
    assert len(session.statements) == 2
    insert_sql = str(session.statements[0])
    assert "stored_objects" in insert_sql
    assert "ON CONFLICT" in insert_sql
    params = session.statements[0].compile().params
    assert "storage_key" in params
    assert isinstance(params["storage_key"], str)
    assert len(params["storage_key"]) >= 40
    assert params["storage_key"] != str(value.object_id)


def test_create_pending_is_idempotent_for_same_owner_and_same_hints() -> None:
    context = SecurityContext(uuid4(), uuid4())
    idem = uuid4()
    value = record(display_name="same.bin", content_type_hint=None)
    session = FakeSession(scalar=None, rows=[as_row(value)])
    result = asyncio.run(
        PostgresObjectMetadataRepository(FakeDatabase(session)).create_pending(
            context, idem, display_name="same.bin"
        )
    )
    assert result == value
    assert len(session.statements) == 2


@pytest.mark.parametrize(
    ("name", "hint"),
    [("different.bin", None), ("same.bin", "application/x-different")],
)
def test_create_pending_rejects_reused_idempotency_key_with_changed_metadata(
    name: str, hint: str | None
) -> None:
    context = SecurityContext(uuid4(), uuid4())
    value = record(display_name="same.bin", content_type_hint=None)
    session = FakeSession(scalar=None, rows=[as_row(value)])
    with pytest.raises(ObjectStateConflictError, match="idempotency key"):
        asyncio.run(
            PostgresObjectMetadataRepository(FakeDatabase(session)).create_pending(
                context, uuid4(), display_name=name, content_type_hint=hint
            )
        )


def test_create_pending_fails_closed_if_insert_cannot_be_loaded() -> None:
    context = SecurityContext(uuid4(), uuid4())
    session = FakeSession(scalar=uuid4(), rows=[None])
    with pytest.raises(ObjectNotFoundError):
        asyncio.run(
            PostgresObjectMetadataRepository(FakeDatabase(session)).create_pending(context, uuid4())
        )


def test_create_pending_rejects_inconsistent_insert_id(monkeypatch: pytest.MonkeyPatch) -> None:
    context = SecurityContext(uuid4(), uuid4())
    generated_id, inserted_id = uuid4(), uuid4()
    monkeypatch.setattr("waxprep.database.object_storage.generate_id", lambda: str(generated_id))
    value = replace(record(display_name=None, content_type_hint=None), object_id=generated_id)
    session = FakeSession(scalar=inserted_id, rows=[as_row(value)])
    with pytest.raises(ObjectStateConflictError, match="inconsistent id"):
        asyncio.run(
            PostgresObjectMetadataRepository(FakeDatabase(session)).create_pending(context, uuid4())
        )


@pytest.mark.parametrize("field", ["display_name", "content_type_hint"])
@pytest.mark.parametrize("bad_hint", ["", "x" * 256, "bad\x00hint", 23])
def test_create_pending_rejects_invalid_hints(field: str, bad_hint: object) -> None:
    context = SecurityContext(uuid4(), uuid4())
    kwargs = {field: cast(str, bad_hint)}
    with pytest.raises(ValueError, match=field):
        asyncio.run(
            PostgresObjectMetadataRepository(FakeDatabase(FakeSession())).create_pending(
                context, uuid4(), **kwargs
            )
        )


def test_create_pending_allows_absent_hints(monkeypatch: pytest.MonkeyPatch) -> None:
    context = SecurityContext(uuid4(), uuid4())
    object_id = uuid4()
    monkeypatch.setattr("waxprep.database.object_storage.generate_id", lambda: str(object_id))
    value = replace(record(), object_id=object_id, display_name=None, content_type_hint=None)
    session = FakeSession(scalar=value.object_id, rows=[as_row(value)])
    result = asyncio.run(
        PostgresObjectMetadataRepository(FakeDatabase(session)).create_pending(context, uuid4())
    )
    assert result.display_name is None
    assert result.content_type_hint is None


def test_finalize_commits_pending_record() -> None:
    context = SecurityContext(uuid4(), uuid4())
    value = record(
        state=ObjectState.AVAILABLE,
        generation="generation-1",
        size=17,
        algorithm="CRC32C",
        digest="YWJjZA==",
    )
    session = FakeSession(rows=[as_row(value)])
    result = asyncio.run(
        PostgresObjectMetadataRepository(FakeDatabase(session)).finalize(
            context, value.object_id, receipt()
        )
    )
    assert result == value
    assert len(session.statements) == 1
    assert "UPDATE waxprep.stored_objects" in str(session.statements[0])


def test_finalize_same_receipt_is_idempotent() -> None:
    context = SecurityContext(uuid4(), uuid4())
    value = record(
        state=ObjectState.AVAILABLE,
        generation="generation-1",
        size=17,
        algorithm="CRC32C",
        digest="YWJjZA==",
    )
    session = FakeSession(rows=[None, as_row(value)])
    result = asyncio.run(
        PostgresObjectMetadataRepository(FakeDatabase(session)).finalize(
            context, value.object_id, receipt()
        )
    )
    assert result == value
    assert len(session.statements) == 2


def test_finalize_rejects_different_receipt_or_already_pending_row() -> None:
    context = SecurityContext(uuid4(), uuid4())
    available = record(
        state=ObjectState.AVAILABLE,
        generation="generation-1",
        size=17,
        algorithm="CRC32C",
        digest="YWJjZA==",
    )
    session = FakeSession(rows=[None, as_row(available)])
    with pytest.raises(ObjectStateConflictError, match="already finalized"):
        asyncio.run(
            PostgresObjectMetadataRepository(FakeDatabase(session)).finalize(
                context, available.object_id, receipt(generation="other")
            )
        )
    pending = record()
    session = FakeSession(rows=[None, as_row(pending)])
    with pytest.raises(ObjectStateConflictError, match="already finalized"):
        asyncio.run(
            PostgresObjectMetadataRepository(FakeDatabase(session)).finalize(
                context, pending.object_id, receipt()
            )
        )


def test_finalize_returns_not_found_for_invisible_object() -> None:
    context = SecurityContext(uuid4(), uuid4())
    session = FakeSession(rows=[None, None])
    with pytest.raises(ObjectNotFoundError):
        asyncio.run(
            PostgresObjectMetadataRepository(FakeDatabase(session)).finalize(
                context, uuid4(), receipt()
            )
        )


def test_get_available_returns_owner_record_and_hides_missing_object() -> None:
    context = SecurityContext(uuid4(), uuid4())
    value = record(
        state=ObjectState.AVAILABLE,
        generation="generation-1",
        size=17,
        algorithm="CRC32C",
        digest="YWJjZA==",
    )
    session = FakeSession(rows=[as_row(value)])
    assert (
        asyncio.run(
            PostgresObjectMetadataRepository(FakeDatabase(session)).get_available(
                context, value.object_id
            )
        )
        == value
    )
    session = FakeSession(rows=[None])
    with pytest.raises(ObjectNotFoundError):
        asyncio.run(
            PostgresObjectMetadataRepository(FakeDatabase(session)).get_available(context, uuid4())
        )
