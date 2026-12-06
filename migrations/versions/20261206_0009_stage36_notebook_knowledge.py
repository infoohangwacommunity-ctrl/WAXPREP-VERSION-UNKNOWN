"""Add evidence-linked, owner-scoped Stage 36 Notebook knowledge claims.

Revision ID: 36a000000000
Revises: 35a000000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "36a000000000"
down_revision: str | None = "35a000000000"
branch_labels: str | None = None
depends_on: str | None = None
SCHEMA = "waxprep"
TABLES = (
    "student_notebook_knowledge_items",
    "student_notebook_knowledge_claims",
    "student_notebook_knowledge_evidence",
    "student_notebook_knowledge_decisions",
)


def _scope_policy(table: str, actions: tuple[str, ...]) -> None:
    scope = (
        "tenant_id = NULLIF(current_setting('waxprep.tenant_id', true), '')::uuid AND "
        "owner_principal_id = NULLIF(current_setting('waxprep.principal_id', true), '')::uuid"
    )
    for action in actions:
        name = f"{table}_owner_{action.lower()}"
        if action == "INSERT":
            op.execute(f"CREATE POLICY {name} ON {SCHEMA}.{table} FOR INSERT WITH CHECK ({scope})")
        elif action == "UPDATE":
            op.execute(
                f"CREATE POLICY {name} ON {SCHEMA}.{table} FOR UPDATE "
                f"USING ({scope}) WITH CHECK ({scope})"
            )
        else:
            op.execute(f"CREATE POLICY {name} ON {SCHEMA}.{table} FOR {action} USING ({scope})")


def upgrade() -> None:
    op.create_table(
        "student_notebook_knowledge_items",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("notebook_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("notebook_entry_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("label", sa.String(length=500), nullable=False),
        sa.Column("item_kind", sa.String(length=128), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "length(btrim(label)) > 0", name="ck_student_notebook_knowledge_items_label_nonempty"
        ),
        sa.CheckConstraint(
            "length(btrim(item_kind)) > 0",
            name="ck_student_notebook_knowledge_items_item_kind_nonempty",
        ),
        sa.ForeignKeyConstraint(
            ["notebook_id", "tenant_id", "owner_principal_id"],
            [
                "waxprep.student_notebooks.id",
                "waxprep.student_notebooks.tenant_id",
                "waxprep.student_notebooks.owner_principal_id",
            ],
            name="fk_knowledge_items_scope_notebook",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["notebook_entry_id", "notebook_id", "tenant_id", "owner_principal_id"],
            [
                "waxprep.student_notebook_entries.id",
                "waxprep.student_notebook_entries.notebook_id",
                "waxprep.student_notebook_entries.tenant_id",
                "waxprep.student_notebook_entries.owner_principal_id",
            ],
            name="fk_knowledge_items_scope_entry",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_student_notebook_knowledge_items"),
        sa.UniqueConstraint(
            "id", "notebook_id", "tenant_id", "owner_principal_id", name="uq_knowledge_items_scope"
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_student_notebook_knowledge_items_entry",
        "student_notebook_knowledge_items",
        ["tenant_id", "owner_principal_id", "notebook_entry_id"],
        schema=SCHEMA,
    )
    op.create_table(
        "student_notebook_knowledge_claims",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("notebook_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("subject_item_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("predicate", sa.String(length=500), nullable=False),
        sa.Column("object_item_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("stance", sa.String(length=16), nullable=False),
        sa.Column("state", sa.String(length=16), server_default="candidate", nullable=False),
        sa.Column("revision", sa.BigInteger(), server_default="1", nullable=False),
        sa.Column(
            "recorded_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("supersedes_claim_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("confidence_uncalibrated", sa.Float(), nullable=True),
        sa.CheckConstraint(
            "length(btrim(predicate)) > 0",
            name="ck_student_notebook_knowledge_claims_predicate_nonempty",
        ),
        sa.CheckConstraint(
            "stance IN ('asserts','denies','uncertain')",
            name="ck_student_notebook_knowledge_claims_stance_supported",
        ),
        sa.CheckConstraint(
            "state IN ('candidate','retained','disputed','rejected','superseded','retracted')",
            name="ck_student_notebook_knowledge_claims_state_supported",
        ),
        sa.CheckConstraint(
            "revision >= 1", name="ck_student_notebook_knowledge_claims_revision_positive"
        ),
        sa.CheckConstraint(
            "valid_until IS NULL OR valid_from IS NULL OR valid_until > valid_from",
            name="ck_student_notebook_knowledge_claims_valid_time_ordered",
        ),
        sa.CheckConstraint(
            "confidence_uncalibrated IS NULL OR (confidence_uncalibrated >= 0 AND confidence_uncalibrated <= 1)",
            name="ck_student_notebook_knowledge_claims_confidence_unit_interval",
        ),
        sa.ForeignKeyConstraint(
            ["notebook_id", "tenant_id", "owner_principal_id"],
            [
                "waxprep.student_notebooks.id",
                "waxprep.student_notebooks.tenant_id",
                "waxprep.student_notebooks.owner_principal_id",
            ],
            name="fk_knowledge_claims_scope_notebook",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["subject_item_id", "notebook_id", "tenant_id", "owner_principal_id"],
            [
                "waxprep.student_notebook_knowledge_items.id",
                "waxprep.student_notebook_knowledge_items.notebook_id",
                "waxprep.student_notebook_knowledge_items.tenant_id",
                "waxprep.student_notebook_knowledge_items.owner_principal_id",
            ],
            name="fk_knowledge_claims_subject_scope_item",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["object_item_id", "notebook_id", "tenant_id", "owner_principal_id"],
            [
                "waxprep.student_notebook_knowledge_items.id",
                "waxprep.student_notebook_knowledge_items.notebook_id",
                "waxprep.student_notebook_knowledge_items.tenant_id",
                "waxprep.student_notebook_knowledge_items.owner_principal_id",
            ],
            name="fk_knowledge_claims_object_scope_item",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_claim_id", "notebook_id", "tenant_id", "owner_principal_id"],
            [
                "waxprep.student_notebook_knowledge_claims.id",
                "waxprep.student_notebook_knowledge_claims.notebook_id",
                "waxprep.student_notebook_knowledge_claims.tenant_id",
                "waxprep.student_notebook_knowledge_claims.owner_principal_id",
            ],
            name="fk_knowledge_claims_supersedes_scope_claim",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_student_notebook_knowledge_claims"),
        sa.UniqueConstraint(
            "id", "notebook_id", "tenant_id", "owner_principal_id", name="uq_knowledge_claims_scope"
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_student_notebook_knowledge_claims_subject_recent",
        "student_notebook_knowledge_claims",
        ["tenant_id", "owner_principal_id", "subject_item_id", "recorded_at", "id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_student_notebook_knowledge_claims_object_recent",
        "student_notebook_knowledge_claims",
        ["tenant_id", "owner_principal_id", "object_item_id", "recorded_at", "id"],
        schema=SCHEMA,
    )
    op.create_table(
        "student_notebook_knowledge_evidence",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("claim_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("notebook_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("source_system", sa.String(length=128), nullable=False),
        sa.Column("source_id", sa.String(length=256), nullable=False),
        sa.Column("source_locator", sa.String(length=1024), nullable=True),
        sa.Column("source_recorded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("excerpt", sa.Text(), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "length(btrim(source_system)) > 0",
            name="ck_student_notebook_knowledge_evidence_source_system_nonempty",
        ),
        sa.CheckConstraint(
            "length(btrim(source_id)) > 0",
            name="ck_student_notebook_knowledge_evidence_source_id_nonempty",
        ),
        sa.CheckConstraint(
            "length(btrim(excerpt)) > 0 AND length(excerpt) <= 8000",
            name="ck_student_notebook_knowledge_evidence_excerpt_bounded",
        ),
        sa.CheckConstraint(
            "role IN ('supports_relationship','contradicts_relationship','contextualizes_relationship')",
            name="ck_student_notebook_knowledge_evidence_role_supported",
        ),
        sa.ForeignKeyConstraint(
            ["claim_id", "notebook_id", "tenant_id", "owner_principal_id"],
            [
                "waxprep.student_notebook_knowledge_claims.id",
                "waxprep.student_notebook_knowledge_claims.notebook_id",
                "waxprep.student_notebook_knowledge_claims.tenant_id",
                "waxprep.student_notebook_knowledge_claims.owner_principal_id",
            ],
            name="fk_knowledge_evidence_scope_claim",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_student_notebook_knowledge_evidence"),
        sa.UniqueConstraint(
            "id",
            "notebook_id",
            "tenant_id",
            "owner_principal_id",
            name="uq_knowledge_evidence_scope",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_student_notebook_knowledge_evidence_claim",
        "student_notebook_knowledge_evidence",
        ["tenant_id", "owner_principal_id", "claim_id"],
        schema=SCHEMA,
    )
    op.create_table(
        "student_notebook_knowledge_decisions",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("operation_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("claim_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("notebook_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_principal_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("previous_state", sa.String(length=16), nullable=False),
        sa.Column("new_state", sa.String(length=16), nullable=False),
        sa.Column("actor", sa.String(length=16), nullable=False),
        sa.Column("rationale", sa.String(length=4000), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "revision >= 1", name="ck_student_notebook_knowledge_decisions_revision_positive"
        ),
        sa.CheckConstraint(
            "previous_state <> new_state",
            name="ck_student_notebook_knowledge_decisions_state_changes",
        ),
        sa.CheckConstraint(
            "actor IN ('system','curator')",
            name="ck_student_notebook_knowledge_decisions_actor_supported",
        ),
        sa.CheckConstraint(
            "length(btrim(rationale)) > 0",
            name="ck_student_notebook_knowledge_decisions_rationale_nonempty",
        ),
        sa.ForeignKeyConstraint(
            ["claim_id", "notebook_id", "tenant_id", "owner_principal_id"],
            [
                "waxprep.student_notebook_knowledge_claims.id",
                "waxprep.student_notebook_knowledge_claims.notebook_id",
                "waxprep.student_notebook_knowledge_claims.tenant_id",
                "waxprep.student_notebook_knowledge_claims.owner_principal_id",
            ],
            name="fk_knowledge_decisions_scope_claim",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_student_notebook_knowledge_decisions"),
        sa.UniqueConstraint(
            "operation_id",
            "tenant_id",
            "owner_principal_id",
            name="uq_knowledge_decisions_scope_operation",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_student_notebook_knowledge_decisions_claim",
        "student_notebook_knowledge_decisions",
        ["tenant_id", "owner_principal_id", "claim_id", "revision"],
        schema=SCHEMA,
    )
    for table in TABLES:
        op.execute(f"ALTER TABLE {SCHEMA}.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {SCHEMA}.{table} FORCE ROW LEVEL SECURITY")
        actions = (
            ("SELECT", "INSERT", "UPDATE", "DELETE")
            if table.endswith("_claims")
            else ("SELECT", "INSERT", "DELETE")
        )
        _scope_policy(table, actions)


def downgrade() -> None:
    for table in TABLES:
        actions = (
            ("select", "insert", "update", "delete")
            if table.endswith("_claims")
            else ("select", "insert", "delete")
        )
        for action in actions:
            op.execute(f"DROP POLICY IF EXISTS {table}_owner_{action} ON {SCHEMA}.{table}")
        op.execute(f"ALTER TABLE {SCHEMA}.{table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {SCHEMA}.{table} DISABLE ROW LEVEL SECURITY")
    op.drop_index(
        "ix_student_notebook_knowledge_decisions_claim", table_name=TABLES[3], schema=SCHEMA
    )
    op.drop_index(
        "ix_student_notebook_knowledge_evidence_claim", table_name=TABLES[2], schema=SCHEMA
    )
    op.drop_index(
        "ix_student_notebook_knowledge_claims_object_recent", table_name=TABLES[1], schema=SCHEMA
    )
    op.drop_index(
        "ix_student_notebook_knowledge_claims_subject_recent", table_name=TABLES[1], schema=SCHEMA
    )
    op.drop_index("ix_student_notebook_knowledge_items_entry", table_name=TABLES[0], schema=SCHEMA)
    for table in reversed(TABLES):
        op.drop_table(table, schema=SCHEMA)
