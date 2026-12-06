"""Add versioned provenance, durable Stage 33B runs, event inbox/outbox, and entity candidates.

Revision ID: 33d000000000
Revises: 37a000000000
Create Date: 2026-12-06
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "33d000000000"
down_revision: str | None = "37a000000000"
branch_labels: str | None = None
depends_on: str | None = None
SCHEMA = "waxprep"
_SCOPE = ["tenant_id", "owner_principal_id"]
_SCOPE_REF = ["waxprep.tenant_memberships.tenant_id", "waxprep.tenant_memberships.principal_id"]

_TABLES = (
    "relationship_discovery_runs",
    "relationship_discovery_run_batches",
    "relationship_discovery_outbox",
    "relationship_entity_match_candidates",
    "relationship_entity_mentions",
)

_CREATE_POLICIES = """
CREATE POLICY relationship_discovery_runs_owner_select ON waxprep.relationship_discovery_runs
FOR SELECT USING (
 tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
 AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
CREATE POLICY relationship_discovery_runs_owner_insert ON waxprep.relationship_discovery_runs
FOR INSERT WITH CHECK (
 tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
 AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
CREATE POLICY relationship_discovery_runs_owner_update ON waxprep.relationship_discovery_runs
FOR UPDATE USING (
 tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
 AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
) WITH CHECK (
 tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
 AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
CREATE POLICY relationship_discovery_run_batches_owner_select ON waxprep.relationship_discovery_run_batches
FOR SELECT USING (
 tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
 AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
CREATE POLICY relationship_discovery_run_batches_owner_insert ON waxprep.relationship_discovery_run_batches
FOR INSERT WITH CHECK (
 tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
 AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
CREATE POLICY relationship_discovery_outbox_owner_select ON waxprep.relationship_discovery_outbox
FOR SELECT USING (
 tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
 AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
CREATE POLICY relationship_discovery_outbox_owner_insert ON waxprep.relationship_discovery_outbox
FOR INSERT WITH CHECK (
 tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
 AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
CREATE POLICY relationship_discovery_outbox_owner_update ON waxprep.relationship_discovery_outbox
FOR UPDATE USING (
 tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
 AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
) WITH CHECK (
 tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
 AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
CREATE POLICY relationship_entity_mentions_owner_select ON waxprep.relationship_entity_mentions
FOR SELECT USING (
 tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
 AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
CREATE POLICY relationship_entity_mentions_owner_insert ON waxprep.relationship_entity_mentions
FOR INSERT WITH CHECK (
 tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
 AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
CREATE POLICY relationship_entity_match_candidates_owner_select ON waxprep.relationship_entity_match_candidates
FOR SELECT USING (
 tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
 AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
CREATE POLICY relationship_entity_match_candidates_owner_insert ON waxprep.relationship_entity_match_candidates
FOR INSERT WITH CHECK (
 tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid
 AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
"""

_DROP_POLICIES = """
DROP POLICY IF EXISTS relationship_entity_match_candidates_owner_insert ON waxprep.relationship_entity_match_candidates;
DROP POLICY IF EXISTS relationship_entity_match_candidates_owner_select ON waxprep.relationship_entity_match_candidates;
DROP POLICY IF EXISTS relationship_entity_mentions_owner_insert ON waxprep.relationship_entity_mentions;
DROP POLICY IF EXISTS relationship_entity_mentions_owner_select ON waxprep.relationship_entity_mentions;
DROP POLICY IF EXISTS relationship_discovery_outbox_owner_update ON waxprep.relationship_discovery_outbox;
DROP POLICY IF EXISTS relationship_discovery_outbox_owner_insert ON waxprep.relationship_discovery_outbox;
DROP POLICY IF EXISTS relationship_discovery_outbox_owner_select ON waxprep.relationship_discovery_outbox;
DROP POLICY IF EXISTS relationship_discovery_run_batches_owner_insert ON waxprep.relationship_discovery_run_batches;
DROP POLICY IF EXISTS relationship_discovery_run_batches_owner_select ON waxprep.relationship_discovery_run_batches;
DROP POLICY IF EXISTS relationship_discovery_runs_owner_update ON waxprep.relationship_discovery_runs;
DROP POLICY IF EXISTS relationship_discovery_runs_owner_insert ON waxprep.relationship_discovery_runs;
DROP POLICY IF EXISTS relationship_discovery_runs_owner_select ON waxprep.relationship_discovery_runs;
"""


def _apply_policies(sql: str) -> None:
    for statement in sql.split(";"):
        if statement.strip():
            op.execute(statement)


def upgrade() -> None:
    """Add Stage 33B-only state while retaining existing consumer tables and RLS."""
    op.add_column(
        "relationship_discoveries", sa.Column("source_revision_id", sa.String(256)), schema=SCHEMA
    )
    op.add_column(
        "relationship_discoveries", sa.Column("source_content_digest", sa.String(64)), schema=SCHEMA
    )
    op.add_column(
        "relationship_discoveries", sa.Column("source_type", sa.String(256)), schema=SCHEMA
    )
    for name in ("source_occurred_at", "source_created_at", "source_modified_at"):
        op.add_column(
            "relationship_discoveries", sa.Column(name, sa.DateTime(timezone=True)), schema=SCHEMA
        )
    for name in (
        "pipeline_version",
        "prompt_version",
        "extraction_schema_version",
        "model_provider",
        "model_profile",
        "model_version",
    ):
        op.add_column("relationship_discoveries", sa.Column(name, sa.String(256)), schema=SCHEMA)
    op.add_column(
        "relationship_discoveries", sa.Column("prompt_digest", sa.String(64)), schema=SCHEMA
    )
    op.add_column(
        "relationship_discoveries",
        sa.Column("correlation_id", sa.Uuid(as_uuid=True)),
        schema=SCHEMA,
    )
    op.add_column(
        "relationship_discoveries",
        sa.Column("comparison_exhausted", sa.Boolean(), nullable=False, server_default=sa.true()),
        schema=SCHEMA,
    )
    op.add_column(
        "relationship_discoveries",
        sa.Column("discovery_run_id", sa.Uuid(as_uuid=True)),
        schema=SCHEMA,
    )

    op.add_column(
        "relationship_assertions", sa.Column("evidence_start", sa.Integer()), schema=SCHEMA
    )
    op.add_column("relationship_assertions", sa.Column("evidence_end", sa.Integer()), schema=SCHEMA)
    op.add_column(
        "relationship_assertions",
        sa.Column(
            "verification_outcome", sa.String(32), nullable=False, server_default="unassessed"
        ),
        schema=SCHEMA,
    )
    op.add_column(
        "relationship_assertions", sa.Column("verification_method", sa.String(128)), schema=SCHEMA
    )
    op.add_column(
        "relationship_assertions", sa.Column("verification_score", sa.Float()), schema=SCHEMA
    )
    op.add_column(
        "relationship_assertions",
        sa.Column("valid_from", sa.DateTime(timezone=True)),
        schema=SCHEMA,
    )
    op.add_column(
        "relationship_assertions", sa.Column("valid_to", sa.DateTime(timezone=True)), schema=SCHEMA
    )
    op.add_column(
        "relationship_assertions", sa.Column("temporal_origin", sa.String(32)), schema=SCHEMA
    )
    op.create_check_constraint(
        op.f("ck_relationship_assertions_evidence_span_valid"),
        "relationship_assertions",
        "(evidence_start IS NULL AND evidence_end IS NULL) OR (evidence_start >= 0 AND evidence_end > evidence_start AND evidence_end - evidence_start = length(evidence))",
        schema=SCHEMA,
    )
    op.create_check_constraint(
        op.f("ck_relationship_assertions_verification_outcome_valid"),
        "relationship_assertions",
        "verification_outcome IN ('unassessed','supported','partial','ambiguous','contradicted','unsupported','insufficient')",
        schema=SCHEMA,
    )
    op.create_check_constraint(
        op.f("ck_relationship_assertions_verification_score_unit_interval"),
        "relationship_assertions",
        "verification_score IS NULL OR (verification_score >= 0 AND verification_score <= 1)",
        schema=SCHEMA,
    )
    op.create_check_constraint(
        op.f("ck_relationship_assertions_valid_interval_ordered"),
        "relationship_assertions",
        "valid_from IS NULL OR valid_to IS NULL OR valid_to >= valid_from",
        schema=SCHEMA,
    )
    op.create_check_constraint(
        op.f("ck_relationship_assertions_temporal_origin_valid"),
        "relationship_assertions",
        "temporal_origin IS NULL OR temporal_origin IN ('source_explicit','model_inferred','curator_supplied')",
        schema=SCHEMA,
    )
    op.create_check_constraint(
        op.f("ck_relationship_discoveries_source_digest_sha256"),
        "relationship_discoveries",
        "source_content_digest IS NULL OR source_content_digest ~ '^[0-9a-f]{64}$'",
        schema=SCHEMA,
    )

    op.add_column(
        "relationship_cross_source_links",
        sa.Column("relationship_kind", sa.String(128)),
        schema=SCHEMA,
    )
    op.add_column(
        "relationship_cross_source_links",
        sa.Column("direction", sa.String(16), nullable=False, server_default="directed"),
        schema=SCHEMA,
    )
    op.add_column(
        "relationship_cross_source_links", sa.Column("rationale", sa.Text()), schema=SCHEMA
    )
    op.add_column(
        "relationship_cross_source_links",
        sa.Column(
            "verification_outcome", sa.String(32), nullable=False, server_default="unassessed"
        ),
        schema=SCHEMA,
    )
    op.add_column(
        "relationship_cross_source_links",
        sa.Column("provenance", postgresql.JSONB()),
        schema=SCHEMA,
    )
    op.add_column(
        "relationship_cross_source_links",
        sa.Column("discovery_run_id", sa.Uuid(as_uuid=True)),
        schema=SCHEMA,
    )
    op.create_check_constraint(
        op.f("ck_relationship_cross_source_links_direction_valid"),
        "relationship_cross_source_links",
        "direction IN ('directed','undirected')",
        schema=SCHEMA,
    )
    op.create_check_constraint(
        op.f("ck_relationship_cross_source_links_verification_outcome_valid"),
        "relationship_cross_source_links",
        "verification_outcome IN ('unassessed','supported','partial','ambiguous','contradicted','unsupported','insufficient')",
        schema=SCHEMA,
    )

    op.create_table(
        "relationship_discovery_runs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("source_system", sa.String(128), nullable=False),
        sa.Column("source_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("source_locator", sa.Text()),
        sa.Column("source_revision_id", sa.String(256), nullable=False),
        sa.Column("source_content_digest", sa.String(64), nullable=False),
        sa.Column("source_type", sa.String(256), nullable=False),
        sa.Column("source_occurred_at", sa.DateTime(timezone=True)),
        sa.Column("source_created_at", sa.DateTime(timezone=True)),
        sa.Column("source_modified_at", sa.DateTime(timezone=True)),
        sa.Column("idempotency_key", sa.String(256), nullable=False),
        sa.Column("pipeline_version", sa.String(256), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column(
            "checkpoint", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column(
            "staged_candidates",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("provenance", postgresql.JSONB()),
        sa.Column("comparison_pages", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("compared_candidates", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("staged_links", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
        sa.Column("lease_token", sa.Uuid(as_uuid=True)),
        sa.Column("error_code", sa.String(128)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "length(btrim(source_system)) > 0",
            name=op.f("ck_relationship_discovery_runs_source_system_nonempty"),
        ),
        sa.CheckConstraint(
            "length(btrim(source_revision_id)) > 0",
            name=op.f("ck_relationship_discovery_runs_source_revision_nonempty"),
        ),
        sa.CheckConstraint(
            "source_content_digest ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_relationship_discovery_runs_source_digest_sha256"),
        ),
        sa.CheckConstraint(
            "length(btrim(source_type)) > 0",
            name=op.f("ck_relationship_discovery_runs_source_type_nonempty"),
        ),
        sa.CheckConstraint(
            "length(btrim(idempotency_key)) > 0",
            name=op.f("ck_relationship_discovery_runs_idempotency_key_nonempty"),
        ),
        sa.CheckConstraint(
            "length(btrim(pipeline_version)) > 0",
            name=op.f("ck_relationship_discovery_runs_pipeline_version_nonempty"),
        ),
        sa.CheckConstraint(
            "status IN ('queued','extracting','comparing','partial','ready_to_publish','published','failed','cancelled')",
            name=op.f("ck_relationship_discovery_runs_status_valid"),
        ),
        sa.CheckConstraint(
            "comparison_pages >= 0 AND compared_candidates >= 0 AND staged_links >= 0",
            name=op.f("ck_relationship_discovery_runs_counters_nonnegative"),
        ),
        sa.ForeignKeyConstraint(
            _SCOPE, _SCOPE_REF, name="fk_relationship_discovery_runs_scope", ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_relationship_discovery_runs"),
        sa.UniqueConstraint(
            "id", "tenant_id", "owner_principal_id", name="uq_relationship_discovery_runs_scope"
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "owner_principal_id",
            "idempotency_key",
            name="uq_relationship_discovery_run_idempotency",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_relationship_discovery_runs_claim",
        "relationship_discovery_runs",
        ["status", "lease_expires_at", "created_at"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_relationship_discovery_runs_source_revision",
        "relationship_discovery_runs",
        ["tenant_id", "owner_principal_id", "source_system", "source_id", "source_revision_id"],
        schema=SCHEMA,
    )
    for name, table in (
        ("relationship_discoveries", "relationship_discoveries"),
        ("relationship_cross_source_links", "relationship_cross_source_links"),
    ):
        op.create_foreign_key(
            f"fk_{name}_discovery_run_scope",
            table,
            "relationship_discovery_runs",
            ["discovery_run_id", "tenant_id", "owner_principal_id"],
            ["id", "tenant_id", "owner_principal_id"],
            source_schema=SCHEMA,
            referent_schema=SCHEMA,
            ondelete="RESTRICT",
        )

    op.create_table(
        "relationship_discovery_run_batches",
        sa.Column("run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("batch_index", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("input_cursor", sa.String(16384)),
        sa.Column("output_cursor", sa.String(16384)),
        sa.Column("input_assertion_ids", postgresql.JSONB(), nullable=False),
        sa.Column("links", postgresql.JSONB(), nullable=False),
        sa.Column("complete", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "batch_index >= 0",
            name=op.f("ck_relationship_discovery_run_batches_batch_index_nonnegative"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id", *_SCOPE],
            [
                "waxprep.relationship_discovery_runs.id",
                "waxprep.relationship_discovery_runs.tenant_id",
                "waxprep.relationship_discovery_runs.owner_principal_id",
            ],
            name="fk_relationship_discovery_run_batches_run_scope",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "run_id", "batch_index", name="pk_relationship_discovery_run_batches"
        ),
        schema=SCHEMA,
    )

    op.create_table(
        "relationship_discovery_outbox",
        sa.Column("event_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("source_system", sa.String(128), nullable=False),
        sa.Column("source_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("source_locator", sa.Text()),
        sa.Column("source_revision_id", sa.String(256), nullable=False),
        sa.Column("source_content_digest", sa.String(64), nullable=False),
        sa.Column("source_type", sa.String(256), nullable=False),
        sa.Column("source_occurred_at", sa.DateTime(timezone=True)),
        sa.Column("source_created_at", sa.DateTime(timezone=True)),
        sa.Column("source_modified_at", sa.DateTime(timezone=True)),
        sa.Column("idempotency_key", sa.String(256), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "available_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
        sa.Column("run_id", sa.Uuid(as_uuid=True)),
        sa.Column("job_id", sa.String(256)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "status IN ('pending','leased','enqueued','failed')",
            name=op.f("ck_relationship_discovery_outbox_status_valid"),
        ),
        sa.CheckConstraint(
            "attempts >= 0", name=op.f("ck_relationship_discovery_outbox_attempts_nonnegative")
        ),
        sa.CheckConstraint(
            "source_content_digest ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_relationship_discovery_outbox_source_digest_sha256"),
        ),
        sa.ForeignKeyConstraint(
            _SCOPE, _SCOPE_REF, name="fk_relationship_discovery_outbox_scope", ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("event_id", name="pk_relationship_discovery_outbox"),
        sa.UniqueConstraint(
            "tenant_id",
            "owner_principal_id",
            "idempotency_key",
            name="uq_relationship_discovery_outbox_idempotency",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_relationship_discovery_outbox_pending",
        "relationship_discovery_outbox",
        ["status", "available_at", "lease_expires_at"],
        schema=SCHEMA,
    )

    op.create_table(
        "relationship_entity_mentions",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("assertion_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("source_revision_id", sa.String(256), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("start_offset", sa.Integer(), nullable=False),
        sa.Column("end_offset", sa.Integer(), nullable=False),
        sa.Column("mention_kind", sa.String(256), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "length(btrim(text)) > 0", name=op.f("ck_relationship_entity_mentions_text_nonempty")
        ),
        sa.CheckConstraint(
            "start_offset >= 0 AND end_offset > start_offset",
            name=op.f("ck_relationship_entity_mentions_offsets_valid"),
        ),
        sa.CheckConstraint(
            "end_offset - start_offset = length(text)",
            name=op.f("ck_relationship_entity_mentions_offset_length_matches"),
        ),
        sa.ForeignKeyConstraint(
            ["assertion_id", *_SCOPE],
            [
                "waxprep.relationship_assertions.id",
                "waxprep.relationship_assertions.tenant_id",
                "waxprep.relationship_assertions.owner_principal_id",
            ],
            name="fk_relationship_entity_mentions_assertion_scope",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_relationship_entity_mentions"),
        sa.UniqueConstraint(
            "id", "tenant_id", "owner_principal_id", name="uq_relationship_entity_mentions_scope"
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_relationship_entity_mentions_assertion",
        "relationship_entity_mentions",
        ["tenant_id", "owner_principal_id", "assertion_id"],
        schema=SCHEMA,
    )

    op.create_table(
        "relationship_entity_match_candidates",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("left_mention_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("right_mention_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("signals", postgresql.JSONB(), nullable=False),
        sa.Column("uncalibrated_score", sa.Float()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "left_mention_id <> right_mention_id",
            name=op.f("ck_relationship_entity_match_candidates_distinct_mentions"),
        ),
        sa.CheckConstraint(
            "length(btrim(rationale)) > 0",
            name=op.f("ck_relationship_entity_match_candidates_rationale_nonempty"),
        ),
        sa.CheckConstraint(
            "uncalibrated_score IS NULL OR (uncalibrated_score >= 0 AND uncalibrated_score <= 1)",
            name=op.f("ck_relationship_entity_match_candidates_score_unit_interval"),
        ),
        sa.ForeignKeyConstraint(
            ["left_mention_id", *_SCOPE],
            [
                "waxprep.relationship_entity_mentions.id",
                "waxprep.relationship_entity_mentions.tenant_id",
                "waxprep.relationship_entity_mentions.owner_principal_id",
            ],
            name="fk_relationship_entity_match_candidates_left_scope",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["right_mention_id", *_SCOPE],
            [
                "waxprep.relationship_entity_mentions.id",
                "waxprep.relationship_entity_mentions.tenant_id",
                "waxprep.relationship_entity_mentions.owner_principal_id",
            ],
            name="fk_relationship_entity_match_candidates_right_scope",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_relationship_entity_match_candidates"),
        sa.UniqueConstraint(
            "tenant_id",
            "owner_principal_id",
            "left_mention_id",
            "right_mention_id",
            name="uq_relationship_entity_match_candidate_pair",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_relationship_entity_match_candidates_owner",
        "relationship_entity_match_candidates",
        ["tenant_id", "owner_principal_id", "created_at"],
        schema=SCHEMA,
    )

    for table in _TABLES:
        op.execute(f"ALTER TABLE waxprep.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE waxprep.{table} FORCE ROW LEVEL SECURITY")
    _apply_policies(_CREATE_POLICIES)


def downgrade() -> None:
    """Remove only Stage 33B additive state; preserve prior owned records."""
    _apply_policies(_DROP_POLICIES)
    op.drop_index(
        "ix_relationship_entity_match_candidates_owner",
        table_name="relationship_entity_match_candidates",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_relationship_entity_mentions_assertion",
        table_name="relationship_entity_mentions",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_relationship_discovery_outbox_pending",
        table_name="relationship_discovery_outbox",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_relationship_discovery_runs_source_revision",
        table_name="relationship_discovery_runs",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_relationship_discovery_runs_claim",
        table_name="relationship_discovery_runs",
        schema=SCHEMA,
    )
    for table in _TABLES:
        op.execute(f"ALTER TABLE waxprep.{table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE waxprep.{table} DISABLE ROW LEVEL SECURITY")
    for table in (
        "relationship_entity_match_candidates",
        "relationship_entity_mentions",
        "relationship_discovery_outbox",
        "relationship_discovery_run_batches",
    ):
        op.drop_table(table, schema=SCHEMA)
    op.drop_constraint(
        op.f("fk_relationship_cross_source_links_discovery_run_scope"),
        "relationship_cross_source_links",
        schema=SCHEMA,
        type_="foreignkey",
    )
    op.drop_constraint(
        op.f("fk_relationship_discoveries_discovery_run_scope"),
        "relationship_discoveries",
        schema=SCHEMA,
        type_="foreignkey",
    )
    op.drop_table("relationship_discovery_runs", schema=SCHEMA)
    op.drop_constraint(
        op.f("ck_relationship_cross_source_links_verification_outcome_valid"),
        "relationship_cross_source_links",
        schema=SCHEMA,
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_relationship_cross_source_links_direction_valid"),
        "relationship_cross_source_links",
        schema=SCHEMA,
        type_="check",
    )
    for name in (
        "ck_relationship_assertions_temporal_origin_valid",
        "ck_relationship_assertions_valid_interval_ordered",
        "ck_relationship_assertions_verification_score_unit_interval",
        "ck_relationship_assertions_verification_outcome_valid",
        "ck_relationship_assertions_evidence_span_valid",
        "ck_relationship_discoveries_source_digest_sha256",
    ):
        table = "relationship_discoveries" if "discoveries" in name else "relationship_assertions"
        op.drop_constraint(op.f(name), table, schema=SCHEMA, type_="check")
    for name in (
        "discovery_run_id",
        "provenance",
        "verification_outcome",
        "rationale",
        "direction",
        "relationship_kind",
    ):
        op.drop_column("relationship_cross_source_links", name, schema=SCHEMA)
    for name in (
        "temporal_origin",
        "valid_to",
        "valid_from",
        "verification_score",
        "verification_method",
        "verification_outcome",
        "evidence_end",
        "evidence_start",
    ):
        op.drop_column("relationship_assertions", name, schema=SCHEMA)
    for name in (
        "discovery_run_id",
        "comparison_exhausted",
        "correlation_id",
        "model_version",
        "model_profile",
        "model_provider",
        "extraction_schema_version",
        "prompt_digest",
        "prompt_version",
        "pipeline_version",
        "source_modified_at",
        "source_created_at",
        "source_occurred_at",
        "source_type",
        "source_content_digest",
        "source_revision_id",
    ):
        op.drop_column("relationship_discoveries", name, schema=SCHEMA)
