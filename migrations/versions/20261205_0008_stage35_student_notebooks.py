"""Create owner-scoped, revisioned Stage 35 Student Notebook storage.

Revision ID: 35a000000000
Revises: 34a000000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "35a000000000"
down_revision: str | None = "34a000000000"
branch_labels: str | None = None
depends_on: str | None = None
SCHEMA = "waxprep"
TABLES = (
    "student_notebook_source_references",
    "student_notebook_revisions",
    "student_notebook_overview_revisions",
    "student_notebook_operations",
    "student_notebook_entries",
    "student_notebooks",
)

POLICIES = """
CREATE POLICY student_notebooks_owner_select ON waxprep.student_notebooks FOR SELECT USING (
 tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid AND
 owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
CREATE POLICY student_notebooks_owner_insert ON waxprep.student_notebooks FOR INSERT WITH CHECK (
 tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid AND
 owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
CREATE POLICY student_notebooks_owner_update ON waxprep.student_notebooks FOR UPDATE USING (
 tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid AND
 owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
) WITH CHECK (
 tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid AND
 owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
CREATE POLICY student_notebooks_owner_delete ON waxprep.student_notebooks FOR DELETE USING (
 tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid AND
 owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid
);
"""


def _scope_fk(name: str, table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id", "owner_principal_id"],
        [f"{SCHEMA}.tenant_memberships.tenant_id", f"{SCHEMA}.tenant_memberships.principal_id"],
        name=name,
        ondelete="RESTRICT",
    )


def upgrade() -> None:
    op.create_index(
        "ix_relationship_assertions_owner_recent",
        "relationship_assertions",
        ["tenant_id", "owner_principal_id", "discovered_at", "id"],
        schema=SCHEMA,
    )
    op.create_table(
        "student_notebooks",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("version", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("overview_content", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "overview_entry_ids",
            sa.dialects.postgresql.JSONB(),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("overview_status", sa.String(16), server_default="empty", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("version >= 0", name="ck_student_notebooks_version_nonnegative"),
        sa.CheckConstraint(
            "length(overview_content) <= 20000",
            name="ck_student_notebooks_overview_content_bounded",
        ),
        sa.CheckConstraint(
            "overview_status IN ('empty','ready','stale','incomplete')",
            name="ck_student_notebooks_overview_status_supported",
        ),
        _scope_fk("fk_student_notebooks_scope_membership", "tenant_memberships"),
        sa.PrimaryKeyConstraint("id", name="pk_student_notebooks"),
        sa.UniqueConstraint(
            "tenant_id", "owner_principal_id", name="uq_student_notebooks_owner_scope"
        ),
        sa.UniqueConstraint(
            "id", "tenant_id", "owner_principal_id", name="uq_student_notebooks_scope"
        ),
        schema=SCHEMA,
    )
    op.create_table(
        "student_notebook_entries",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("notebook_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("version", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(16), server_default="active", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("version >= 1", name="ck_student_notebook_entries_version_positive"),
        sa.CheckConstraint(
            "status IN ('active','archived','deleted')",
            name="ck_student_notebook_entries_status_supported",
        ),
        sa.ForeignKeyConstraint(
            ["notebook_id", "tenant_id", "owner_principal_id"],
            [
                f"{SCHEMA}.student_notebooks.id",
                f"{SCHEMA}.student_notebooks.tenant_id",
                f"{SCHEMA}.student_notebooks.owner_principal_id",
            ],
            name="fk_student_notebook_entries_scope_notebook",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_student_notebook_entries"),
        sa.UniqueConstraint(
            "id",
            "notebook_id",
            "tenant_id",
            "owner_principal_id",
            name="uq_student_notebook_entries_scope",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_student_notebook_entries_owner_active",
        "student_notebook_entries",
        ["tenant_id", "owner_principal_id", "status", "updated_at", "id"],
        schema=SCHEMA,
    )
    op.create_table(
        "student_notebook_revisions",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("entry_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("notebook_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("revision_number", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("supersedes_revision_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("operation_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "revision_number >= 1", name="ck_student_notebook_revisions_revision_number_positive"
        ),
        sa.CheckConstraint(
            "kind IN ('direct_statement','observation','recommendation')",
            name="ck_student_notebook_revisions_kind_supported",
        ),
        sa.CheckConstraint(
            "length(btrim(title)) > 0 AND length(title) <= 500",
            name="ck_student_notebook_revisions_title_bounded",
        ),
        sa.CheckConstraint(
            "length(btrim(content)) > 0 AND length(content) <= 20000",
            name="ck_student_notebook_revisions_content_bounded",
        ),
        sa.CheckConstraint(
            "valid_until IS NULL OR valid_from IS NULL OR valid_until > valid_from",
            name="ck_student_notebook_revisions_valid_time_ordered",
        ),
        sa.ForeignKeyConstraint(
            ["entry_id", "notebook_id", "tenant_id", "owner_principal_id"],
            [
                f"{SCHEMA}.student_notebook_entries.id",
                f"{SCHEMA}.student_notebook_entries.notebook_id",
                f"{SCHEMA}.student_notebook_entries.tenant_id",
                f"{SCHEMA}.student_notebook_entries.owner_principal_id",
            ],
            name="fk_student_notebook_revisions_scope_entry",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_student_notebook_revisions"),
        sa.UniqueConstraint(
            "entry_id", "revision_number", name="uq_student_notebook_revision_number"
        ),
        sa.UniqueConstraint(
            "id",
            "entry_id",
            "notebook_id",
            "tenant_id",
            "owner_principal_id",
            name="uq_student_notebook_revisions_scope",
        ),
        sa.UniqueConstraint("operation_id", name="uq_student_notebook_revision_operation"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_student_notebook_revisions_owner_entry",
        "student_notebook_revisions",
        ["tenant_id", "owner_principal_id", "entry_id", "revision_number"],
        schema=SCHEMA,
    )
    op.create_table(
        "student_notebook_source_references",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("revision_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("entry_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("notebook_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("source_system", sa.String(128), nullable=False),
        sa.Column("source_id", sa.String(256), nullable=False),
        sa.Column("source_locator", sa.String(1024), nullable=True),
        sa.Column("source_recorded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "length(btrim(source_system)) > 0",
            name="ck_student_notebook_source_refs_source_system_nonempty",
        ),
        sa.CheckConstraint(
            "length(btrim(source_id)) > 0",
            name="ck_student_notebook_source_refs_source_id_nonempty",
        ),
        sa.ForeignKeyConstraint(
            ["revision_id", "entry_id", "notebook_id", "tenant_id", "owner_principal_id"],
            [
                f"{SCHEMA}.student_notebook_revisions.id",
                f"{SCHEMA}.student_notebook_revisions.entry_id",
                f"{SCHEMA}.student_notebook_revisions.notebook_id",
                f"{SCHEMA}.student_notebook_revisions.tenant_id",
                f"{SCHEMA}.student_notebook_revisions.owner_principal_id",
            ],
            name="fk_student_notebook_source_refs_scope_revision",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_student_notebook_source_references"),
        sa.UniqueConstraint(
            "revision_id",
            "source_system",
            "source_id",
            "source_locator",
            name="uq_student_notebook_revision_source",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_student_notebook_sources_owner_source",
        "student_notebook_source_references",
        ["tenant_id", "owner_principal_id", "source_system", "source_id"],
        schema=SCHEMA,
    )
    op.create_table(
        "student_notebook_overview_revisions",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("notebook_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("revision_number", sa.BigInteger(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("entry_ids", sa.dialects.postgresql.JSONB(), nullable=False),
        sa.Column("operation_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "revision_number >= 1", name="ck_student_notebook_overview_revision_number_positive"
        ),
        sa.CheckConstraint(
            "length(content) <= 20000", name="ck_student_notebook_overview_content_bounded"
        ),
        sa.ForeignKeyConstraint(
            ["notebook_id", "tenant_id", "owner_principal_id"],
            [
                f"{SCHEMA}.student_notebooks.id",
                f"{SCHEMA}.student_notebooks.tenant_id",
                f"{SCHEMA}.student_notebooks.owner_principal_id",
            ],
            name="fk_student_notebook_overview_revision_scope",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_student_notebook_overview_revisions"),
        sa.UniqueConstraint(
            "notebook_id", "revision_number", name="uq_student_notebook_overview_revision_number"
        ),
        sa.UniqueConstraint("operation_id", name="uq_student_notebook_overview_operation"),
        schema=SCHEMA,
    )
    op.create_table(
        "student_notebook_operations",
        sa.Column("operation_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("notebook_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("operation", sa.String(16), nullable=False),
        sa.Column("entry_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("notebook_version", sa.BigInteger(), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "operation IN ('create','revise','archive','delete','overview')",
            name="ck_student_notebook_operations_operation_supported",
        ),
        sa.CheckConstraint(
            "notebook_version >= 0", name="ck_student_notebook_operations_version_nonnegative"
        ),
        sa.ForeignKeyConstraint(
            ["notebook_id", "tenant_id", "owner_principal_id"],
            [
                f"{SCHEMA}.student_notebooks.id",
                f"{SCHEMA}.student_notebooks.tenant_id",
                f"{SCHEMA}.student_notebooks.owner_principal_id",
            ],
            name="fk_student_notebook_operations_scope",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("operation_id", name="pk_student_notebook_operations"),
        schema=SCHEMA,
    )
    for table in TABLES:
        op.execute(f"ALTER TABLE {SCHEMA}.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {SCHEMA}.{table} FORCE ROW LEVEL SECURITY")
        for action in ("SELECT", "INSERT", "UPDATE", "DELETE"):
            policy = f"{table}_owner_{action.lower()}"
            using = (
                "USING (tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid "
                "AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid)"
            )
            if action == "INSERT":
                statement = f"CREATE POLICY {policy} ON {SCHEMA}.{table} FOR INSERT WITH CHECK (tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid)"
            elif action == "UPDATE":
                statement = f"CREATE POLICY {policy} ON {SCHEMA}.{table} FOR UPDATE {using} WITH CHECK (tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid AND owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid)"
            else:
                statement = f"CREATE POLICY {policy} ON {SCHEMA}.{table} FOR {action} {using}"
            op.execute(statement)


def downgrade() -> None:
    for table in TABLES:
        for action in ("select", "insert", "update", "delete"):
            op.execute(f"DROP POLICY IF EXISTS {table}_owner_{action} ON {SCHEMA}.{table}")
        op.execute(f"ALTER TABLE {SCHEMA}.{table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {SCHEMA}.{table} DISABLE ROW LEVEL SECURITY")
    op.drop_index(
        "ix_student_notebook_sources_owner_source",
        table_name="student_notebook_source_references",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_relationship_assertions_owner_recent",
        table_name="relationship_assertions",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_student_notebook_revisions_owner_entry",
        table_name="student_notebook_revisions",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_student_notebook_entries_owner_active",
        table_name="student_notebook_entries",
        schema=SCHEMA,
    )
    for table in TABLES:
        op.drop_table(table, schema=SCHEMA)
