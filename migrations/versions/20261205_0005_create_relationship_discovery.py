"""Add owner-scoped sourced relationship-discovery candidates.

Revision ID: 33b000000000
Revises: 33a000000000
Create Date: 2026-12-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "33b000000000"
down_revision: str | None = "33a000000000"
branch_labels: str | None = None
depends_on: str | None = None
SCHEMA = "waxprep"


CREATE_POLICIES = """
CREATE POLICY relationship_discoveries_owner_select ON waxprep.relationship_discoveries
FOR SELECT
USING (
    tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
    AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
CREATE POLICY relationship_discoveries_owner_insert ON waxprep.relationship_discoveries
FOR INSERT
WITH CHECK (
    tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
    AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
CREATE POLICY relationship_assertions_owner_select ON waxprep.relationship_assertions
FOR SELECT
USING (
    tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
    AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
CREATE POLICY relationship_assertions_owner_insert ON waxprep.relationship_assertions
FOR INSERT
WITH CHECK (
    tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
    AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
"""

DROP_POLICIES = """
DROP POLICY IF EXISTS relationship_assertions_owner_insert ON waxprep.relationship_assertions;
DROP POLICY IF EXISTS relationship_assertions_owner_select ON waxprep.relationship_assertions;
DROP POLICY IF EXISTS relationship_discoveries_owner_insert ON waxprep.relationship_discoveries;
DROP POLICY IF EXISTS relationship_discoveries_owner_select ON waxprep.relationship_discoveries;
"""


def upgrade() -> None:
    op.create_table(
        "relationship_discoveries",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("source_system", sa.String(length=128), nullable=False),
        sa.Column("source_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("source_locator", sa.Text(), nullable=True),
        sa.Column(
            "discovered_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "length(btrim(source_system)) > 0",
            name="source_system_nonempty",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "owner_principal_id"],
            ["waxprep.tenant_memberships.tenant_id", "waxprep.tenant_memberships.principal_id"],
            name="fk_relationship_discoveries_tenant_owner_membership",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_relationship_discoveries"),
        sa.UniqueConstraint(
            "id", "tenant_id", "owner_principal_id", name="uq_relationship_discoveries_scope"
        ),
        schema=SCHEMA,
    )
    op.create_table(
        "relationship_assertions",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("discovery_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("subject_key", sa.Text(), nullable=False),
        sa.Column("predicate", sa.Text(), nullable=False),
        sa.Column("object", sa.Text(), nullable=False),
        sa.Column("object_key", sa.Text(), nullable=False),
        sa.Column("evidence", sa.Text(), nullable=False),
        sa.Column("model_confidence", sa.Float(), nullable=False),
        sa.Column("temporal_context", sa.Text(), nullable=True),
        sa.Column(
            "discovered_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("length(btrim(subject)) > 0", name="subject_nonempty"),
        sa.CheckConstraint("length(btrim(predicate)) > 0", name="predicate_nonempty"),
        sa.CheckConstraint("length(btrim(object)) > 0", name="object_nonempty"),
        sa.CheckConstraint("length(btrim(evidence)) > 0", name="evidence_nonempty"),
        sa.CheckConstraint(
            "model_confidence >= 0 AND model_confidence <= 1",
            name="model_confidence_unit_interval",
        ),
        sa.ForeignKeyConstraint(
            ["discovery_id", "tenant_id", "owner_principal_id"],
            [
                "waxprep.relationship_discoveries.id",
                "waxprep.relationship_discoveries.tenant_id",
                "waxprep.relationship_discoveries.owner_principal_id",
            ],
            name="fk_relationship_assertions_discovery_scope_discoveries",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_relationship_assertions"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_relationship_assertions_owner_subject",
        "relationship_assertions",
        ["tenant_id", "owner_principal_id", "subject_key"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_relationship_assertions_owner_object",
        "relationship_assertions",
        ["tenant_id", "owner_principal_id", "object_key"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_relationship_discoveries_owner_source",
        "relationship_discoveries",
        ["tenant_id", "owner_principal_id", "source_system", "source_id"],
        schema=SCHEMA,
    )
    for table in ("relationship_discoveries", "relationship_assertions"):
        op.execute(f"ALTER TABLE waxprep.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE waxprep.{table} FORCE ROW LEVEL SECURITY")
    for statement in CREATE_POLICIES.split(";"):
        if statement.strip():
            op.execute(statement)


def downgrade() -> None:
    for statement in DROP_POLICIES.split(";"):
        if statement.strip():
            op.execute(statement)
    op.drop_index(
        "ix_relationship_discoveries_owner_source",
        table_name="relationship_discoveries",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_relationship_assertions_owner_object",
        table_name="relationship_assertions",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_relationship_assertions_owner_subject",
        table_name="relationship_assertions",
        schema=SCHEMA,
    )
    op.drop_table("relationship_assertions", schema=SCHEMA)
    op.drop_table("relationship_discoveries", schema=SCHEMA)
