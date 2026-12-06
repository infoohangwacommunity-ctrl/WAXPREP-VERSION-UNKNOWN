"""PostgreSQL tables for Stage 36 Notebook knowledge claims and evidence."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    Computed,
    DateTime,
    Float,
    ForeignKeyConstraint,
    Index,
    String,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import TSVECTOR

from waxprep.database.schema import APPLICATION_SCHEMA, metadata

knowledge_items = Table(
    "student_notebook_knowledge_items",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("notebook_id", Uuid(as_uuid=True), nullable=False),
    Column("notebook_entry_id", Uuid(as_uuid=True), nullable=False),
    Column("tenant_id", Uuid(as_uuid=True), nullable=False),
    Column("owner_principal_id", Uuid(as_uuid=True), nullable=False),
    Column("label", String(500), nullable=False),
    Column("item_kind", String(128), nullable=False),
    Column(
        "search_vector",
        TSVECTOR(),
        Computed(
            "(setweight(to_tsvector('simple'::regconfig, label), 'A') || setweight(to_tsvector('simple'::regconfig, item_kind), 'B'))",
            persisted=True,
        ),
        nullable=False,
    ),
    Column(
        "search_text",
        Text,
        Computed("label || ' ' || item_kind", persisted=True),
        nullable=False,
    ),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("length(btrim(label)) > 0", name="label_nonempty"),
    CheckConstraint("length(btrim(item_kind)) > 0", name="item_kind_nonempty"),
    ForeignKeyConstraint(
        ["notebook_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.student_notebooks.id",
            f"{APPLICATION_SCHEMA}.student_notebooks.tenant_id",
            f"{APPLICATION_SCHEMA}.student_notebooks.owner_principal_id",
        ],
        name="fk_knowledge_items_scope_notebook",
        ondelete="CASCADE",
    ),
    ForeignKeyConstraint(
        ["notebook_entry_id", "notebook_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.student_notebook_entries.id",
            f"{APPLICATION_SCHEMA}.student_notebook_entries.notebook_id",
            f"{APPLICATION_SCHEMA}.student_notebook_entries.tenant_id",
            f"{APPLICATION_SCHEMA}.student_notebook_entries.owner_principal_id",
        ],
        name="fk_knowledge_items_scope_entry",
        ondelete="RESTRICT",
    ),
    UniqueConstraint(
        "id", "notebook_id", "tenant_id", "owner_principal_id", name="uq_knowledge_items_scope"
    ),
    schema=APPLICATION_SCHEMA,
)
Index(
    "ix_student_notebook_knowledge_items_search_vector",
    knowledge_items.c.search_vector,
    postgresql_using="gin",
)
Index(
    "ix_student_notebook_knowledge_items_search_text_trgm",
    knowledge_items.c.search_text,
    postgresql_using="gin",
    postgresql_ops={"search_text": "gin_trgm_ops"},
)
Index(
    "ix_student_notebook_knowledge_items_entry",
    knowledge_items.c.tenant_id,
    knowledge_items.c.owner_principal_id,
    knowledge_items.c.notebook_entry_id,
)

knowledge_claims = Table(
    "student_notebook_knowledge_claims",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("notebook_id", Uuid(as_uuid=True), nullable=False),
    Column("tenant_id", Uuid(as_uuid=True), nullable=False),
    Column("owner_principal_id", Uuid(as_uuid=True), nullable=False),
    Column("subject_item_id", Uuid(as_uuid=True), nullable=False),
    Column("predicate", String(500), nullable=False),
    Column(
        "search_vector",
        TSVECTOR(),
        Computed("to_tsvector('simple'::regconfig, predicate)", persisted=True),
        nullable=False,
    ),
    Column("search_text", String(500), Computed("predicate", persisted=True), nullable=False),
    Column("object_item_id", Uuid(as_uuid=True), nullable=False),
    Column("stance", String(16), nullable=False),
    Column("state", String(16), nullable=False, server_default="candidate"),
    Column("revision", BigInteger, nullable=False, server_default="1"),
    Column("recorded_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("observed_at", DateTime(timezone=True), nullable=True),
    Column("valid_from", DateTime(timezone=True), nullable=True),
    Column("valid_until", DateTime(timezone=True), nullable=True),
    Column("supersedes_claim_id", Uuid(as_uuid=True), nullable=True),
    Column("confidence_uncalibrated", Float, nullable=True),
    CheckConstraint("length(btrim(predicate)) > 0", name="predicate_nonempty"),
    CheckConstraint("stance IN ('asserts','denies','uncertain')", name="stance_supported"),
    CheckConstraint(
        "state IN ('candidate','retained','disputed','rejected','superseded','retracted')",
        name="state_supported",
    ),
    CheckConstraint("revision >= 1", name="revision_positive"),
    CheckConstraint(
        "valid_until IS NULL OR valid_from IS NULL OR valid_until > valid_from",
        name="valid_time_ordered",
    ),
    CheckConstraint(
        "confidence_uncalibrated IS NULL OR (confidence_uncalibrated >= 0 AND confidence_uncalibrated <= 1)",
        name="confidence_unit_interval",
    ),
    ForeignKeyConstraint(
        ["notebook_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.student_notebooks.id",
            f"{APPLICATION_SCHEMA}.student_notebooks.tenant_id",
            f"{APPLICATION_SCHEMA}.student_notebooks.owner_principal_id",
        ],
        name="fk_knowledge_claims_scope_notebook",
        ondelete="CASCADE",
    ),
    ForeignKeyConstraint(
        ["subject_item_id", "notebook_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.student_notebook_knowledge_items.id",
            f"{APPLICATION_SCHEMA}.student_notebook_knowledge_items.notebook_id",
            f"{APPLICATION_SCHEMA}.student_notebook_knowledge_items.tenant_id",
            f"{APPLICATION_SCHEMA}.student_notebook_knowledge_items.owner_principal_id",
        ],
        name="fk_knowledge_claims_subject_scope_item",
        ondelete="RESTRICT",
    ),
    ForeignKeyConstraint(
        ["object_item_id", "notebook_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.student_notebook_knowledge_items.id",
            f"{APPLICATION_SCHEMA}.student_notebook_knowledge_items.notebook_id",
            f"{APPLICATION_SCHEMA}.student_notebook_knowledge_items.tenant_id",
            f"{APPLICATION_SCHEMA}.student_notebook_knowledge_items.owner_principal_id",
        ],
        name="fk_knowledge_claims_object_scope_item",
        ondelete="RESTRICT",
    ),
    ForeignKeyConstraint(
        ["supersedes_claim_id", "notebook_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.student_notebook_knowledge_claims.id",
            f"{APPLICATION_SCHEMA}.student_notebook_knowledge_claims.notebook_id",
            f"{APPLICATION_SCHEMA}.student_notebook_knowledge_claims.tenant_id",
            f"{APPLICATION_SCHEMA}.student_notebook_knowledge_claims.owner_principal_id",
        ],
        name="fk_knowledge_claims_supersedes_scope_claim",
        ondelete="RESTRICT",
    ),
    UniqueConstraint(
        "id", "notebook_id", "tenant_id", "owner_principal_id", name="uq_knowledge_claims_scope"
    ),
    schema=APPLICATION_SCHEMA,
)
Index(
    "ix_student_notebook_knowledge_claims_search_text_trgm",
    knowledge_claims.c.search_text,
    postgresql_using="gin",
    postgresql_ops={"search_text": "gin_trgm_ops"},
)
Index(
    "ix_student_notebook_knowledge_claims_search_vector",
    knowledge_claims.c.search_vector,
    postgresql_using="gin",
)
Index(
    "ix_student_notebook_knowledge_claims_subject_recent",
    knowledge_claims.c.tenant_id,
    knowledge_claims.c.owner_principal_id,
    knowledge_claims.c.subject_item_id,
    knowledge_claims.c.recorded_at,
    knowledge_claims.c.id,
)
Index(
    "ix_student_notebook_knowledge_claims_object_recent",
    knowledge_claims.c.tenant_id,
    knowledge_claims.c.owner_principal_id,
    knowledge_claims.c.object_item_id,
    knowledge_claims.c.recorded_at,
    knowledge_claims.c.id,
)

knowledge_evidence = Table(
    "student_notebook_knowledge_evidence",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("claim_id", Uuid(as_uuid=True), nullable=False),
    Column("notebook_id", Uuid(as_uuid=True), nullable=False),
    Column("tenant_id", Uuid(as_uuid=True), nullable=False),
    Column("owner_principal_id", Uuid(as_uuid=True), nullable=False),
    Column("source_system", String(128), nullable=False),
    Column("source_id", String(256), nullable=False),
    Column("source_locator", String(1024), nullable=True),
    Column("source_recorded_at", DateTime(timezone=True), nullable=True),
    Column("excerpt", Text, nullable=False),
    Column("role", String(32), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("length(btrim(source_system)) > 0", name="source_system_nonempty"),
    CheckConstraint("length(btrim(source_id)) > 0", name="source_id_nonempty"),
    CheckConstraint(
        "length(btrim(excerpt)) > 0 AND length(excerpt) <= 8000", name="excerpt_bounded"
    ),
    CheckConstraint(
        "role IN ('supports_relationship','contradicts_relationship','contextualizes_relationship')",
        name="role_supported",
    ),
    ForeignKeyConstraint(
        ["claim_id", "notebook_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.student_notebook_knowledge_claims.id",
            f"{APPLICATION_SCHEMA}.student_notebook_knowledge_claims.notebook_id",
            f"{APPLICATION_SCHEMA}.student_notebook_knowledge_claims.tenant_id",
            f"{APPLICATION_SCHEMA}.student_notebook_knowledge_claims.owner_principal_id",
        ],
        name="fk_knowledge_evidence_scope_claim",
        ondelete="CASCADE",
    ),
    UniqueConstraint(
        "id", "notebook_id", "tenant_id", "owner_principal_id", name="uq_knowledge_evidence_scope"
    ),
    schema=APPLICATION_SCHEMA,
)
Index(
    "ix_student_notebook_knowledge_evidence_claim",
    knowledge_evidence.c.tenant_id,
    knowledge_evidence.c.owner_principal_id,
    knowledge_evidence.c.claim_id,
)

knowledge_decisions = Table(
    "student_notebook_knowledge_decisions",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("operation_id", Uuid(as_uuid=True), nullable=False),
    Column("claim_id", Uuid(as_uuid=True), nullable=False),
    Column("notebook_id", Uuid(as_uuid=True), nullable=False),
    Column("tenant_id", Uuid(as_uuid=True), nullable=False),
    Column("owner_principal_id", Uuid(as_uuid=True), nullable=False),
    Column("revision", BigInteger, nullable=False),
    Column("previous_state", String(16), nullable=False),
    Column("new_state", String(16), nullable=False),
    Column("actor", String(16), nullable=False),
    Column("rationale", String(4000), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("revision >= 1", name="revision_positive"),
    CheckConstraint("previous_state <> new_state", name="state_changes"),
    CheckConstraint("actor IN ('system','curator')", name="actor_supported"),
    CheckConstraint("length(btrim(rationale)) > 0", name="rationale_nonempty"),
    ForeignKeyConstraint(
        ["claim_id", "notebook_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.student_notebook_knowledge_claims.id",
            f"{APPLICATION_SCHEMA}.student_notebook_knowledge_claims.notebook_id",
            f"{APPLICATION_SCHEMA}.student_notebook_knowledge_claims.tenant_id",
            f"{APPLICATION_SCHEMA}.student_notebook_knowledge_claims.owner_principal_id",
        ],
        name="fk_knowledge_decisions_scope_claim",
        ondelete="CASCADE",
    ),
    UniqueConstraint(
        "operation_id",
        "tenant_id",
        "owner_principal_id",
        name="uq_knowledge_decisions_scope_operation",
    ),
    schema=APPLICATION_SCHEMA,
)
Index(
    "ix_student_notebook_knowledge_decisions_claim",
    knowledge_decisions.c.tenant_id,
    knowledge_decisions.c.owner_principal_id,
    knowledge_decisions.c.claim_id,
    knowledge_decisions.c.revision,
)

__all__ = ["knowledge_claims", "knowledge_decisions", "knowledge_evidence", "knowledge_items"]
