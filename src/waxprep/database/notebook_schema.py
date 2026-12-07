"""PostgreSQL schema for private, revisioned Stage 35 Student Notebooks."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    Computed,
    DateTime,
    ForeignKeyConstraint,
    Index,
    String,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR

from waxprep.database.schema import APPLICATION_SCHEMA, metadata

notebooks = Table(
    "student_notebooks",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("tenant_id", Uuid(as_uuid=True), nullable=False),
    Column("owner_principal_id", Uuid(as_uuid=True), nullable=False),
    Column("version", BigInteger, nullable=False, server_default="0"),
    Column("overview_content", Text, nullable=False, server_default=""),
    Column("overview_entry_ids", JSONB, nullable=False, server_default="[]"),
    Column("overview_status", String(16), nullable=False, server_default="empty"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("version >= 0", name="version_nonnegative"),
    CheckConstraint("length(overview_content) <= 20000", name="overview_content_bounded"),
    CheckConstraint(
        "overview_status IN ('empty','ready','stale','incomplete')",
        name="overview_status_supported",
    ),
    ForeignKeyConstraint(
        ["tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.tenant_memberships.tenant_id",
            f"{APPLICATION_SCHEMA}.tenant_memberships.principal_id",
        ],
        name="fk_student_notebooks_scope_membership",
        ondelete="RESTRICT",
    ),
    UniqueConstraint("tenant_id", "owner_principal_id", name="uq_student_notebooks_owner_scope"),
    UniqueConstraint("id", "tenant_id", "owner_principal_id", name="uq_student_notebooks_scope"),
    schema=APPLICATION_SCHEMA,
)

notebook_entries = Table(
    "student_notebook_entries",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("notebook_id", Uuid(as_uuid=True), nullable=False),
    Column("tenant_id", Uuid(as_uuid=True), nullable=False),
    Column("owner_principal_id", Uuid(as_uuid=True), nullable=False),
    Column("version", BigInteger, nullable=False),
    Column("status", String(16), nullable=False, server_default="active"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("version >= 1", name="version_positive"),
    CheckConstraint("status IN ('active','archived','deleted')", name="status_supported"),
    ForeignKeyConstraint(
        ["notebook_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.student_notebooks.id",
            f"{APPLICATION_SCHEMA}.student_notebooks.tenant_id",
            f"{APPLICATION_SCHEMA}.student_notebooks.owner_principal_id",
        ],
        name="fk_student_notebook_entries_scope_notebook",
        ondelete="RESTRICT",
    ),
    UniqueConstraint(
        "id",
        "notebook_id",
        "tenant_id",
        "owner_principal_id",
        name="uq_student_notebook_entries_scope",
    ),
    schema=APPLICATION_SCHEMA,
)
Index(
    "ix_student_notebook_entries_owner_active",
    notebook_entries.c.tenant_id,
    notebook_entries.c.owner_principal_id,
    notebook_entries.c.status,
    notebook_entries.c.updated_at,
    notebook_entries.c.id,
)

notebook_revisions = Table(
    "student_notebook_revisions",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("entry_id", Uuid(as_uuid=True), nullable=False),
    Column("notebook_id", Uuid(as_uuid=True), nullable=False),
    Column("tenant_id", Uuid(as_uuid=True), nullable=False),
    Column("owner_principal_id", Uuid(as_uuid=True), nullable=False),
    Column("revision_number", BigInteger, nullable=False),
    Column("kind", String(32), nullable=False),
    Column("title", String(500), nullable=False),
    Column("content", Text, nullable=False),
    Column(
        "search_vector",
        TSVECTOR(),
        Computed(
            "(setweight(to_tsvector('simple'::regconfig, title), 'A') || setweight(to_tsvector('simple'::regconfig, content), 'B'))",
            persisted=True,
        ),
        nullable=False,
    ),
    Column(
        "search_text",
        Text,
        Computed("title || ' ' || content", persisted=True),
        nullable=False,
    ),
    Column("observed_at", DateTime(timezone=True), nullable=True),
    Column("valid_from", DateTime(timezone=True), nullable=True),
    Column("valid_until", DateTime(timezone=True), nullable=True),
    Column("supersedes_revision_id", Uuid(as_uuid=True), nullable=True),
    Column("operation_id", Uuid(as_uuid=True), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("revision_number >= 1", name="revision_number_positive"),
    CheckConstraint(
        "kind IN ('direct_statement','observation','recommendation')", name="kind_supported"
    ),
    CheckConstraint("length(btrim(title)) > 0 AND length(title) <= 500", name="title_bounded"),
    CheckConstraint(
        "length(btrim(content)) > 0 AND length(content) <= 20000", name="content_bounded"
    ),
    CheckConstraint(
        "valid_until IS NULL OR valid_from IS NULL OR valid_until > valid_from",
        name="valid_time_ordered",
    ),
    ForeignKeyConstraint(
        ["entry_id", "notebook_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.student_notebook_entries.id",
            f"{APPLICATION_SCHEMA}.student_notebook_entries.notebook_id",
            f"{APPLICATION_SCHEMA}.student_notebook_entries.tenant_id",
            f"{APPLICATION_SCHEMA}.student_notebook_entries.owner_principal_id",
        ],
        name="fk_student_notebook_revisions_scope_entry",
        ondelete="CASCADE",
    ),
    UniqueConstraint("entry_id", "revision_number", name="uq_student_notebook_revision_number"),
    UniqueConstraint(
        "id",
        "entry_id",
        "notebook_id",
        "tenant_id",
        "owner_principal_id",
        name="uq_student_notebook_revisions_scope",
    ),
    UniqueConstraint(
        "id",
        "tenant_id",
        "owner_principal_id",
        name="uq_student_notebook_revisions_owner_scope",
    ),
    UniqueConstraint("operation_id", name="uq_student_notebook_revision_operation"),
    schema=APPLICATION_SCHEMA,
)
Index(
    "ix_student_notebook_revisions_search_text_trgm",
    notebook_revisions.c.search_text,
    postgresql_using="gin",
    postgresql_ops={"search_text": "gin_trgm_ops"},
)
Index(
    "ix_student_notebook_revisions_search_vector",
    notebook_revisions.c.search_vector,
    postgresql_using="gin",
)
Index(
    "ix_student_notebook_revisions_owner_entry",
    notebook_revisions.c.tenant_id,
    notebook_revisions.c.owner_principal_id,
    notebook_revisions.c.entry_id,
    notebook_revisions.c.revision_number,
)

notebook_source_references = Table(
    "student_notebook_source_references",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("revision_id", Uuid(as_uuid=True), nullable=False),
    Column("entry_id", Uuid(as_uuid=True), nullable=False),
    Column("notebook_id", Uuid(as_uuid=True), nullable=False),
    Column("tenant_id", Uuid(as_uuid=True), nullable=False),
    Column("owner_principal_id", Uuid(as_uuid=True), nullable=False),
    Column("source_system", String(128), nullable=False),
    Column("source_id", String(256), nullable=False),
    Column("source_locator", String(1024), nullable=True),
    Column("source_recorded_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("length(btrim(source_system)) > 0", name="source_system_nonempty"),
    CheckConstraint("length(btrim(source_id)) > 0", name="source_id_nonempty"),
    ForeignKeyConstraint(
        ["revision_id", "entry_id", "notebook_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.student_notebook_revisions.id",
            f"{APPLICATION_SCHEMA}.student_notebook_revisions.entry_id",
            f"{APPLICATION_SCHEMA}.student_notebook_revisions.notebook_id",
            f"{APPLICATION_SCHEMA}.student_notebook_revisions.tenant_id",
            f"{APPLICATION_SCHEMA}.student_notebook_revisions.owner_principal_id",
        ],
        name="fk_student_notebook_source_refs_scope_revision",
        ondelete="CASCADE",
    ),
    UniqueConstraint(
        "revision_id",
        "source_system",
        "source_id",
        "source_locator",
        name="uq_student_notebook_revision_source",
    ),
    schema=APPLICATION_SCHEMA,
)
Index(
    "ix_student_notebook_sources_owner_source",
    notebook_source_references.c.tenant_id,
    notebook_source_references.c.owner_principal_id,
    notebook_source_references.c.source_system,
    notebook_source_references.c.source_id,
)

notebook_overview_revisions = Table(
    "student_notebook_overview_revisions",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("notebook_id", Uuid(as_uuid=True), nullable=False),
    Column("tenant_id", Uuid(as_uuid=True), nullable=False),
    Column("owner_principal_id", Uuid(as_uuid=True), nullable=False),
    Column("revision_number", BigInteger, nullable=False),
    Column("content", Text, nullable=False),
    Column("entry_ids", JSONB, nullable=False),
    Column("operation_id", Uuid(as_uuid=True), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("revision_number >= 1", name="revision_number_positive"),
    CheckConstraint("length(content) <= 20000", name="content_bounded"),
    ForeignKeyConstraint(
        ["notebook_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.student_notebooks.id",
            f"{APPLICATION_SCHEMA}.student_notebooks.tenant_id",
            f"{APPLICATION_SCHEMA}.student_notebooks.owner_principal_id",
        ],
        name="fk_student_notebook_overview_revision_scope",
        ondelete="CASCADE",
    ),
    UniqueConstraint(
        "notebook_id", "revision_number", name="uq_student_notebook_overview_revision_number"
    ),
    UniqueConstraint("operation_id", name="uq_student_notebook_overview_operation"),
    schema=APPLICATION_SCHEMA,
)

notebook_operations = Table(
    "student_notebook_operations",
    metadata,
    Column("operation_id", Uuid(as_uuid=True), primary_key=True),
    Column("notebook_id", Uuid(as_uuid=True), nullable=False),
    Column("tenant_id", Uuid(as_uuid=True), nullable=False),
    Column("owner_principal_id", Uuid(as_uuid=True), nullable=False),
    Column("operation", String(16), nullable=False),
    Column("entry_id", Uuid(as_uuid=True), nullable=True),
    Column("notebook_version", BigInteger, nullable=False),
    Column("request_hash", String(64), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint(
        "operation IN ('create','revise','archive','delete','overview')", name="operation_supported"
    ),
    CheckConstraint("notebook_version >= 0", name="notebook_version_nonnegative"),
    ForeignKeyConstraint(
        ["notebook_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.student_notebooks.id",
            f"{APPLICATION_SCHEMA}.student_notebooks.tenant_id",
            f"{APPLICATION_SCHEMA}.student_notebooks.owner_principal_id",
        ],
        name="fk_student_notebook_operations_scope",
        ondelete="CASCADE",
    ),
    schema=APPLICATION_SCHEMA,
)
