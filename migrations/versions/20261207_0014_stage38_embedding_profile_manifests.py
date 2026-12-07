"""Bind Stage 38 profile IDs to immutable compatibility manifests.

Revision ID: 38c000000000
Revises: 38b000000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "38c000000000"
down_revision: str | None = "38b000000000"
branch_labels: str | None = None
depends_on: str | None = None
SCHEMA = "waxprep"
TABLE = "embedding_profiles"
VECTORS = "semantic_embeddings"


def upgrade() -> None:
    """Persist an immutable profile ID mapping and reject incompatible vector rows."""
    op.add_column(
        VECTORS,
        sa.Column("compatibility_fingerprint", sa.String(64), nullable=True),
        schema=SCHEMA,
    )
    op.create_table(
        TABLE,
        sa.Column("profile_id", sa.String(128), primary_key=True),
        sa.Column("compatibility_fingerprint", sa.String(64), nullable=False),
        sa.Column("provider", sa.String(128), nullable=False),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("model_version", sa.String(128), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("max_input_characters", sa.Integer(), nullable=False),
        sa.Column("chunk_overlap_characters", sa.Integer(), nullable=False),
        sa.Column("query_prefix_digest", sa.String(64), nullable=False),
        sa.Column("passage_prefix_digest", sa.String(64), nullable=False),
        sa.Column("output_dimensions_parameter", sa.Boolean(), nullable=False),
        sa.CheckConstraint("dimensions > 0", name="ck_embedding_profiles_dimensions_positive"),
        sa.CheckConstraint(
            "max_input_characters > 0 AND chunk_overlap_characters >= 0 "
            "AND chunk_overlap_characters < max_input_characters",
            name="ck_embedding_profiles_chunk_bounds",
        ),
        sa.CheckConstraint(
            "compatibility_fingerprint ~ '^[0-9a-f]{64}$' "
            "AND query_prefix_digest ~ '^[0-9a-f]{64}$' "
            "AND passage_prefix_digest ~ '^[0-9a-f]{64}$'",
            name="ck_embedding_profiles_digest_format",
        ),
        schema=SCHEMA,
    )
    # Existing vectors came from a profile that did not persist its complete
    # compatibility manifest (notably the query/passage instructions). Reserve
    # their IDs with a sentinel so they cannot be silently adopted or mixed.
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM {SCHEMA}.semantic_embeddings
                GROUP BY profile_id
                HAVING count(DISTINCT (provider, model, model_version, dimensions)) > 1
            ) THEN
                RAISE EXCEPTION 'Stage 38 profile ID already mixes incompatible vector metadata';
            END IF;
        END $$
        """
    )
    op.execute(
        f"""
        INSERT INTO {SCHEMA}.{TABLE} (
            profile_id, compatibility_fingerprint, provider, model, model_version,
            dimensions, max_input_characters, chunk_overlap_characters,
            query_prefix_digest, passage_prefix_digest, output_dimensions_parameter
        )
        SELECT profile_id, repeat('0', 64), min(provider), min(model), min(model_version),
               min(dimensions), 8000, 200, repeat('0', 64), repeat('0', 64), false
        FROM {SCHEMA}.semantic_embeddings
        GROUP BY profile_id
        """
    )
    op.execute(
        f"""
        UPDATE {SCHEMA}.{VECTORS} AS vector
           SET compatibility_fingerprint = manifest.compatibility_fingerprint
          FROM {SCHEMA}.{TABLE} AS manifest
         WHERE manifest.profile_id = vector.profile_id
        """
    )
    op.alter_column(
        VECTORS,
        "compatibility_fingerprint",
        existing_type=sa.String(64),
        nullable=False,
        schema=SCHEMA,
    )
    op.create_check_constraint(
        "ck_semantic_embeddings_profile_fingerprint",
        VECTORS,
        "compatibility_fingerprint ~ '^[0-9a-f]{64}$'",
        schema=SCHEMA,
    )
    op.execute(
        f"""
        CREATE FUNCTION {SCHEMA}.waxprep_validate_embedding_profile_vector()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE manifest {SCHEMA}.{TABLE}%ROWTYPE;
        BEGIN
            SELECT * INTO manifest FROM {SCHEMA}.{TABLE}
             WHERE profile_id = NEW.profile_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'embedding profile ID has no registered manifest';
            END IF;
            IF manifest.compatibility_fingerprint = repeat('0', 64)
               OR manifest.provider <> NEW.provider
               OR manifest.model <> NEW.model
               OR manifest.model_version <> NEW.model_version
               OR manifest.dimensions <> NEW.dimensions
               OR manifest.compatibility_fingerprint <> NEW.compatibility_fingerprint THEN
                RAISE EXCEPTION 'embedding vector metadata is incompatible with its immutable profile';
            END IF;
            RETURN NEW;
        END $$
        """
    )
    op.execute(
        f"CREATE TRIGGER trg_semantic_embeddings_profile_guard "
        f"BEFORE INSERT OR UPDATE ON {SCHEMA}.semantic_embeddings "
        f"FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.waxprep_validate_embedding_profile_vector()"
    )
    op.execute(
        f"""
        CREATE FUNCTION {SCHEMA}.waxprep_reject_embedding_profile_mutation()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'embedding profile manifests are immutable; create a new profile ID';
        END $$
        """
    )
    op.execute(
        f"CREATE TRIGGER trg_embedding_profiles_immutable "
        f"BEFORE UPDATE OR DELETE ON {SCHEMA}.{TABLE} "
        f"FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.waxprep_reject_embedding_profile_mutation()"
    )


def downgrade() -> None:
    """Remove profile guards and manifest storage; vector data remains untouched."""
    op.execute(f"DROP TRIGGER IF EXISTS trg_embedding_profiles_immutable ON {SCHEMA}.{TABLE}")
    op.execute(
        f"DROP TRIGGER IF EXISTS trg_semantic_embeddings_profile_guard "
        f"ON {SCHEMA}.semantic_embeddings"
    )
    op.execute(f"DROP FUNCTION IF EXISTS {SCHEMA}.waxprep_reject_embedding_profile_mutation()")
    op.execute(f"DROP FUNCTION IF EXISTS {SCHEMA}.waxprep_validate_embedding_profile_vector()")
    op.drop_constraint(
        "ck_semantic_embeddings_profile_fingerprint",
        VECTORS,
        type_="check",
        schema=SCHEMA,
    )
    op.drop_table(TABLE, schema=SCHEMA)
    op.drop_column(VECTORS, "compatibility_fingerprint", schema=SCHEMA)
