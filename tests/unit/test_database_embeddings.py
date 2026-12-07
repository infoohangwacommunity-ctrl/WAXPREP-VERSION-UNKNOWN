from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy.dialects import postgresql

from waxprep.database.embedding_schema import semantic_embeddings
from waxprep.database.embeddings import PostgresEmbeddingRepository
from waxprep.embeddings import (
    EmbeddingContractError,
    EmbeddingProfile,
    EmbeddingReference,
    EmbeddingVector,
)
from waxprep.retrieval import RetrievalMode, RetrievalRequest
from waxprep.security import SecurityContext


class _Result:
    def __init__(self, rows=()) -> None:
        self.rows = rows

    def mappings(self):
        return self

    def all(self):
        return self.rows


class _Session:
    def __init__(self, rows=(), profile_fingerprint=None) -> None:
        self.rows = rows
        self.profile_fingerprint = profile_fingerprint or profile().compatibility_fingerprint
        self.statements = []

    async def execute(self, statement):
        self.statements.append(statement)
        return _Result(self.rows)

    async def scalar(self, statement):
        self.statements.append(statement)
        return self.profile_fingerprint


class _Database:
    def __init__(self, rows=(), profile_fingerprint=None) -> None:
        self.session = _Session(rows, profile_fingerprint)
        self.contexts = []

    @asynccontextmanager
    async def authorized_transaction(self, context):
        self.contexts.append(context)
        yield self.session


def profile(**values):
    data = {
        "profile_id": "profile-1",
        "provider": "test-provider",
        "model": "model-a",
        "model_version": "rev-1",
        "dimensions": 2,
    }
    data.update(values)
    return EmbeddingProfile(**data)


def reference():
    revision_id = str(uuid4())
    return EmbeddingReference(
        source_system="student_notebook_revision",
        source_id=revision_id,
        source_revision_id=revision_id,
        locator="entry:e1:revision:1:chars:0-10",
        recorded_at=datetime(2026, 12, 7, tzinfo=UTC),
        content_digest="a" * 64,
        chunk_start=0,
        chunk_end=10,
    )


def context():
    return SecurityContext(uuid4(), uuid4())


def test_notebook_embedding_schema_cascades_deleted_source_revision() -> None:
    foreign_key = next(
        item
        for item in semantic_embeddings.foreign_key_constraints
        if item.name == "fk_semantic_embeddings_notebook_revision_scope"
    )
    assert foreign_key.ondelete == "CASCADE"
    assert tuple(column.name for column in foreign_key.columns) == (
        "notebook_revision_id",
        "tenant_id",
        "owner_principal_id",
    )


@pytest.mark.asyncio
async def test_upsert_is_idempotent_and_scoped_and_profile_compatible() -> None:
    database = _Database()
    repository = PostgresEmbeddingRepository(database)
    scope = context()
    embedding_reference = reference()
    await repository.upsert(scope, embedding_reference, profile(), EmbeddingVector((0.1, 0.2)))
    assert database.contexts == [scope]
    statement = database.session.statements[-1]
    sql = str(statement.compile(dialect=postgresql.dialect()))
    assert "ON CONFLICT ON CONSTRAINT uq_semantic_embeddings_scope_source_profile_chunk" in sql
    params = statement.compile(dialect=postgresql.dialect()).params
    assert "embedding" in params
    assert params["notebook_revision_id"] == UUID(embedding_reference.source_revision_id)
    with pytest.raises(ValueError):
        await repository.upsert(scope, reference(), profile(), EmbeddingVector((1.0,)))
    with pytest.raises(TypeError):
        await repository.upsert("not-scope", reference(), profile(), EmbeddingVector((0.1, 0.2)))
    with pytest.raises(TypeError):
        await repository.upsert(scope, "not-reference", profile(), EmbeddingVector((0.1, 0.2)))
    with pytest.raises(TypeError):
        await repository.upsert(scope, reference(), "not-profile", EmbeddingVector((0.1, 0.2)))

    invalid_revision = EmbeddingReference(
        source_system="student_notebook_revision",
        source_id="not-a-uuid",
        source_revision_id="not-a-uuid",
        locator="entry:e1:revision:1:chars:0-10",
        recorded_at=datetime(2026, 12, 7, tzinfo=UTC),
        content_digest="a" * 64,
        chunk_start=0,
        chunk_end=10,
    )
    with pytest.raises(EmbeddingContractError, match="UUID revision ID"):
        await repository.upsert(scope, invalid_revision, profile(), EmbeddingVector((0.1, 0.2)))

    changed_profile = profile(model="model-b")
    incompatible = PostgresEmbeddingRepository(
        _Database(profile_fingerprint=profile().compatibility_fingerprint)
    )
    with pytest.raises(EmbeddingContractError, match="already bound"):
        await incompatible.upsert(scope, reference(), changed_profile, EmbeddingVector((0.1, 0.2)))


