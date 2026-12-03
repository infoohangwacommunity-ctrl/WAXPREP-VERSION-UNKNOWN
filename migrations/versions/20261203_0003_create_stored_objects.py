"""Add owner-scoped object metadata for the Stage 27 control plane.

Revision ID: 27a000000000
Revises: 25a000000000
Create Date: 2026-12-03
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "27a000000000"
down_revision: str | None = "25a000000000"
branch_labels: str | None = None
depends_on: str | None = None
SCHEMA = "waxprep"


CREATE_POLICY = """
CREATE POLICY stored_objects_owner_scope ON waxprep.stored_objects
USING (
    tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
    AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
)
WITH CHECK (
    tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
    AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
)
"""


DROP_POLICY = "DROP POLICY IF EXISTS stored_objects_owner_scope ON waxprep.stored_objects"


def upgrade() -> None:
    op.create_table(
        "stored_objects",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("created_by_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("idempotency_key", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("state", sa.String(16), server_default="pending", nullable=False),
        sa.Column("storage_key", sa.String(128), nullable=False),
        sa.Column("storage_generation", sa.String(512), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("checksum_algorithm", sa.String(64), nullable=True),
        sa.Column("checksum_value", sa.String(256), nullable=True),
        sa.Column("display_name", sa.String(255), nullable=True),
        sa.Column("content_type_hint", sa.String(255), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("state IN ('pending', 'available')", name="stored_object_state"),
        sa.CheckConstraint(
            "(state = 'pending' AND storage_generation IS NULL AND size_bytes IS NULL "
            "AND checksum_algorithm IS NULL AND checksum_value IS NULL AND available_at IS NULL) "
            "OR (state = 'available' AND storage_generation IS NOT NULL AND size_bytes >= 0 "
            "AND checksum_algorithm IS NOT NULL AND checksum_value IS NOT NULL "
            "AND available_at IS NOT NULL)",
            name="stored_object_state_fields",
        ),
        sa.CheckConstraint("length(storage_key) > 0", name="stored_object_storage_key_nonempty"),
        sa.CheckConstraint(
            "display_name IS NULL OR (length(display_name) > 0 AND length(display_name) <= 255)",
            name="stored_object_display_name_length",
        ),
        sa.CheckConstraint(
            "content_type_hint IS NULL OR "
            "(length(content_type_hint) > 0 AND length(content_type_hint) <= 255)",
            name="stored_object_content_type_hint_length",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["waxprep.tenants.id"],
            name="fk_stored_objects_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["owner_principal_id"],
            ["waxprep.principals.id"],
            name="fk_stored_objects_owner_principal_id_principals",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_principal_id"],
            ["waxprep.principals.id"],
            name="fk_stored_objects_created_by_principal_id_principals",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_stored_objects"),
        sa.UniqueConstraint("storage_key", name="uq_stored_objects_storage_key"),
        schema=SCHEMA,
    )
    op.create_index(
        "uq_stored_objects_owner_idempotency",
        "stored_objects",
        ["tenant_id", "owner_principal_id", "idempotency_key"],
        unique=True,
        schema=SCHEMA,
    )
    op.create_index(
        "ix_stored_objects_owner_state_created",
        "stored_objects",
        ["tenant_id", "owner_principal_id", "state", "created_at"],
        schema=SCHEMA,
    )
    op.execute("ALTER TABLE waxprep.stored_objects ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE waxprep.stored_objects FORCE ROW LEVEL SECURITY")
    op.execute(CREATE_POLICY)


def downgrade() -> None:
    op.execute(DROP_POLICY)
    op.drop_index(
        "ix_stored_objects_owner_state_created", table_name="stored_objects", schema=SCHEMA
    )
    op.drop_index("uq_stored_objects_owner_idempotency", table_name="stored_objects", schema=SCHEMA)
    op.drop_table("stored_objects", schema=SCHEMA)
