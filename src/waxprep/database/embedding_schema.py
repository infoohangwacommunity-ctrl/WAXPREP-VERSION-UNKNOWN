"""Stage 38 owner-scoped derived vector representations; server requires pgvector."""

from __future__ import annotations

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Table,
    UniqueConstraint,
    Uuid,
    func,
)

from waxprep.database.schema import APPLICATION_SCHEMA, metadata

semantic_embeddings = Table(
    "semantic_embeddings",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("tenant_id", Uuid(as_uuid=True), nullable=False),
    Column("owner_principal_id", Uuid(as_uuid=True), nullable=False),
    Column("source_system", String(128), nullable=False),
    Column("source_id", String(256), nullable=False),
    Column("source_revision_id", String(256), nullable=False),
    # Typed optional owner FK: Stage 38 currently indexes Notebook revisions.
    # Its ON DELETE CASCADE closes the index/delete race; later source owners
    # leave this field NULL until they define an equivalent lifecycle relation.
    Column("notebook_revision_id", Uuid(as_uuid=True), nullable=True),
    Column("profile_id", String(128), nullable=False),
    Column("compatibility_fingerprint", String(64), nullable=False),
    Column("provider", String(128), nullable=False),
    Column("model", String(128), nullable=False),
    Column("model_version", String(128), nullable=False),
    Column("dimensions", Integer, nullable=False),
    Column("chunk_start", Integer, nullable=False),
    Column("chunk_end", Integer, nullable=False),
    Column("source_locator", String(1024), nullable=False),
    Column("content_digest", String(64), nullable=False),
    Column("embedding", VECTOR(), nullable=False),
    Column("recorded_at", DateTime(timezone=True), nullable=True),
    Column("indexed_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint(
        "dimensions > 0 AND vector_dims(embedding) = dimensions", name="dimensions_match"
    ),
    CheckConstraint("chunk_start >= 0 AND chunk_end > chunk_start", name="chunk_span_valid"),
    CheckConstraint("content_digest ~ '^[0-9a-f]{64}$'", name="content_digest_sha256"),
    CheckConstraint("compatibility_fingerprint ~ '^[0-9a-f]{64}$'", name="profile_fingerprint"),
    CheckConstraint("vector_norm(embedding) > 0", name="embedding_nonzero"),
    CheckConstraint(
        "(source_system = 'student_notebook_revision' AND notebook_revision_id IS NOT NULL) "
        "OR (source_system <> 'student_notebook_revision' AND notebook_revision_id IS NULL)",
        name="notebook_revision_reference_consistent",
    ),
    ForeignKeyConstraint(
        ["notebook_revision_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.student_notebook_revisions.id",
            f"{APPLICATION_SCHEMA}.student_notebook_revisions.tenant_id",
            f"{APPLICATION_SCHEMA}.student_notebook_revisions.owner_principal_id",
        ],
        name="fk_semantic_embeddings_notebook_revision_scope",
        ondelete="CASCADE",
    ),
    ForeignKeyConstraint(
        ["tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.tenant_memberships.tenant_id",
            f"{APPLICATION_SCHEMA}.tenant_memberships.principal_id",
        ],
        name="fk_semantic_embeddings_scope_membership",
        ondelete="RESTRICT",
    ),
    UniqueConstraint(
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
    schema=APPLICATION_SCHEMA,
)
Index(
    "ix_semantic_embeddings_owner_profile_source",
    semantic_embeddings.c.tenant_id,
    semantic_embeddings.c.owner_principal_id,
    semantic_embeddings.c.profile_id,
    semantic_embeddings.c.source_system,
)
Index(
    "ix_semantic_embeddings_owner_revision",
    semantic_embeddings.c.tenant_id,
    semantic_embeddings.c.owner_principal_id,
    semantic_embeddings.c.source_system,
    semantic_embeddings.c.source_id,
    semantic_embeddings.c.profile_id,
)
