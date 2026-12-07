"""Add owner-scoped, revision-bound Stage 38 vector representations.

Revision ID: 38a000000000
Revises: 33d000000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import VECTOR

revision: str = "38a000000000"
down_revision: str | None = "33d000000000"
branch_labels: str | None = None
depends_on: str | None = None
SCHEMA = "waxprep"
TABLE = "semantic_embeddings"
_SCOPE = (
    "tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid "
    "AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid"
)


def upgrade() -> None:
    """Install pgvector and create forced-RLS derived-vector storage."""
    # Extension binaries must be installed by the database operator/platform first.
    # This migration may need a migration role with CREATE EXTENSION privileges.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("source_system", sa.String(128), nullable=False),
        sa.Column("source_id", sa.String(256), nullable=False),
        sa.Column("source_revision_id", sa.String(256), nullable=False),
        sa.Column("profile_id", sa.String(128), nullable=False),
        sa.Column("provider", sa.String(128), nullable=False),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("model_version", sa.String(128), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("chunk_start", sa.Integer(), nullable=False),
        sa.Column("chunk_end", sa.Integer(), nullable=False),
        sa.Column("source_locator", sa.String(1024), nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column("embedding", VECTOR(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "indexed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "dimensions > 0 AND vector_dims(embedding) = dimensions",
            name="ck_semantic_embeddings_dimensions_match",
        ),
        sa.CheckConstraint(
            "chunk_start >= 0 AND chunk_end > chunk_start",
            name="ck_semantic_embeddings_chunk_span_valid",
        ),
        sa.CheckConstraint(
            "content_digest ~ '^[0-9a-f]{64}$'",
            name="ck_semantic_embeddings_content_digest_sha256",
        ),
        sa.CheckConstraint(
            "vector_norm(embedding) > 0",
            name="ck_semantic_embeddings_embedding_nonzero",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "owner_principal_id"],
            ["waxprep.tenant_memberships.tenant_id", "waxprep.tenant_memberships.principal_id"],
            name="fk_semantic_embeddings_scope_membership",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "owner_principal_id",
            "source_system",
            "source_id",
            "source_revision_id",
            "profile_id",
            "chunk_start",
            "chunk_end",
            name="uq_semantic_embeddings_scope_source_profile_chunk",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_semantic_embeddings_owner_profile_source",
        TABLE,
        ["tenant_id", "owner_principal_id", "profile_id", "source_system"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_semantic_embeddings_owner_revision",
        TABLE,
        ["tenant_id", "owner_principal_id", "source_system", "source_id", "profile_id"],
        schema=SCHEMA,
    )
    op.execute(f"ALTER TABLE {SCHEMA}.{TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {SCHEMA}.{TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY semantic_embeddings_owner_select ON {SCHEMA}.{TABLE} "
        f"FOR SELECT USING ({_SCOPE})"
    )
    op.execute(
        f"CREATE POLICY semantic_embeddings_owner_insert ON {SCHEMA}.{TABLE} "
        f"FOR INSERT WITH CHECK ({_SCOPE})"
    )
    op.execute(
        f"CREATE POLICY semantic_embeddings_owner_update ON {SCHEMA}.{TABLE} "
        f"FOR UPDATE USING ({_SCOPE}) WITH CHECK ({_SCOPE})"
    )
    op.execute(
        f"CREATE POLICY semantic_embeddings_owner_delete ON {SCHEMA}.{TABLE} "
        f"FOR DELETE USING ({_SCOPE})"
    )


def downgrade() -> None:
    """Remove Stage 38 storage while leaving shared pgvector installed."""
    for action in ("delete", "update", "insert", "select"):
        op.execute(
            f"DROP POLICY IF EXISTS semantic_embeddings_owner_{action} ON {SCHEMA}.{TABLE}"
        )
    op.execute(f"ALTER TABLE {SCHEMA}.{TABLE} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {SCHEMA}.{TABLE} DISABLE ROW LEVEL SECURITY")
    op.drop_index("ix_semantic_embeddings_owner_revision", table_name=TABLE, schema=SCHEMA)
    op.drop_index("ix_semantic_embeddings_owner_profile_source", table_name=TABLE, schema=SCHEMA)
    op.drop_table(TABLE, schema=SCHEMA)
