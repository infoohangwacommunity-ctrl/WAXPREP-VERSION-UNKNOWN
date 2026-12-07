"""Add transactional, owner-scoped Notebook embedding work handoff.

Revision ID: 38b000000000
Revises: 38a000000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "38b000000000"
down_revision: str | None = "38a000000000"
branch_labels: str | None = None
depends_on: str | None = None
SCHEMA = "waxprep"
TABLE = "notebook_embedding_work"
SCOPE = (
    "tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid "
    "AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid"
)


def upgrade() -> None:
    """Create the idempotent transactional handoff; no source text is copied."""
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("notebook_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("entry_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("revision_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "available_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("lease_token", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("broker_job_id", sa.String(256), nullable=True),
        sa.Column("failure_code", sa.String(64), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "status IN ('pending','leased','enqueued','processing','completed','failed','stale')",
            name="ck_notebook_embedding_work_status_supported",
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_notebook_embedding_work_attempts_nonnegative"),
        sa.CheckConstraint(
            "(lease_token IS NULL) = (lease_expires_at IS NULL)",
            name="ck_notebook_embedding_work_lease_pair",
        ),
        sa.ForeignKeyConstraint(
            ["revision_id", "entry_id", "notebook_id", "tenant_id", "owner_principal_id"],
            [
                "waxprep.student_notebook_revisions.id",
                "waxprep.student_notebook_revisions.entry_id",
                "waxprep.student_notebook_revisions.notebook_id",
                "waxprep.student_notebook_revisions.tenant_id",
                "waxprep.student_notebook_revisions.owner_principal_id",
            ],
            name="fk_notebook_embedding_work_revision_scope",
            ondelete="CASCADE",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "uq_notebook_embedding_work_revision", TABLE, ["revision_id"], unique=True, schema=SCHEMA
    )
    op.create_index(
        "ix_notebook_embedding_work_dispatch",
        TABLE,
        ["status", "available_at", "lease_expires_at"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_notebook_embedding_work_owner",
        TABLE,
        ["tenant_id", "owner_principal_id", "status"],
        schema=SCHEMA,
    )
    op.execute(f"ALTER TABLE {SCHEMA}.{TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {SCHEMA}.{TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY notebook_embedding_work_owner_select ON {SCHEMA}.{TABLE} FOR SELECT USING ({SCOPE})"
    )
    op.execute(
        f"CREATE POLICY notebook_embedding_work_owner_insert ON {SCHEMA}.{TABLE} FOR INSERT WITH CHECK ({SCOPE})"
    )
    op.execute(
        f"CREATE POLICY notebook_embedding_work_owner_update ON {SCHEMA}.{TABLE} FOR UPDATE USING ({SCOPE}) WITH CHECK ({SCOPE})"
    )
    op.execute(
        f"CREATE POLICY notebook_embedding_work_owner_delete ON {SCHEMA}.{TABLE} FOR DELETE USING ({SCOPE})"
    )


def downgrade() -> None:
    """Remove the work handoff; source revisions remain owned by Notebook."""
    for action in ("delete", "update", "insert", "select"):
        op.execute(
            f"DROP POLICY IF EXISTS notebook_embedding_work_owner_{action} ON {SCHEMA}.{TABLE}"
        )
    op.execute(f"ALTER TABLE {SCHEMA}.{TABLE} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {SCHEMA}.{TABLE} DISABLE ROW LEVEL SECURITY")
    op.drop_index("ix_notebook_embedding_work_owner", table_name=TABLE, schema=SCHEMA)
    op.drop_index("ix_notebook_embedding_work_dispatch", table_name=TABLE, schema=SCHEMA)
    op.drop_index("uq_notebook_embedding_work_revision", table_name=TABLE, schema=SCHEMA)
    op.drop_table(TABLE, schema=SCHEMA)
