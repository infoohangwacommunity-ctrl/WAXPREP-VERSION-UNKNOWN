"""Owner-scoped PostgreSQL persistence for Stage 38 derived representations."""

from __future__ import annotations

import hashlib
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import String, and_, cast, func, select
from sqlalchemy.dialects.postgresql import insert

from waxprep.database.embedding_profiles_schema import embedding_profiles
from waxprep.database.embedding_schema import semantic_embeddings
from waxprep.database.notebook_schema import notebook_entries, notebook_revisions
from waxprep.database.postgres import PostgresDatabase
from waxprep.embeddings import (
    NOTEBOOK_REVISION_SOURCE_SYSTEM,
    EmbeddingContractError,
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

    @staticmethod
    async def _ensure_profile(session: Any, profile: EmbeddingProfile) -> None:
        """Bind one profile ID exactly once to its compatibility fingerprint."""
        values = {
            "profile_id": profile.profile_id,
            "compatibility_fingerprint": profile.compatibility_fingerprint,
            "provider": profile.provider,
            "model": profile.model,
            "model_version": profile.model_version,
            "dimensions": profile.dimensions,
            "max_input_characters": profile.max_input_characters,
            "chunk_overlap_characters": profile.chunk_overlap_characters,
            "query_prefix_digest": hashlib.sha256(profile.query_prefix.encode()).hexdigest(),
            "passage_prefix_digest": hashlib.sha256(profile.passage_prefix.encode()).hexdigest(),
            "output_dimensions_parameter": profile.output_dimensions_parameter,
        }
        statement = (
            insert(embedding_profiles)
            .values(**values)
            .on_conflict_do_nothing(index_elements=[embedding_profiles.c.profile_id])
        )
        await session.execute(statement)
        fingerprint = await session.scalar(
            select(embedding_profiles.c.compatibility_fingerprint).where(
                embedding_profiles.c.profile_id == profile.profile_id
            )
        )
        if fingerprint != profile.compatibility_fingerprint:
            raise EmbeddingContractError(
                "embedding profile ID is already bound to an incompatible immutable manifest; "
                "choose a new profile ID"
            )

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
        notebook_revision_id = None
        if reference.source_system == NOTEBOOK_REVISION_SOURCE_SYSTEM:
            try:
                notebook_revision_id = UUID(reference.source_revision_id)
            except ValueError as error:
                raise EmbeddingContractError(
                    "Notebook embedding references require a UUID revision ID"
                ) from error
            if reference.source_id != str(notebook_revision_id):
                raise EmbeddingContractError(
                    "Notebook embedding source and revision IDs must identify the same revision"
                )
        values = {
            "id": uuid4(),
            "tenant_id": context.tenant_id,
            "owner_principal_id": context.principal_id,
            "source_system": reference.source_system,
            "source_id": reference.source_id,
            "source_revision_id": reference.source_revision_id,
            "notebook_revision_id": notebook_revision_id,
            "profile_id": profile.profile_id,
            "compatibility_fingerprint": profile.compatibility_fingerprint,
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
                "notebook_revision_id": statement.excluded.notebook_revision_id,
            },
        )
        async with self._database.authorized_transaction(context) as session:
            await self._ensure_profile(session, profile)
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
        ranked_chunks: Any = (
            select(
                semantic_embeddings.c.source_id,
                semantic_embeddings.c.source_revision_id,
                semantic_embeddings.c.source_locator,
                semantic_embeddings.c.recorded_at,
                distance.label("cosine_distance"),
                semantic_embeddings.c.chunk_start,
                func
                .row_number()
                .over(
                    partition_by=semantic_embeddings.c.source_revision_id,
                    order_by=(distance.asc(), semantic_embeddings.c.chunk_start.asc()),
                )
                .label("revision_chunk_rank"),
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
                semantic_embeddings.c.compatibility_fingerprint
                == profile.compatibility_fingerprint,
                semantic_embeddings.c.provider == profile.provider,
                semantic_embeddings.c.model == profile.model,
                semantic_embeddings.c.model_version == profile.model_version,
                semantic_embeddings.c.dimensions == profile.dimensions,
                semantic_embeddings.c.source_revision_id == cast(notebook_revisions.c.id, String()),
                notebook_entries.c.status == "active",
                notebook_entries.c.version == notebook_revisions.c.revision_number,
            )
        )
        if request.recorded_after is not None:
            ranked_chunks = ranked_chunks.where(
                semantic_embeddings.c.recorded_at >= request.recorded_after
            )
        if request.recorded_before is not None:
            ranked_chunks = ranked_chunks.where(
                semantic_embeddings.c.recorded_at <= request.recorded_before
            )
        best_chunks = ranked_chunks.subquery("best_chunk_per_notebook_revision")
        statement: Any = (
            select(
                best_chunks.c.source_id,
                best_chunks.c.source_revision_id,
                best_chunks.c.source_locator,
                best_chunks.c.recorded_at,
                best_chunks.c.cosine_distance,
                best_chunks.c.chunk_start,
            )
            .where(best_chunks.c.revision_chunk_rank == 1)
            .order_by(
                best_chunks.c.cosine_distance.asc(),
                best_chunks.c.source_revision_id,
                best_chunks.c.chunk_start,
            )
            .limit(limit)
        )

        async with self._database.authorized_transaction(context) as session:
            await self._ensure_profile(session, profile)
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
                    source_system=NOTEBOOK_REVISION_SOURCE_SYSTEM,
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
