"""Require non-null, non-empty metadata for available Stage 27 objects.

Revision ID: 38e000000000
Revises: 38d000000000
"""

from __future__ import annotations

from alembic import op

revision: str = "38e000000000"
down_revision: str | None = "38d000000000"
branch_labels: str | None = None
depends_on: str | None = None
SCHEMA = "waxprep"
TABLE = "stored_objects"
CONSTRAINT = "ck_stored_objects_stored_object_available_fields_nonempty"


def upgrade() -> None:
    """Fail visibly on malformed existing rows, then enforce the row invariant."""
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM {SCHEMA}.{TABLE}
                 WHERE state = 'available'
                   AND (
                     size_bytes IS NULL
                     OR storage_generation IS NULL OR length(storage_generation) = 0
                     OR checksum_algorithm IS NULL OR length(checksum_algorithm) = 0
                     OR checksum_value IS NULL OR length(checksum_value) = 0
                   )
            ) THEN
                RAISE EXCEPTION 'stored_objects has malformed available rows; repair them before migration';
            END IF;
        END $$
        """
    )
    op.create_check_constraint(
        "stored_object_available_fields_nonempty",
        TABLE,
        "state <> 'available' OR (size_bytes IS NOT NULL "
        "AND storage_generation IS NOT NULL AND length(storage_generation) > 0 "
        "AND checksum_algorithm IS NOT NULL AND length(checksum_algorithm) > 0 "
        "AND checksum_value IS NOT NULL AND length(checksum_value) > 0)",
        schema=SCHEMA,
    )


def downgrade() -> None:
    """Drop only the additional validation constraint."""
    op.drop_constraint(op.f(CONSTRAINT), TABLE, type_="check", schema=SCHEMA)
