"""Immutable, global compatibility manifests for Stage 38 vector spaces."""

from __future__ import annotations

from sqlalchemy import Boolean, CheckConstraint, Column, Integer, String, Table

from waxprep.database.schema import APPLICATION_SCHEMA, metadata

embedding_profiles = Table(
    "embedding_profiles",
    metadata,
    Column("profile_id", String(128), primary_key=True),
    Column("compatibility_fingerprint", String(64), nullable=False),
    Column("provider", String(128), nullable=False),
    Column("model", String(128), nullable=False),
    Column("model_version", String(128), nullable=False),
    Column("dimensions", Integer, nullable=False),
    Column("max_input_characters", Integer, nullable=False),
    Column("chunk_overlap_characters", Integer, nullable=False),
    Column("query_prefix_digest", String(64), nullable=False),
    Column("passage_prefix_digest", String(64), nullable=False),
    Column("output_dimensions_parameter", Boolean, nullable=False),
    CheckConstraint("dimensions > 0", name="dimensions_positive"),
    CheckConstraint(
        "max_input_characters > 0 AND chunk_overlap_characters >= 0 "
        "AND chunk_overlap_characters < max_input_characters",
        name="chunk_bounds",
    ),
    CheckConstraint(
        "compatibility_fingerprint ~ '^[0-9a-f]{64}$' "
        "AND query_prefix_digest ~ '^[0-9a-f]{64}$' "
        "AND passage_prefix_digest ~ '^[0-9a-f]{64}$'",
        name="digest_format",
    ),
    schema=APPLICATION_SCHEMA,
)
