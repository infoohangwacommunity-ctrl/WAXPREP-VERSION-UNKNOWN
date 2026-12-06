"""Add source-owned lexical and fuzzy lexical retrieval projections.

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
_SEARCH_TABLES = (
    (
        "conversation_records",
        "ix_conversation_records_search_vector",
        "ix_conversation_records_search_text_trgm",
        "to_tsvector('simple'::regconfig, content)",
        "content",
    ),
    (
        "relationship_assertions",
        "ix_relationship_assertions_search_vector",
        "ix_relationship_assertions_search_text_trgm",
        "(setweight(to_tsvector('simple'::regconfig, subject || ' ' || predicate || ' ' || object), 'A') || setweight(to_tsvector('simple'::regconfig, evidence), 'B') || setweight(to_tsvector('simple'::regconfig, coalesce(temporal_context, '')), 'C'))",
        "subject || ' ' || predicate || ' ' || object || ' ' || evidence || ' ' || coalesce(temporal_context, '')",
    ),
    (
        "student_notebook_revisions",
        "ix_student_notebook_revisions_search_vector",
        "ix_student_notebook_revisions_search_text_trgm",
        "(setweight(to_tsvector('simple'::regconfig, title), 'A') || setweight(to_tsvector('simple'::regconfig, content), 'B'))",
        "title || ' ' || content",
    ),
    (
        "student_notebook_knowledge_items",
        "ix_student_notebook_knowledge_items_search_vector",
        "ix_student_notebook_knowledge_items_search_text_trgm",
        "(setweight(to_tsvector('simple'::regconfig, label), 'A') || setweight(to_tsvector('simple'::regconfig, item_kind), 'B'))",
        "label || ' ' || item_kind",
    ),
    (
        "student_notebook_knowledge_claims",
        "ix_student_notebook_knowledge_claims_search_vector",
        "ix_student_notebook_knowledge_claims_search_text_trgm",
        "to_tsvector('simple'::regconfig, predicate)",
        "predicate",
    ),
)


def upgrade() -> None:
    """Add generated search fields and owner-source-local indexes."""
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    for table, vector_index, trgm_index, vector_expression, text_expression in _SEARCH_TABLES:
        op.add_column(
            table,
            sa.Column(
                "search_vector",
                postgresql.TSVECTOR(),
                sa.Computed(vector_expression, persisted=True),
                nullable=False,
            ),
            schema=SCHEMA,
        )
        text_type = sa.String(500) if table == "student_notebook_knowledge_claims" else sa.Text()
        op.add_column(
            table,
            sa.Column(
                "search_text",
                text_type,
                sa.Computed(text_expression, persisted=True),
                nullable=False,
            ),
            schema=SCHEMA,
        )
        op.create_index(
            vector_index,
            table,
            ["search_vector"],
            schema=SCHEMA,
            postgresql_using="gin",
        )
        op.create_index(
            trgm_index,
            table,
            ["search_text"],
            schema=SCHEMA,
            postgresql_using="gin",
            postgresql_ops={"search_text": "gin_trgm_ops"},
        )


def downgrade() -> None:
    """Remove derived columns and indexes but leave the shared extension installed."""
    for table, vector_index, trgm_index, _, _ in reversed(_SEARCH_TABLES):
        op.drop_index(trgm_index, table_name=table, schema=SCHEMA)
        op.drop_index(vector_index, table_name=table, schema=SCHEMA)
        op.drop_column(table, "search_text", schema=SCHEMA)
        op.drop_column(table, "search_vector", schema=SCHEMA)
