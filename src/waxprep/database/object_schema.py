"""PostgreSQL metadata for Stage 27 opaque objects; bytes live in object storage."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    String,
    Table,
    Uuid,
    func,
)

from waxprep.database.schema import APPLICATION_SCHEMA, metadata

stored_objects = Table(
    "stored_objects",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column(
        "tenant_id",
        Uuid(as_uuid=True),
        ForeignKey(f"{APPLICATION_SCHEMA}.tenants.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column(
        "owner_principal_id",
        Uuid(as_uuid=True),
        ForeignKey(f"{APPLICATION_SCHEMA}.principals.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column(
        "created_by_principal_id",
        Uuid(as_uuid=True),
        ForeignKey(f"{APPLICATION_SCHEMA}.principals.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("idempotency_key", Uuid(as_uuid=True), nullable=False),
    Column("state", String(16), nullable=False, server_default="pending"),
    Column("storage_key", String(128), nullable=False, unique=True),
    Column("storage_generation", String(512), nullable=True),
    Column("size_bytes", BigInteger, nullable=True),
    Column("checksum_algorithm", String(64), nullable=True),
    Column("checksum_value", String(256), nullable=True),
    Column("display_name", String(255), nullable=True),
    Column("content_type_hint", String(255), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("available_at", DateTime(timezone=True), nullable=True),
    CheckConstraint("state IN ('pending', 'available')", name="stored_object_state"),
    CheckConstraint(
        "(state = 'pending' AND storage_generation IS NULL AND size_bytes IS NULL "
        "AND checksum_algorithm IS NULL AND checksum_value IS NULL AND available_at IS NULL) "
        "OR (state = 'available' AND storage_generation IS NOT NULL AND size_bytes >= 0 "
        "AND checksum_algorithm IS NOT NULL AND checksum_value IS NOT NULL "
        "AND available_at IS NOT NULL)",
        name="stored_object_state_fields",
    ),
    # SQL CHECK accepts NULL, so explicitly require usable provider metadata for
    # every available object while preserving legitimate zero-byte objects.
    CheckConstraint(
        "state <> 'available' OR (size_bytes IS NOT NULL "
        "AND storage_generation IS NOT NULL AND length(storage_generation) > 0 "
        "AND checksum_algorithm IS NOT NULL AND length(checksum_algorithm) > 0 "
        "AND checksum_value IS NOT NULL AND length(checksum_value) > 0)",
        name="stored_object_available_fields_nonempty",
    ),
    CheckConstraint("length(storage_key) > 0", name="stored_object_storage_key_nonempty"),
    CheckConstraint(
        "display_name IS NULL OR (length(display_name) > 0 AND length(display_name) <= 255)",
        name="stored_object_display_name_length",
    ),
    CheckConstraint(
        "content_type_hint IS NULL OR "
        "(length(content_type_hint) > 0 AND length(content_type_hint) <= 255)",
        name="stored_object_content_type_hint_length",
    ),
    schema=APPLICATION_SCHEMA,
)
Index(
    "uq_stored_objects_owner_idempotency",
    stored_objects.c.tenant_id,
    stored_objects.c.owner_principal_id,
    stored_objects.c.idempotency_key,
    unique=True,
)
Index(
    "ix_stored_objects_owner_state_created",
    stored_objects.c.tenant_id,
    stored_objects.c.owner_principal_id,
    stored_objects.c.state,
    stored_objects.c.created_at,
)
