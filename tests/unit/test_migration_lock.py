"""Regression tests for the PostgreSQL session-lock migration boundary."""

from __future__ import annotations

import pytest
from sqlalchemy.sql.elements import TextClause

import waxprep.database.conversation_schema  # noqa: F401
import waxprep.database.embedding_profiles_schema  # noqa: F401
import waxprep.database.embedding_schema  # noqa: F401
import waxprep.database.embedding_work_schema  # noqa: F401
import waxprep.database.notebook_knowledge_schema  # noqa: F401
import waxprep.database.notebook_schema  # noqa: F401
import waxprep.database.object_schema  # noqa: F401
import waxprep.database.relationship_discovery_infrastructure_schema  # noqa: F401
import waxprep.database.relationship_discovery_schema  # noqa: F401
from waxprep.database.identity_schema import (
    external_identities,
    principals,
    tenant_memberships,
    tenants,
)
from waxprep.database.migration_lock import MIGRATION_LOCK_KEY, run_with_migration_lock
from waxprep.database.schema import APPLICATION_SCHEMA, metadata


class FakeResult:
    def __init__(self, value: bool = True) -> None:
        self.value = value

    def scalar_one(self) -> bool:
        return self.value


class FakeConnection:
    def __init__(
        self, *, unlock_result: bool = True, unlock_error: Exception | None = None
    ) -> None:
        self.transaction = False
        self.unlock_result = unlock_result
        self.unlock_error = unlock_error
        self.executed: list[str] = []
        self.commits = 0
        self.rollbacks = 0

    def execute(self, statement: TextClause, parameters: dict[str, int]) -> FakeResult:
        self.executed.append(statement.text)
        self.transaction = True
        if "pg_advisory_unlock" in statement.text and self.unlock_error is not None:
            raise self.unlock_error
        return FakeResult(self.unlock_result)

    def commit(self) -> None:
        self.commits += 1
        self.transaction = False

    def rollback(self) -> None:
        self.rollbacks += 1
        self.transaction = False

    def in_transaction(self) -> bool:
        return self.transaction


def test_metadata_defines_shared_waxprep_schema_and_stable_naming_convention() -> None:
    assert APPLICATION_SCHEMA == "waxprep"
    assert metadata.schema == APPLICATION_SCHEMA
    assert metadata.naming_convention["pk"] == "pk_%(table_name)s"
    assert set(metadata.tables) == {
        "waxprep.principals",
        "waxprep.tenants",
        "waxprep.tenant_memberships",
        "waxprep.external_identities",
        "waxprep.stored_objects",
        "waxprep.conversations",
        "waxprep.conversation_records",
        "waxprep.relationship_discoveries",
        "waxprep.relationship_assertions",
        "waxprep.relationship_cross_source_links",
        "waxprep.relationship_discovery_runs",
        "waxprep.relationship_discovery_run_batches",
        "waxprep.relationship_discovery_outbox",
        "waxprep.relationship_entity_mentions",
        "waxprep.relationship_entity_match_candidates",
        "waxprep.student_notebooks",
        "waxprep.student_notebook_entries",
        "waxprep.student_notebook_revisions",
        "waxprep.student_notebook_source_references",
        "waxprep.student_notebook_overview_revisions",
        "waxprep.student_notebook_operations",
        "waxprep.student_notebook_knowledge_items",
        "waxprep.student_notebook_knowledge_claims",
        "waxprep.student_notebook_knowledge_evidence",
        "waxprep.student_notebook_knowledge_decisions",
        "waxprep.semantic_embeddings",
        "waxprep.embedding_profiles",
        "waxprep.notebook_embedding_work",
    }
    assert principals.c.id.primary_key
    assert tenants.c.id.primary_key
    assert {column.name for column in tenant_memberships.primary_key.columns} == {
        "tenant_id",
        "principal_id",
    }
    assert any(index.unique for index in external_identities.indexes)


def test_migration_lock_runs_operation_and_releases_session_lock() -> None:
    connection = FakeConnection()
    called: list[str] = []

    def operation() -> str:
        connection.transaction = True
        called.append("ran")
        return "done"

    result = run_with_migration_lock(connection, operation)  # type: ignore[arg-type]

    assert result == "done"
    assert called == ["ran"]
    assert connection.executed == [
        "SELECT pg_advisory_lock(:namespace, :lock)",
        "SELECT pg_advisory_unlock(:namespace, :lock)",
    ]
    assert connection.commits == 2
    assert connection.rollbacks == 1
    assert MIGRATION_LOCK_KEY == (1_463_897_171, 22)


def test_migration_failure_is_reraised_after_lock_release() -> None:
    connection = FakeConnection()
    expected = ValueError("migration failed")

    def fail() -> None:
        connection.transaction = True
        raise expected

    with pytest.raises(ValueError, match="migration failed") as captured:
        run_with_migration_lock(connection, fail)  # type: ignore[arg-type]

    assert captured.value is expected
    assert connection.executed[-1] == "SELECT pg_advisory_unlock(:namespace, :lock)"
    assert connection.rollbacks == 1


def test_unlock_failure_is_added_as_note_without_masking_migration_failure() -> None:
    connection = FakeConnection(unlock_error=RuntimeError("unlock failed"))
    expected = ValueError("migration failed")

    def fail() -> None:
        connection.transaction = True
        raise expected

    with pytest.raises(ValueError, match="migration failed") as captured:
        run_with_migration_lock(connection, fail)  # type: ignore[arg-type]

    assert any("Migration lock release failed" in note for note in captured.value.__notes__)


def test_unexpected_unheld_lock_is_reported() -> None:
    connection = FakeConnection(unlock_result=False)

    with pytest.raises(RuntimeError, match="lock was not held"):
        run_with_migration_lock(connection, lambda: None)  # type: ignore[arg-type]
