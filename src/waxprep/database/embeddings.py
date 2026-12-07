"""Owner-scoped PostgreSQL persistence for Stage 38 derived representations."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from sqlalchemy import String, and_, cast, select
from sqlalchemy.dialects.postgresql import insert

from waxprep.database.embedding_schema import semantic_embeddings
from waxprep.database.notebook_schema import notebook_entries, notebook_revisions
from waxprep.database.postgres import PostgresDatabase
from waxprep.embeddings import (
    EmbeddingProfile,
    EmbeddingReference,
    EmbeddingRepository,
    EmbeddingVector,
)
from waxprep.retrieval import (
    RetrievalHit,
    RetrievalMatchStrategy,
    RetrievalPage,
    RetrievalRequest,
)
from waxprep.security import SecurityContext


class PostgresEmbeddingRepository(EmbeddingRepository):
    """Persist vectors under forced RLS and search exact profile-local neighbors.

    Exact search is deliberately the default. It is owner/profile filtered in SQL,
    returns only references, and joins the Notebook owner to suppress archived or
    deleted revisions. No approximate index is created without workload evidence.
    """

    def __init__(self, database: PostgresDatabase) -> None:
        self._database = database

    async def upsert(
        self,
        context: SecurityContext,
        reference: EmbeddingReference,
        profile: EmbeddingProfile,
        vector: EmbeddingVector,
    ) -> None:
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be SecurityContext")
        if not isinstance(reference, EmbeddingReference):
            raise TypeError("reference must be EmbeddingReference")
        if not isinstance(profile, EmbeddingProfile) or not isinstance(vector, EmbeddingVector):
            raise TypeError("profile and vector are required")
        vector.validate_profile(profile)
        values = {
            "id": uuid4(),
            "tenant_id": context.tenant_id,
            "owner_principal_id": context.principal_id,
            "source_system": reference.source_system,
            "source_id": reference.source_id,
            "source_revision_id": reference.source_revision_id,
            "profile_id": profile.profile_id,
            "provider": profile.provider,
            "model": profile.model,
            "model_version": profile.model_version,
            "dimensions": profile.dimensions,
            "chunk_start": reference.chunk_start,
            "chunk_end": reference.chunk_end,
            "source_locator": reference.locator,
            "content_digest": reference.content_digest,
            "embedding": list(vector.values),
            "recorded_at": reference.recorded_at,
        }
        statement = insert(semantic_embeddings).values(**values)
        constraint = "uq_semantic_embeddings_scope_source_profile_chunk"
        statement = statement.on_conflict_do_update(
            constraint=constraint,
            set_={
                "provider": statement.excluded.provider,
                "model": statement.excluded.model,
                "model_version": statement.excluded.model_version,
                "dimensions": statement.excluded.dimensions,
                "source_locator": statement.excluded.source_locator,
                "content_digest": statement.excluded.content_digest,
                "embedding": statement.excluded.embedding,
                "recorded_at": statement.excluded.recorded_at,
            },
        )
        async with self._database.authorized_transaction(context) as session:
            await session.execute(statement)

    async def search(
        self,
        context: SecurityContext,
        profile: EmbeddingProfile,
        vector: EmbeddingVector,
        *,
        source_systems: tuple[str, ...] | None,
        limit: int,
        request: RetrievalRequest,
    ) -> RetrievalPage:
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be SecurityContext")
        if not isinstance(profile, EmbeddingProfile) or not isinstance(vector, EmbeddingVector):
            raise TypeError("profile and vector are required")
        vector.validate_profile(profile)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("semantic search limit must be between 1 and 100")
        if source_systems is not None and "student_notebook_revision" not in source_systems:
            return RetrievalPage(())

        distance = semantic_embeddings.c.embedding.cosine_distance(list(vector.values))
        statement: Any = (
            select(
                semantic_embeddings.c.source_id,
                semantic_embeddings.c.source_revision_id,
                semantic_embeddings.c.source_locator,
                semantic_embeddings.c.recorded_at,
                distance.label("cosine_distance"),
                semantic_embeddings.c.chunk_start,
            )
            .select_from(
                semantic_embeddings.join(
                    notebook_revisions,
                    cast(notebook_revisions.c.id, String())
                    == semantic_embeddings.c.source_revision_id,
                ).join(
                    notebook_entries,
                    and_(
                        notebook_entries.c.id == notebook_revisions.c.entry_id,
                        notebook_entries.c.notebook_id == notebook_revisions.c.notebook_id,
                        notebook_entries.c.tenant_id == notebook_revisions.c.tenant_id,
                        notebook_entries.c.owner_principal_id
                        == notebook_revisions.c.owner_principal_id,
                    ),
                )
            )
            .where(
                semantic_embeddings.c.tenant_id == context.tenant_id,
                semantic_embeddings.c.owner_principal_id == context.principal_id,
                semantic_embeddings.c.source_system == "student_notebook_revision",
                semantic_embeddings.c.profile_id == profile.profile_id,
                semantic_embeddings.c.dimensions == profile.dimensions,
                semantic_embeddings.c.source_revision_id == cast(notebook_revisions.c.id, String()),
                notebook_entries.c.status == "active",
                notebook_entries.c.version == notebook_revisions.c.revision_number,
            )
            .order_by(
                distance.asc(),
                semantic_embeddings.c.source_revision_id,
                semantic_embeddings.c.chunk_start,
            )
            .limit(min(100, limit * 4))
        )
        if request.recorded_after is not None:
            statement = statement.where(semantic_embeddings.c.recorded_at >= request.recorded_after)
        if request.recorded_before is not None:
            statement = statement.where(
                semantic_embeddings.c.recorded_at <= request.recorded_before
            )

        async with self._database.authorized_transaction(context) as session:
            result = await session.execute(statement)
            rows = result.mappings().all()

        # Chunk hits collapse to their exact source revision, not a duplicate vote.
        visible: list[RetrievalHit] = []
        seen: set[str] = set()
        for row in rows:
            source_id = row.get("source_id")
            if not isinstance(source_id, str):
                raise RuntimeError("semantic search returned a malformed source reference")
            if source_id in seen:
                continue
            seen.add(source_id)
            visible.append(
                RetrievalHit(
                    source_system="student_notebook_revision",
                    source_id=source_id,
                    source_locator=row.get("source_locator"),
                    recorded_at=row.get("recorded_at"),
                    strategy=RetrievalMatchStrategy.SEMANTIC,
                    score=float(row.get("cosine_distance", 0.0)),
                )
            )
            if len(visible) >= limit:
                break
        return RetrievalPage(tuple(visible))
