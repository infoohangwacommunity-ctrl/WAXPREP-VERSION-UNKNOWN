"""Add model-proposed links between distinct sourced assertions.

Revision ID: 33c000000000
Revises: 33b000000000
Create Date: 2026-12-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "33c000000000"
down_revision: str | None = "33b000000000"
branch_labels: str | None = None
depends_on: str | None = None
SCHEMA = "waxprep"
CREATE_POLICIES = """
CREATE POLICY relationship_cross_source_links_owner_select ON waxprep.relationship_cross_source_links
FOR SELECT USING (
 tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
 AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
CREATE POLICY relationship_cross_source_links_owner_insert ON waxprep.relationship_cross_source_links
FOR INSERT WITH CHECK (
 tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
 AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
"""


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_relationship_assertions_scope",
        "relationship_assertions",
        ["id", "tenant_id", "owner_principal_id"],
        schema=SCHEMA,
    )
    op.create_table(
        "relationship_cross_source_links",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("left_assertion_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("right_assertion_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("relationship", sa.Text(), nullable=False),
        sa.Column("model_confidence", sa.Float(), nullable=False),
        sa.Column(
            "discovered_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("left_assertion_id <> right_assertion_id", name="distinct_assertions"),
        sa.CheckConstraint("length(btrim(relationship)) > 0", name="relationship_nonempty"),
        sa.CheckConstraint(
            "model_confidence >= 0 AND model_confidence <= 1", name="model_confidence_unit_interval"
        ),
        sa.ForeignKeyConstraint(
            ["left_assertion_id", "tenant_id", "owner_principal_id"],
            [
                "waxprep.relationship_assertions.id",
                "waxprep.relationship_assertions.tenant_id",
                "waxprep.relationship_assertions.owner_principal_id",
            ],
            name="fk_relationship_cross_source_links_left_assertion_scope",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["right_assertion_id", "tenant_id", "owner_principal_id"],
            [
                "waxprep.relationship_assertions.id",
                "waxprep.relationship_assertions.tenant_id",
                "waxprep.relationship_assertions.owner_principal_id",
            ],
            name="fk_relationship_cross_source_links_right_assertion_scope",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "owner_principal_id"],
            ["waxprep.tenant_memberships.tenant_id", "waxprep.tenant_memberships.principal_id"],
            name="fk_relationship_cross_source_links_tenant_owner_membership",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_relationship_cross_source_links"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_relationship_cross_source_links_owner_left",
        "relationship_cross_source_links",
        ["tenant_id", "owner_principal_id", "left_assertion_id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_relationship_cross_source_links_owner_right",
        "relationship_cross_source_links",
        ["tenant_id", "owner_principal_id", "right_assertion_id"],
        schema=SCHEMA,
    )
    op.execute("ALTER TABLE waxprep.relationship_cross_source_links ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE waxprep.relationship_cross_source_links FORCE ROW LEVEL SECURITY")
    for statement in CREATE_POLICIES.split(";"):
        if statement.strip():
            op.execute(statement)


def downgrade() -> None:
    op.execute(
        "DROP POLICY IF EXISTS relationship_cross_source_links_owner_insert ON waxprep.relationship_cross_source_links"
    )
    op.execute(
        "DROP POLICY IF EXISTS relationship_cross_source_links_owner_select ON waxprep.relationship_cross_source_links"
    )
    op.drop_index(
        "ix_relationship_cross_source_links_owner_right",
        table_name="relationship_cross_source_links",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_relationship_cross_source_links_owner_left",
        table_name="relationship_cross_source_links",
        schema=SCHEMA,
    )
    op.drop_table("relationship_cross_source_links", schema=SCHEMA)
    op.drop_constraint(
        "uq_relationship_assertions_scope", "relationship_assertions", type_="unique", schema=SCHEMA
    )
