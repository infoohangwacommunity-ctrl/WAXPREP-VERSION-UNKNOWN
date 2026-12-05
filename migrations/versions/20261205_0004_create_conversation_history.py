"""Create private, ordered conversation-history records.

Revision ID: 33a000000000
Revises: 27a000000000
Create Date: 2026-12-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "33a000000000"
down_revision: str | None = "27a000000000"
branch_labels: str | None = None
depends_on: str | None = None
SCHEMA = "waxprep"


CREATE_CONVERSATION_POLICIES = """
CREATE POLICY conversation_owner_select ON waxprep.conversations
FOR SELECT
USING (
    tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
    AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
CREATE POLICY conversation_owner_insert ON waxprep.conversations
FOR INSERT
WITH CHECK (
    tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
    AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
CREATE POLICY conversation_owner_update ON waxprep.conversations
FOR UPDATE
USING (
    tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
    AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
)
WITH CHECK (
    tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
    AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
CREATE POLICY conversation_record_owner_select ON waxprep.conversation_records
FOR SELECT
USING (
    tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
    AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
CREATE POLICY conversation_record_owner_insert ON waxprep.conversation_records
FOR INSERT
WITH CHECK (
    tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
    AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
"""

DROP_CONVERSATION_POLICIES = """
DROP POLICY IF EXISTS conversation_record_owner_insert ON waxprep.conversation_records;
DROP POLICY IF EXISTS conversation_record_owner_select ON waxprep.conversation_records;
DROP POLICY IF EXISTS conversation_owner_update ON waxprep.conversations;
DROP POLICY IF EXISTS conversation_owner_insert ON waxprep.conversations;
DROP POLICY IF EXISTS conversation_owner_select ON waxprep.conversations;
"""


def upgrade() -> None:
    op.create_table(
        "conversations",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("last_record_order", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "last_record_order >= 0", name="ck_conversations_last_record_order_nonnegative"
        ),
        sa.ForeignKeyConstraint(
            ["owner_principal_id"],
            ["waxprep.principals.id"],
            name="fk_conversations_owner_principal_id_principals",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["waxprep.tenants.id"],
            name="fk_conversations_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_conversations"),
        sa.UniqueConstraint("id", "tenant_id", "owner_principal_id", name="uq_conversations_scope"),
        schema=SCHEMA,
    )
    op.create_table(
        "conversation_records",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("conversation_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("order_number", sa.BigInteger(), nullable=False),
        sa.Column("speaker", sa.String(length=16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "recorded_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "order_number > 0", name="ck_conversation_records_order_number_positive"
        ),
        sa.CheckConstraint(
            "speaker IN ('participant', 'assistant')",
            name="ck_conversation_records_speaker_supported",
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id", "tenant_id", "owner_principal_id"],
            [
                "waxprep.conversations.id",
                "waxprep.conversations.tenant_id",
                "waxprep.conversations.owner_principal_id",
            ],
            name="fk_conversation_records_conversation_scope_conversations",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_conversation_records"),
        sa.UniqueConstraint(
            "conversation_id", "order_number", name="uq_conversation_records_conversation_order"
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_conversation_records_owner_recent",
        "conversation_records",
        ["tenant_id", "owner_principal_id", "conversation_id", "order_number"],
        schema=SCHEMA,
    )
    op.execute("ALTER TABLE waxprep.conversations ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE waxprep.conversations FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE waxprep.conversation_records ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE waxprep.conversation_records FORCE ROW LEVEL SECURITY")
    for statement in CREATE_CONVERSATION_POLICIES.split(";"):
        if statement.strip():
            op.execute(statement)


def downgrade() -> None:
    for statement in DROP_CONVERSATION_POLICIES.split(";"):
        if statement.strip():
            op.execute(statement)
    op.drop_index(
        "ix_conversation_records_owner_recent",
        table_name="conversation_records",
        schema=SCHEMA,
    )
    op.drop_table("conversation_records", schema=SCHEMA)
    op.drop_table("conversations", schema=SCHEMA)
