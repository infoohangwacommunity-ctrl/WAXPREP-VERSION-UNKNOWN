"""PostgreSQL schema for tenant-scoped sourced relationship candidates and links."""

from __future__ import annotations

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Computed,
    DateTime,
    Float,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR

from waxprep.database.schema import APPLICATION_SCHEMA, metadata

relationship_discoveries = Table(
    "relationship_discoveries",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("tenant_id", Uuid(as_uuid=True), nullable=False),
    Column("owner_principal_id", Uuid(as_uuid=True), nullable=False),
    Column("source_system", String(128), nullable=False),
    Column("source_id", Uuid(as_uuid=True), nullable=False),
    Column("source_locator", Text, nullable=True),
    Column("source_revision_id", String(256), nullable=True),
    Column("source_content_digest", String(64), nullable=True),
    Column("source_type", String(256), nullable=True),
    Column("source_occurred_at", DateTime(timezone=True), nullable=True),
    Column("source_created_at", DateTime(timezone=True), nullable=True),
    Column("source_modified_at", DateTime(timezone=True), nullable=True),
    Column("pipeline_version", String(256), nullable=True),
    Column("prompt_version", String(256), nullable=True),
    Column("prompt_digest", String(64), nullable=True),
    Column("extraction_schema_version", String(256), nullable=True),
    Column("model_provider", String(256), nullable=True),
    Column("model_profile", String(256), nullable=True),
    Column("model_version", String(256), nullable=True),
    Column("correlation_id", Uuid(as_uuid=True), nullable=True),
    Column("comparison_exhausted", Boolean, nullable=False, server_default="true"),
    Column("discovery_run_id", Uuid(as_uuid=True), nullable=True),
    Column("discovered_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("length(btrim(source_system)) > 0", name="source_system_nonempty"),
    CheckConstraint(
        "source_content_digest IS NULL OR source_content_digest ~ '^[0-9a-f]{64}$'",
        name="source_digest_sha256",
    ),
    ForeignKeyConstraint(
        ["discovery_run_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.relationship_discovery_runs.id",
            f"{APPLICATION_SCHEMA}.relationship_discovery_runs.tenant_id",
            f"{APPLICATION_SCHEMA}.relationship_discovery_runs.owner_principal_id",
        ],
        name="fk_relationship_discoveries_discovery_run_scope",
        ondelete="RESTRICT",
    ),
    ForeignKeyConstraint(
        ["tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.tenant_memberships.tenant_id",
            f"{APPLICATION_SCHEMA}.tenant_memberships.principal_id",
        ],
        name="fk_relationship_discoveries_tenant_owner_membership",
        ondelete="RESTRICT",
    ),
    UniqueConstraint(
        "id", "tenant_id", "owner_principal_id", name="uq_relationship_discoveries_scope"
    ),
    schema=APPLICATION_SCHEMA,
)

relationship_assertions = Table(
    "relationship_assertions",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("discovery_id", Uuid(as_uuid=True), nullable=False),
    Column("tenant_id", Uuid(as_uuid=True), nullable=False),
    Column("owner_principal_id", Uuid(as_uuid=True), nullable=False),
    Column("subject", Text, nullable=False),
    Column("subject_key", Text, nullable=False),
    Column("predicate", Text, nullable=False),
    Column("object", Text, nullable=False),
    Column("object_key", Text, nullable=False),
    Column("evidence", Text, nullable=False),
    Column("evidence_start", Integer, nullable=True),
    Column("evidence_end", Integer, nullable=True),
    Column("verification_outcome", String(32), nullable=False, server_default="unassessed"),
    Column("verification_method", String(128), nullable=True),
    Column("verification_score", Float, nullable=True),
    Column("valid_from", DateTime(timezone=True), nullable=True),
    Column("valid_to", DateTime(timezone=True), nullable=True),
    Column("temporal_origin", String(32), nullable=True),
    Column(
        "search_vector",
        TSVECTOR(),
        Computed(
            "(setweight(to_tsvector('simple'::regconfig, subject || ' ' || predicate || ' ' || object), 'A') || setweight(to_tsvector('simple'::regconfig, evidence), 'B') || setweight(to_tsvector('simple'::regconfig, coalesce(temporal_context, '')), 'C'))",
            persisted=True,
        ),
        nullable=False,
    ),
    Column(
        "search_text",
        Text,
        Computed(
            "subject || ' ' || predicate || ' ' || object || ' ' || evidence || ' ' || coalesce(temporal_context, '')",
            persisted=True,
        ),
        nullable=False,
    ),
    Column("model_confidence", Float, nullable=False),
    Column("temporal_context", Text, nullable=True),
    Column("discovered_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("length(btrim(subject)) > 0", name="subject_nonempty"),
    CheckConstraint("length(btrim(predicate)) > 0", name="predicate_nonempty"),
    CheckConstraint("length(btrim(object)) > 0", name="object_nonempty"),
    CheckConstraint("length(btrim(evidence)) > 0", name="evidence_nonempty"),
    CheckConstraint(
        "model_confidence >= 0 AND model_confidence <= 1",
        name="model_confidence_unit_interval",
    ),
    CheckConstraint(
        "(evidence_start IS NULL AND evidence_end IS NULL) OR (evidence_start >= 0 AND evidence_end > evidence_start AND evidence_end - evidence_start = length(evidence))",
        name="evidence_span_valid",
    ),
    CheckConstraint(
        "verification_outcome IN ('unassessed','supported','partial','ambiguous','contradicted','unsupported','insufficient')",
        name="verification_outcome_valid",
    ),
    CheckConstraint(
        "verification_score IS NULL OR (verification_score >= 0 AND verification_score <= 1)",
        name="verification_score_unit_interval",
    ),
    CheckConstraint(
        "valid_from IS NULL OR valid_to IS NULL OR valid_to >= valid_from",
        name="valid_interval_ordered",
    ),
    CheckConstraint(
        "temporal_origin IS NULL OR temporal_origin IN ('source_explicit','model_inferred','curator_supplied')",
        name="temporal_origin_valid",
    ),
    UniqueConstraint(
        "id", "tenant_id", "owner_principal_id", name="uq_relationship_assertions_scope"
    ),
    ForeignKeyConstraint(
        ["discovery_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.relationship_discoveries.id",
            f"{APPLICATION_SCHEMA}.relationship_discoveries.tenant_id",
            f"{APPLICATION_SCHEMA}.relationship_discoveries.owner_principal_id",
        ],
        name="fk_relationship_assertions_discovery_scope_discoveries",
        ondelete="RESTRICT",
    ),
    schema=APPLICATION_SCHEMA,
)
Index(
    "ix_relationship_assertions_owner_subject",
    relationship_assertions.c.tenant_id,
    relationship_assertions.c.owner_principal_id,
    relationship_assertions.c.subject_key,
)
Index(
    "ix_relationship_assertions_owner_object",
    relationship_assertions.c.tenant_id,
    relationship_assertions.c.owner_principal_id,
    relationship_assertions.c.object_key,
)
Index(
    "ix_relationship_assertions_search_text_trgm",
    relationship_assertions.c.search_text,
    postgresql_using="gin",
    postgresql_ops={"search_text": "gin_trgm_ops"},
)
Index(
    "ix_relationship_assertions_search_vector",
    relationship_assertions.c.search_vector,
    postgresql_using="gin",
)
Index(
    "ix_relationship_assertions_owner_recent",
    relationship_assertions.c.tenant_id,
    relationship_assertions.c.owner_principal_id,
    relationship_assertions.c.discovered_at,
    relationship_assertions.c.id,
)
Index(
    "ix_relationship_discoveries_owner_source",
    relationship_discoveries.c.tenant_id,
    relationship_discoveries.c.owner_principal_id,
    relationship_discoveries.c.source_system,
    relationship_discoveries.c.source_id,
)

relationship_cross_source_links = Table(
    "relationship_cross_source_links",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("tenant_id", Uuid(as_uuid=True), nullable=False),
    Column("owner_principal_id", Uuid(as_uuid=True), nullable=False),
    Column("left_assertion_id", Uuid(as_uuid=True), nullable=False),
    Column("right_assertion_id", Uuid(as_uuid=True), nullable=False),
    Column("relationship", Text, nullable=False),
    Column("relationship_kind", String(128), nullable=True),
    Column("direction", String(16), nullable=False, server_default="directed"),
    Column("rationale", Text, nullable=True),
    Column("verification_outcome", String(32), nullable=False, server_default="unassessed"),
    Column("provenance", JSONB, nullable=True),
    Column("discovery_run_id", Uuid(as_uuid=True), nullable=True),
    Column("model_confidence", Float, nullable=False),
    Column("discovered_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("left_assertion_id <> right_assertion_id", name="distinct_assertions"),
    CheckConstraint("length(btrim(relationship)) > 0", name="relationship_nonempty"),
    CheckConstraint(
        "model_confidence >= 0 AND model_confidence <= 1",
        name="model_confidence_unit_interval",
    ),
    CheckConstraint("direction IN ('directed','undirected')", name="direction_valid"),
    CheckConstraint(
        "verification_outcome IN ('unassessed','supported','partial','ambiguous','contradicted','unsupported','insufficient')",
        name="verification_outcome_valid",
    ),
    ForeignKeyConstraint(
        ["left_assertion_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.relationship_assertions.id",
            f"{APPLICATION_SCHEMA}.relationship_assertions.tenant_id",
            f"{APPLICATION_SCHEMA}.relationship_assertions.owner_principal_id",
        ],
        name="fk_relationship_cross_source_links_left_assertion_scope",
        ondelete="RESTRICT",
    ),
    ForeignKeyConstraint(
        ["right_assertion_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.relationship_assertions.id",
            f"{APPLICATION_SCHEMA}.relationship_assertions.tenant_id",
            f"{APPLICATION_SCHEMA}.relationship_assertions.owner_principal_id",
        ],
        name="fk_relationship_cross_source_links_right_assertion_scope",
        ondelete="RESTRICT",
    ),
    ForeignKeyConstraint(
        ["tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.tenant_memberships.tenant_id",
            f"{APPLICATION_SCHEMA}.tenant_memberships.principal_id",
        ],
        name="fk_relationship_cross_source_links_tenant_owner_membership",
        ondelete="RESTRICT",
    ),
    ForeignKeyConstraint(
        ["discovery_run_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.relationship_discovery_runs.id",
            f"{APPLICATION_SCHEMA}.relationship_discovery_runs.tenant_id",
            f"{APPLICATION_SCHEMA}.relationship_discovery_runs.owner_principal_id",
        ],
        name="fk_relationship_cross_source_links_discovery_run_scope",
        ondelete="RESTRICT",
    ),
    schema=APPLICATION_SCHEMA,
)
Index(
    "ix_relationship_cross_source_links_owner_left",
    relationship_cross_source_links.c.tenant_id,
    relationship_cross_source_links.c.owner_principal_id,
    relationship_cross_source_links.c.left_assertion_id,
)
Index(
    "ix_relationship_cross_source_links_owner_right",
    relationship_cross_source_links.c.tenant_id,
    relationship_cross_source_links.c.owner_principal_id,
    relationship_cross_source_links.c.right_assertion_id,
)
