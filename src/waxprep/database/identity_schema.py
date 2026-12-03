"""SQLAlchemy tables for internal identity and tenant ownership."""

from __future__ import annotations

from sqlalchemy import (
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

principals = Table(
    "principals",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("status", String(16), nullable=False, server_default="active"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("status IN ('active', 'suspended', 'deleted')", name="principal_status"),
    schema=APPLICATION_SCHEMA,
)
tenants = Table(
    "tenants",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    schema=APPLICATION_SCHEMA,
)
tenant_memberships = Table(
    "tenant_memberships",
    metadata,
    Column(
        "tenant_id",
        Uuid(as_uuid=True),
        ForeignKey(f"{APPLICATION_SCHEMA}.tenants.id", ondelete="RESTRICT"),
        primary_key=True,
    ),
    Column(
        "principal_id",
        Uuid(as_uuid=True),
        ForeignKey(f"{APPLICATION_SCHEMA}.principals.id", ondelete="RESTRICT"),
        primary_key=True,
    ),
    Column("role", String(16), nullable=False),
    Column("status", String(16), nullable=False, server_default="active"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("role IN ('owner', 'member')", name="membership_role"),
    CheckConstraint("status IN ('active', 'revoked')", name="membership_status"),
    schema=APPLICATION_SCHEMA,
)
Index("ix_tenant_memberships_principal_id", tenant_memberships.c.principal_id)
external_identities = Table(
    "external_identities",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("issuer", String(512), nullable=False),
    Column("subject_type", String(64), nullable=False),
    Column("subject", String(512), nullable=False),
    Column(
        "principal_id",
        Uuid(as_uuid=True),
        ForeignKey(f"{APPLICATION_SCHEMA}.principals.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("length(issuer) > 0", name="external_identity_issuer_nonempty"),
    CheckConstraint("length(subject_type) > 0", name="external_identity_type_nonempty"),
    CheckConstraint("length(subject) > 0", name="external_identity_subject_nonempty"),
    schema=APPLICATION_SCHEMA,
)
Index(
    "uq_external_identities_namespace_subject",
    external_identities.c.issuer,
    external_identities.c.subject_type,
    external_identities.c.subject,
    unique=True,
)
Index("ix_external_identities_principal_id", external_identities.c.principal_id)
