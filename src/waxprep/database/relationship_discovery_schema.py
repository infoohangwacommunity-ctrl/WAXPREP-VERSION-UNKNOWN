"""PostgreSQL schema for tenant-scoped sourced relationship candidates."""

from __future__ import annotations

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKeyConstraint,
    Index,
    String,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)

from waxprep.database.schema import APPLICATION_SCHEMA, metadata

relationship_discoveries = Table(
    "relationship_discoveries",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("tenant_id", Uuid(as_uuid=True), nullable=False),
    Column("owner_principal_id", Uuid(as_uuid=True), nullable=False),
    Column("source_system", String(128), nullable=False),
    Column("source_id", Uuid(as_uuid=True), nullable=False),
    Column("source_locator", Text, nullable=True),
    Column("discovered_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("length(btrim(source_system)) > 0", name="source_system_nonempty"),
    ForeignKeyConstraint(
        ["tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.tenant_memberships.tenant_id",
            f"{APPLICATION_SCHEMA}.tenant_memberships.principal_id",
        ],
        name="fk_relationship_discoveries_tenant_owner_membership",
        ondelete="RESTRICT",
    ),
    UniqueConstraint(
        "id", "tenant_id", "owner_principal_id", name="uq_relationship_discoveries_scope"
    ),
    schema=APPLICATION_SCHEMA,
)

relationship_assertions = Table(
    "relationship_assertions",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("discovery_id", Uuid(as_uuid=True), nullable=False),
    Column("tenant_id", Uuid(as_uuid=True), nullable=False),
    Column("owner_principal_id", Uuid(as_uuid=True), nullable=False),
    Column("subject", Text, nullable=False),
    Column("subject_key", Text, nullable=False),
    Column("predicate", Text, nullable=False),
    Column("object", Text, nullable=False),
    Column("object_key", Text, nullable=False),
    Column("evidence", Text, nullable=False),
    Column("model_confidence", Float, nullable=False),
    Column("temporal_context", Text, nullable=True),
    Column("discovered_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("length(btrim(subject)) > 0", name="subject_nonempty"),
    CheckConstraint("length(btrim(predicate)) > 0", name="predicate_nonempty"),
    CheckConstraint("length(btrim(object)) > 0", name="object_nonempty"),
    CheckConstraint("length(btrim(evidence)) > 0", name="evidence_nonempty"),
    CheckConstraint(
        "model_confidence >= 0 AND model_confidence <= 1",
        name="model_confidence_unit_interval",
    ),
    ForeignKeyConstraint(
        ["discovery_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.relationship_discoveries.id",
            f"{APPLICATION_SCHEMA}.relationship_discoveries.tenant_id",
            f"{APPLICATION_SCHEMA}.relationship_discoveries.owner_principal_id",
        ],
        name="fk_relationship_assertions_discovery_scope_discoveries",
        ondelete="RESTRICT",
    ),
    schema=APPLICATION_SCHEMA,
)
Index(
    "ix_relationship_assertions_owner_subject",
    relationship_assertions.c.tenant_id,
    relationship_assertions.c.owner_principal_id,
    relationship_assertions.c.subject_key,
)
Index(
    "ix_relationship_assertions_owner_object",
    relationship_assertions.c.tenant_id,
    relationship_assertions.c.owner_principal_id,
    relationship_assertions.c.object_key,
)
Index(
    "ix_relationship_discoveries_owner_source",
    relationship_discoveries.c.tenant_id,
    relationship_discoveries.c.owner_principal_id,
    relationship_discoveries.c.source_system,
    relationship_discoveries.c.source_id,
)
