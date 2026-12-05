"""Add the owner-scoped index required for bounded conversation discovery.

Revision ID: 34a000000000
Revises: 33c000000000
Create Date: 2026-12-05
"""

from __future__ import annotations

from alembic import op

revision: str = "34a000000000"
down_revision: str | None = "33c000000000"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_index(
        "ix_conversations_owner_recent",
        "conversations",
        ["tenant_id", "owner_principal_id", "created_at", "id"],
        schema="waxprep",
    )


def downgrade() -> None:
    op.drop_index("ix_conversations_owner_recent", table_name="conversations", schema="waxprep")
