"""Tie Notebook vectors to their source revision for race-safe deletion.

Revision ID: 38d000000000
Revises: 38c000000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "38d000000000"
down_revision: str | None = "38c000000000"
branch_labels: str | None = None
depends_on: str | None = None
SCHEMA = "waxprep"


def upgrade() -> None:
    """Cascade vector deletion from Notebook revision deletion at the DB boundary."""
    op.create_unique_constraint(
        "uq_student_notebook_revisions_owner_scope",
        "student_notebook_revisions",
        ["id", "tenant_id", "owner_principal_id"],
        schema=SCHEMA,
    )
    op.add_column(
        "semantic_embeddings",
        sa.Column("notebook_revision_id", sa.Uuid(as_uuid=True), nullable=True),
        schema=SCHEMA,
    )
    # Existing Stage 38 vectors are Notebook-only. Remove malformed/orphaned
    # derived rows so migration can establish a real FK without retaining an
    # unresolvable representation; source revisions remain authoritative.
    op.execute(
        f"""
        DELETE FROM {SCHEMA}.semantic_embeddings AS vector
         WHERE vector.source_system = 'student_notebook_revision'
           AND (
             vector.source_revision_id !~* '^[0-9a-f]{{8}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{12}}$'
             OR NOT EXISTS (
                 SELECT 1
                   FROM {SCHEMA}.student_notebook_revisions AS revision
                  WHERE revision.id::text = lower(vector.source_revision_id)
                    AND revision.tenant_id = vector.tenant_id
                    AND revision.owner_principal_id = vector.owner_principal_id
             )
           )
        """
    )
    op.execute(
        f"""
        UPDATE {SCHEMA}.semantic_embeddings AS vector
           SET notebook_revision_id = revision.id
          FROM {SCHEMA}.student_notebook_revisions AS revision
         WHERE vector.source_system = 'student_notebook_revision'
           AND revision.id::text = lower(vector.source_revision_id)
           AND revision.tenant_id = vector.tenant_id
           AND revision.owner_principal_id = vector.owner_principal_id
        """
    )
    op.create_check_constraint(
        "ck_semantic_embeddings_notebook_revision_reference_consistent",
        "semantic_embeddings",
        "(source_system = 'student_notebook_revision' AND notebook_revision_id IS NOT NULL) "
        "OR (source_system <> 'student_notebook_revision' AND notebook_revision_id IS NULL)",
        schema=SCHEMA,
    )
    op.create_foreign_key(
        "fk_semantic_embeddings_notebook_revision_scope",
        "semantic_embeddings",
        "student_notebook_revisions",
        ["notebook_revision_id", "tenant_id", "owner_principal_id"],
        ["id", "tenant_id", "owner_principal_id"],
        source_schema=SCHEMA,
        referent_schema=SCHEMA,
        ondelete="CASCADE",
    )


def downgrade() -> None:
    """Remove the typed lifecycle relation without deleting vector rows."""
    op.drop_constraint(
        "fk_semantic_embeddings_notebook_revision_scope",
        "semantic_embeddings",
        type_="foreignkey",
        schema=SCHEMA,
    )
    op.drop_constraint(
        "ck_semantic_embeddings_notebook_revision_reference_consistent",
        "semantic_embeddings",
        type_="check",
        schema=SCHEMA,
    )
    op.drop_column("semantic_embeddings", "notebook_revision_id", schema=SCHEMA)
    op.drop_constraint(
        "uq_student_notebook_revisions_owner_scope",
        "student_notebook_revisions",
        type_="unique",
        schema=SCHEMA,
    )