@pytest.mark.asyncio
async def test_exact_search_applies_owner_profile_revision_and_active_notebook_filters() -> None:
    rows = [
        {
            "source_id": "revision-1",
            "source_revision_id": "revision-1",
            "source_locator": "entry:e1:revision:1:chars:0-10",
            "recorded_at": datetime(2026, 12, 7, tzinfo=UTC),
            "cosine_distance": 0.1,
            "chunk_start": 0,
        },
        {
            "source_id": "revision-1",
            "source_revision_id": "revision-1",
            "source_locator": "entry:e1:revision:1:chars:8-18",
            "recorded_at": datetime(2026, 12, 7, tzinfo=UTC),
            "cosine_distance": 0.2,
            "chunk_start": 8,
        },
        {
            "source_id": "revision-2",
            "source_revision_id": "revision-2",
            "source_locator": "entry:e2:revision:1:chars:0-10",
            "recorded_at": datetime(2026, 12, 7, tzinfo=UTC),
            "cosine_distance": 0.3,
            "chunk_start": 0,
        },
    ]
    database = _Database(rows)
    repository = PostgresEmbeddingRepository(database)
    scope = context()
    req = RetrievalRequest(
        "query",
        mode=RetrievalMode.SEMANTIC,
        recorded_after=datetime(2026, 12, 1, tzinfo=UTC),
        recorded_before=datetime(2026, 12, 31, tzinfo=UTC),
    )
    page = await repository.search(
        scope,
        profile(),
        EmbeddingVector((0.5, 0.5)),
        source_systems=None,
        limit=2,
        request=req,
    )
    assert [hit.source_id for hit in page.hits] == ["revision-1", "revision-2"]
    assert page.hits[0].score == 0.1
    assert page.hits[0].strategy.value == "semantic"
    assert database.contexts == [scope]
    sql = str(database.session.statements[-1].compile(dialect=postgresql.dialect()))
    for expected in (
        "semantic_embeddings.tenant_id",
        "semantic_embeddings.owner_principal_id",
        "semantic_embeddings.profile_id",
        "semantic_embeddings.provider",
        "semantic_embeddings.model",
        "semantic_embeddings.model_version",
        "row_number() OVER",
        "student_notebook_entries.status",
        "student_notebook_revisions.id",
    ):
        assert expected in sql
    assert "cosine_distance" in sql

    no_time_filters = RetrievalRequest("query", mode=RetrievalMode.SEMANTIC)
    one_row_database = _Database(rows[:1])
    one_row_page = await PostgresEmbeddingRepository(one_row_database).search(
        scope,
        profile(),
        EmbeddingVector((0.5, 0.5)),
        source_systems=None,
        limit=10,
        request=no_time_filters,
    )
    assert len(one_row_page.hits) == 1
    empty_database = _Database()
    empty_page = await PostgresEmbeddingRepository(empty_database).search(
        scope,
        profile(),
        EmbeddingVector((0.5, 0.5)),
        source_systems=None,
        limit=10,
        request=no_time_filters,
    )
    assert empty_page.hits == ()
    malformed_row = {
        "source_id": None,
        "source_locator": "entry:e1",
        "recorded_at": None,
        "cosine_distance": 0.2,
        "chunk_start": 0,
    }
    with pytest.raises(RuntimeError, match="malformed source reference"):
        await PostgresEmbeddingRepository(_Database([malformed_row])).search(
            scope,
            profile(),
            EmbeddingVector((0.5, 0.5)),
            source_systems=None,
            limit=1,
            request=no_time_filters,
        )


@pytest.mark.asyncio
async def test_search_empty_selection_returns_without_database_and_validates_arguments() -> None:
    database = _Database()
    repository = PostgresEmbeddingRepository(database)
    scope = context()
    req = RetrievalRequest("query", mode=RetrievalMode.SEMANTIC)
    page = await repository.search(
        scope,
        profile(),
        EmbeddingVector((1.0, 0.5)),
        source_systems=("conversation_history",),
        limit=5,
        request=req,
    )
    assert page.hits == ()
    assert not database.session.statements
    for invalid_limit in (True, 0, 101, 1.2):
        with pytest.raises(ValueError):
            await repository.search(
                scope,
                profile(),
                EmbeddingVector((1.0, 0.5)),
                source_systems=None,
                limit=invalid_limit,
                request=req,
            )
    with pytest.raises(TypeError):
        await repository.search(
            "not-scope",
            profile(),
            EmbeddingVector((1.0, 0.5)),
            source_systems=None,
            limit=2,
            request=req,
        )
    with pytest.raises(TypeError):
        await repository.search(
            scope,
            "not-profile",
            EmbeddingVector((1.0, 0.5)),
            source_systems=None,
            limit=2,
            request=req,
        )


@pytest.mark.asyncio
async def test_notebook_upsert_rejects_different_valid_revision_and_source_ids() -> None:
    revision_id = str(uuid4())
    ref = EmbeddingReference(
        source_system="student_notebook_revision",
        source_id=str(uuid4()),
        source_revision_id=revision_id,
        locator="revision",
        recorded_at=datetime(2026, 12, 7, tzinfo=UTC),
        content_digest="a" * 64,
        chunk_start=0,
        chunk_end=10,
    )
    database = _Database()
    with pytest.raises(EmbeddingContractError, match="source and revision IDs"):
        await PostgresEmbeddingRepository(database).upsert(
            context(), ref, profile(), EmbeddingVector((0.1, 0.2))
        )
    assert database.contexts == []


@pytest.mark.asyncio
async def test_non_notebook_source_does_not_require_notebook_uuid() -> None:
    ref = EmbeddingReference(
        source_system="other_source",
        source_id="record-1",
        source_revision_id="v1",
        locator="record-1",
        recorded_at=datetime(2026, 12, 7, tzinfo=UTC),
        content_digest="a" * 64,
        chunk_start=0,
        chunk_end=10,
    )
    db = _Database()
    await PostgresEmbeddingRepository(db).upsert(
        context(), ref, profile(), EmbeddingVector((0.1, 0.2))
    )
    params = db.session.statements[-1].compile(dialect=postgresql.dialect()).params
    assert params["notebook_revision_id"] is None
