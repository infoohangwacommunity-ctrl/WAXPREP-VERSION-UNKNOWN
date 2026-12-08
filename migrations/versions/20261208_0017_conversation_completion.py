"""Preserve assistant response completion without inventing historical status.

Revision ID: 39a000000000
Revises: 38e000000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "39a000000000"
down_revision: str | None = "38e000000000"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "conversation_records",
        sa.Column("completion", sa.String(16), nullable=True),
        schema="waxprep",
    )
    op.create_check_constraint(
        op.f("ck_conversation_records_completion_supported"),
        "conversation_records",
        "completion IS NULL OR (speaker = 'assistant' AND completion IN ('completed', 'incomplete'))",
        schema="waxprep",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_conversation_records_completion_supported"),
        "conversation_records",
        type_="check",
        schema="waxprep",
    )
    op.drop_column("conversation_records", "completion", schema="waxprep")
