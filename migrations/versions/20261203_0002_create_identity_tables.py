"""Add principals, tenant memberships and namespaced external identities.

Revision ID: 25a000000000
Revises: 22a000000000
Create Date: 2026-12-03
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "25a000000000"
down_revision: str | None = "22a000000000"
branch_labels: str | None = None
depends_on: str | None = None
SCHEMA = "waxprep"


def upgrade() -> None:
    op.create_table(
        "principals",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(16), server_default="active", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "status IN ('active', 'suspended', 'deleted')", name="ck_principals_principal_status"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_principals"),
        schema=SCHEMA,
    )
    op.create_table(
        "tenants",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_tenants"),
        schema=SCHEMA,
    )
    op.create_table(
        "tenant_memberships",
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), server_default="active", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "role IN ('owner', 'member')", name="ck_tenant_memberships_membership_role"
        ),
        sa.CheckConstraint(
            "status IN ('active', 'revoked')", name="ck_tenant_memberships_membership_status"
        ),
        sa.ForeignKeyConstraint(
            ["principal_id"],
            ["waxprep.principals.id"],
            name="fk_tenant_memberships_principal_id_principals",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["waxprep.tenants.id"],
            name="fk_tenant_memberships_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("tenant_id", "principal_id", name="pk_tenant_memberships"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_tenant_memberships_principal_id", "tenant_memberships", ["principal_id"], schema=SCHEMA
    )
    op.create_table(
        "external_identities",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("issuer", sa.String(512), nullable=False),
        sa.Column("subject_type", sa.String(64), nullable=False),
        sa.Column("subject", sa.String(512), nullable=False),
        sa.Column("principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "length(issuer) > 0", name="ck_external_identities_external_identity_issuer_nonempty"
        ),
        sa.CheckConstraint(
            "length(subject_type) > 0",
            name="ck_external_identities_external_identity_type_nonempty",
        ),
        sa.CheckConstraint(
            "length(subject) > 0", name="ck_external_identities_external_identity_subject_nonempty"
        ),
        sa.ForeignKeyConstraint(
            ["principal_id"],
            ["waxprep.principals.id"],
            name="fk_external_identities_principal_id_principals",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_external_identities"),
        schema=SCHEMA,
    )
    op.create_index(
        "uq_external_identities_namespace_subject",
        "external_identities",
        ["issuer", "subject_type", "subject"],
        unique=True,
        schema=SCHEMA,
    )
    op.create_index(
        "ix_external_identities_principal_id",
        "external_identities",
        ["principal_id"],
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_external_identities_principal_id", table_name="external_identities", schema=SCHEMA
    )
    op.drop_index(
        "uq_external_identities_namespace_subject", table_name="external_identities", schema=SCHEMA
    )
    op.drop_table("external_identities", schema=SCHEMA)
    op.drop_index(
        "ix_tenant_memberships_principal_id", table_name="tenant_memberships", schema=SCHEMA
    )
    op.drop_table("tenant_memberships", schema=SCHEMA)
    op.drop_table("tenants", schema=SCHEMA)
    op.drop_table("principals", schema=SCHEMA)
