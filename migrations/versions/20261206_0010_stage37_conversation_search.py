"""Add source-owned PostgreSQL lexical retrieval for conversation records.

Revision ID: 37a000000000
Revises: 36a000000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "37a000000000"
down_revision: str | None = "36a000000000"
branch_labels: str | None = None
depends_on: str | None = None
SCHEMA = "waxprep"
TABLE = "conversation_records"
INDEX = "ix_conversation_records_search_vector"


def upgrade() -> None:
    """Add a generated lexical projection and its in-database inverted index."""
    op.add_column(
        TABLE,
        sa.Column(
            "search_vector",
            postgresql.TSVECTOR(),
            sa.Computed("to_tsvector('simple'::regconfig, content)", persisted=True),
            nullable=False,
        ),
        schema=SCHEMA,
    )
    op.create_index(
        INDEX,
        TABLE,
        ["search_vector"],
        schema=SCHEMA,
        postgresql_using="gin",
    )


def downgrade() -> None:
    """Remove only the derived search projection and index."""
    op.drop_index(INDEX, table_name=TABLE, schema=SCHEMA)
    op.drop_column(TABLE, "search_vector", schema=SCHEMA)
