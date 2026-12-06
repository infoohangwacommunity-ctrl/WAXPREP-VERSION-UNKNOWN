"""Additive Stage 33B run, event, evidence, and entity-candidate metadata."""

from __future__ import annotations

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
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
from sqlalchemy.dialects.postgresql import JSONB

from waxprep.database.schema import APPLICATION_SCHEMA, metadata

_SCOPE_FK = (
    f"{APPLICATION_SCHEMA}.tenant_memberships.tenant_id",
    f"{APPLICATION_SCHEMA}.tenant_memberships.principal_id",
)

relationship_discovery_runs = Table(
    "relationship_discovery_runs",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("tenant_id", Uuid(as_uuid=True), nullable=False),
    Column("owner_principal_id", Uuid(as_uuid=True), nullable=False),
    Column("source_system", String(128), nullable=False),
    Column("source_id", Uuid(as_uuid=True), nullable=False),
    Column("source_locator", Text, nullable=True),
    Column("source_revision_id", String(256), nullable=False),
    Column("source_content_digest", String(64), nullable=False),
    Column("source_type", String(256), nullable=False),
    Column("source_occurred_at", DateTime(timezone=True), nullable=True),
    Column("source_created_at", DateTime(timezone=True), nullable=True),
    Column("source_modified_at", DateTime(timezone=True), nullable=True),
    Column("idempotency_key", String(256), nullable=False),
    Column("pipeline_version", String(256), nullable=False),
    Column("status", String(32), nullable=False),
    Column("checkpoint", JSONB, nullable=False, server_default="{}"),
    Column("staged_candidates", JSONB, nullable=False, server_default="[]"),
    Column("provenance", JSONB, nullable=True),
    Column("comparison_pages", Integer, nullable=False, server_default="0"),
    Column("compared_candidates", Integer, nullable=False, server_default="0"),
    Column("staged_links", Integer, nullable=False, server_default="0"),
    Column("lease_expires_at", DateTime(timezone=True), nullable=True),
    Column("lease_token", Uuid(as_uuid=True), nullable=True),
    Column("error_code", String(128), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("published_at", DateTime(timezone=True), nullable=True),
    CheckConstraint("length(btrim(source_system)) > 0", name="source_system_nonempty"),
    CheckConstraint("length(btrim(source_revision_id)) > 0", name="source_revision_nonempty"),
    CheckConstraint("source_content_digest ~ '^[0-9a-f]{64}$'", name="source_digest_sha256"),
    CheckConstraint("length(btrim(source_type)) > 0", name="source_type_nonempty"),
    CheckConstraint("length(btrim(idempotency_key)) > 0", name="idempotency_key_nonempty"),
    CheckConstraint("length(btrim(pipeline_version)) > 0", name="pipeline_version_nonempty"),
    CheckConstraint(
        "status IN ('queued','extracting','comparing','partial','ready_to_publish','published','failed','cancelled')",
        name="status_valid",
    ),
    CheckConstraint(
        "comparison_pages >= 0 AND compared_candidates >= 0 AND staged_links >= 0",
        name="counters_nonnegative",
    ),
    ForeignKeyConstraint(["tenant_id", "owner_principal_id"], _SCOPE_FK, ondelete="RESTRICT"),
    UniqueConstraint(
        "tenant_id",
        "owner_principal_id",
        "idempotency_key",
        name="uq_relationship_discovery_run_idempotency",
    ),
    UniqueConstraint(
        "id", "tenant_id", "owner_principal_id", name="uq_relationship_discovery_runs_scope"
    ),
    schema=APPLICATION_SCHEMA,
)
Index(
    "ix_relationship_discovery_runs_claim",
    relationship_discovery_runs.c.status,
    relationship_discovery_runs.c.lease_expires_at,
    relationship_discovery_runs.c.created_at,
)
Index(
    "ix_relationship_discovery_runs_source_revision",
    relationship_discovery_runs.c.tenant_id,
    relationship_discovery_runs.c.owner_principal_id,
    relationship_discovery_runs.c.source_system,
    relationship_discovery_runs.c.source_id,
    relationship_discovery_runs.c.source_revision_id,
)

relationship_discovery_run_batches = Table(
    "relationship_discovery_run_batches",
    metadata,
    Column("run_id", Uuid(as_uuid=True), primary_key=True),
    Column("batch_index", Integer, primary_key=True),
    Column("tenant_id", Uuid(as_uuid=True), nullable=False),
    Column("owner_principal_id", Uuid(as_uuid=True), nullable=False),
    Column("input_cursor", String(16_384), nullable=True),
    Column("output_cursor", String(16_384), nullable=True),
    Column("input_assertion_ids", JSONB, nullable=False),
    Column("links", JSONB, nullable=False),
    Column("complete", Boolean, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("batch_index >= 0", name="batch_index_nonnegative"),
    ForeignKeyConstraint(
        ["run_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.relationship_discovery_runs.id",
            f"{APPLICATION_SCHEMA}.relationship_discovery_runs.tenant_id",
            f"{APPLICATION_SCHEMA}.relationship_discovery_runs.owner_principal_id",
        ],
        ondelete="RESTRICT",
    ),
    schema=APPLICATION_SCHEMA,
)

relationship_discovery_outbox = Table(
    "relationship_discovery_outbox",
    metadata,
    Column("event_id", Uuid(as_uuid=True), primary_key=True),
    Column("tenant_id", Uuid(as_uuid=True), nullable=False),
    Column("owner_principal_id", Uuid(as_uuid=True), nullable=False),
    Column("source_system", String(128), nullable=False),
    Column("source_id", Uuid(as_uuid=True), nullable=False),
    Column("source_locator", Text, nullable=True),
    Column("source_revision_id", String(256), nullable=False),
    Column("source_content_digest", String(64), nullable=False),
    Column("source_type", String(256), nullable=False),
    Column("source_occurred_at", DateTime(timezone=True), nullable=True),
    Column("source_created_at", DateTime(timezone=True), nullable=True),
    Column("source_modified_at", DateTime(timezone=True), nullable=True),
    Column("idempotency_key", String(256), nullable=False),
    Column("status", String(24), nullable=False, server_default="pending"),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("available_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("lease_expires_at", DateTime(timezone=True), nullable=True),
    Column("run_id", Uuid(as_uuid=True), nullable=True),
    Column("job_id", String(256), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("status IN ('pending','leased','enqueued','failed')", name="status_valid"),
    CheckConstraint("attempts >= 0", name="attempts_nonnegative"),
    CheckConstraint("source_content_digest ~ '^[0-9a-f]{64}$'", name="source_digest_sha256"),
    ForeignKeyConstraint(["tenant_id", "owner_principal_id"], _SCOPE_FK, ondelete="RESTRICT"),
    UniqueConstraint(
        "tenant_id",
        "owner_principal_id",
        "idempotency_key",
        name="uq_relationship_discovery_outbox_idempotency",
    ),
    schema=APPLICATION_SCHEMA,
)
Index(
    "ix_relationship_discovery_outbox_pending",
    relationship_discovery_outbox.c.status,
    relationship_discovery_outbox.c.available_at,
    relationship_discovery_outbox.c.lease_expires_at,
)

relationship_entity_mentions = Table(
    "relationship_entity_mentions",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("assertion_id", Uuid(as_uuid=True), nullable=False),
    Column("tenant_id", Uuid(as_uuid=True), nullable=False),
    Column("owner_principal_id", Uuid(as_uuid=True), nullable=False),
    Column("source_revision_id", String(256), nullable=False),
    Column("text", Text, nullable=False),
    Column("start_offset", Integer, nullable=False),
    Column("end_offset", Integer, nullable=False),
    Column("mention_kind", String(256), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("length(btrim(text)) > 0", name="text_nonempty"),
    CheckConstraint("start_offset >= 0 AND end_offset > start_offset", name="offsets_valid"),
    CheckConstraint("end_offset - start_offset = length(text)", name="offset_length_matches"),
    ForeignKeyConstraint(
        ["assertion_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.relationship_assertions.id",
            f"{APPLICATION_SCHEMA}.relationship_assertions.tenant_id",
            f"{APPLICATION_SCHEMA}.relationship_assertions.owner_principal_id",
        ],
        ondelete="RESTRICT",
    ),
    UniqueConstraint(
        "id", "tenant_id", "owner_principal_id", name="uq_relationship_entity_mentions_scope"
    ),
    schema=APPLICATION_SCHEMA,
)
Index(
    "ix_relationship_entity_mentions_assertion",
    relationship_entity_mentions.c.tenant_id,
    relationship_entity_mentions.c.owner_principal_id,
    relationship_entity_mentions.c.assertion_id,
)

relationship_entity_match_candidates = Table(
    "relationship_entity_match_candidates",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("left_mention_id", Uuid(as_uuid=True), nullable=False),
    Column("right_mention_id", Uuid(as_uuid=True), nullable=False),
    Column("tenant_id", Uuid(as_uuid=True), nullable=False),
    Column("owner_principal_id", Uuid(as_uuid=True), nullable=False),
    Column("rationale", Text, nullable=False),
    Column("signals", JSONB, nullable=False),
    Column("uncalibrated_score", Float, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("left_mention_id <> right_mention_id", name="distinct_mentions"),
    CheckConstraint("length(btrim(rationale)) > 0", name="rationale_nonempty"),
    CheckConstraint(
        "uncalibrated_score IS NULL OR (uncalibrated_score >= 0 AND uncalibrated_score <= 1)",
        name="score_unit_interval",
    ),
    ForeignKeyConstraint(
        ["left_mention_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.relationship_entity_mentions.id",
            f"{APPLICATION_SCHEMA}.relationship_entity_mentions.tenant_id",
            f"{APPLICATION_SCHEMA}.relationship_entity_mentions.owner_principal_id",
        ],
        ondelete="RESTRICT",
    ),
    ForeignKeyConstraint(
        ["right_mention_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.relationship_entity_mentions.id",
            f"{APPLICATION_SCHEMA}.relationship_entity_mentions.tenant_id",
            f"{APPLICATION_SCHEMA}.relationship_entity_mentions.owner_principal_id",
        ],
        ondelete="RESTRICT",
    ),
    UniqueConstraint(
        "tenant_id",
        "owner_principal_id",
        "left_mention_id",
        "right_mention_id",
        name="uq_relationship_entity_match_candidate_pair",
    ),
    schema=APPLICATION_SCHEMA,
)
Index(
    "ix_relationship_entity_match_candidates_owner",
    relationship_entity_match_candidates.c.tenant_id,
    relationship_entity_match_candidates.c.owner_principal_id,
    relationship_entity_match_candidates.c.created_at,
)
