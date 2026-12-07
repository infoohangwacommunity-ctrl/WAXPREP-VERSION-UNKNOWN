"""Transactional work handoff for Notebook revision embeddings."""

from __future__ import annotations

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Table,
    Uuid,
    func,
)

from waxprep.database.schema import APPLICATION_SCHEMA, metadata

notebook_embedding_work = Table(
    "notebook_embedding_work",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("tenant_id", Uuid(as_uuid=True), nullable=False),
    Column("owner_principal_id", Uuid(as_uuid=True), nullable=False),
    Column("notebook_id", Uuid(as_uuid=True), nullable=False),
    Column("entry_id", Uuid(as_uuid=True), nullable=False),
    Column("revision_id", Uuid(as_uuid=True), nullable=False),
    Column("status", String(16), nullable=False, server_default="pending"),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column(
        "available_at",
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    ),
    Column("lease_token", Uuid(as_uuid=True), nullable=True),
    Column("lease_expires_at", DateTime(timezone=True), nullable=True),
    Column("broker_job_id", String(256), nullable=True),
    Column("failure_code", String(64), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint(
        "status IN ('pending','leased','enqueued','processing','completed','failed','stale')",
        name="status_supported",
    ),
    CheckConstraint("attempts >= 0", name="attempts_nonnegative"),
    CheckConstraint("(lease_token IS NULL) = (lease_expires_at IS NULL)", name="lease_pair"),
    ForeignKeyConstraint(
        ["revision_id", "entry_id", "notebook_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.student_notebook_revisions.id",
            f"{APPLICATION_SCHEMA}.student_notebook_revisions.entry_id",
            f"{APPLICATION_SCHEMA}.student_notebook_revisions.notebook_id",
            f"{APPLICATION_SCHEMA}.student_notebook_revisions.tenant_id",
            f"{APPLICATION_SCHEMA}.student_notebook_revisions.owner_principal_id",
        ],
        name="fk_notebook_embedding_work_revision_scope",
        ondelete="CASCADE",
    ),
    Index("uq_notebook_embedding_work_revision", "revision_id", unique=True),
    schema=APPLICATION_SCHEMA,
)
Index(
    "ix_notebook_embedding_work_dispatch",
    notebook_embedding_work.c.status,
    notebook_embedding_work.c.available_at,
    notebook_embedding_work.c.lease_expires_at,
)
Index(
    "ix_notebook_embedding_work_owner",
    notebook_embedding_work.c.tenant_id,
    notebook_embedding_work.c.owner_principal_id,
    notebook_embedding_work.c.status,
)
