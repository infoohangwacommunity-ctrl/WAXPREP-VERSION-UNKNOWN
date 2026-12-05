"""PostgreSQL persistence for tenant-scoped sourced relationship candidates."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import insert, or_, select
from sqlalchemy.engine import RowMapping

from waxprep.database.postgres import PostgresDatabase
from waxprep.database.relationship_discovery_schema import (
    relationship_assertions,
    relationship_discoveries,
)
from waxprep.id import generate_id
from waxprep.relationship_discovery import (
    DEFAULT_RELATED_ASSERTIONS,
    MAX_ASSERTIONS_PER_SOURCE,
    MAX_RELATED_ASSERTIONS,
    RelationshipAssertion,
    RelationshipAssertionPage,
    RelationshipCandidate,
    RelationshipDiscoveryRepository,
    RelationshipDiscoveryResult,
    RelationshipSource,
)
from waxprep.security import SecurityContext


class PostgresRelationshipDiscoveryRepository(RelationshipDiscoveryRepository):
    """Persist each model-derived candidate with its source reference and access scope."""

    def __init__(self, database: PostgresDatabase) -> None:
        self._database = database

    async def save_candidates(
        self,
        context: SecurityContext,
        source: RelationshipSource,
        candidates: tuple[RelationshipCandidate, ...],
    ) -> RelationshipDiscoveryResult:
        """Atomically persist a discovery record and its unverified candidate assertions."""
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(source, RelationshipSource):
            raise TypeError("source must be a RelationshipSource")
        if not isinstance(candidates, tuple) or not all(
            isinstance(item, RelationshipCandidate) for item in candidates
        ):
            raise TypeError("candidates must be a tuple of RelationshipCandidate values")
        if len(candidates) > MAX_ASSERTIONS_PER_SOURCE:
            raise ValueError(f"candidates may not exceed {MAX_ASSERTIONS_PER_SOURCE} per source")

        discovery_id = UUID(generate_id())
        async with self._database.authorized_transaction(context) as session:
            discovery_result = await session.execute(
                insert(relationship_discoveries)
                .values(
                    id=discovery_id,
                    tenant_id=context.tenant_id,
                    owner_principal_id=context.principal_id,
                    source_system=source.source_system,
                    source_id=source.source_id,
                    source_locator=source.source_locator,
                )
                .returning(relationship_discoveries.c.discovered_at)
            )
            discovered_at = discovery_result.scalar_one()
            assertion_ids = tuple(UUID(generate_id()) for _ in candidates)
            if candidates:
                values = [
                    {
                        "id": assertion_id,
                        "discovery_id": discovery_id,
                        "tenant_id": context.tenant_id,
                        "owner_principal_id": context.principal_id,
                        "subject": candidate.subject,
                        "subject_key": candidate.subject.casefold(),
                        "predicate": candidate.predicate,
                        "object": candidate.object,
                        "object_key": candidate.object.casefold(),
                        "evidence": candidate.evidence,
                        "model_confidence": candidate.model_confidence,
                        "temporal_context": candidate.temporal_context,
                    }
                    for assertion_id, candidate in zip(assertion_ids, candidates, strict=True)
                ]
                result = await session.execute(
                    insert(relationship_assertions)
                    .values(values)
                    .returning(
                        relationship_assertions.c.id,
                        relationship_assertions.c.discovered_at,
                    )
                )
                recorded_at = {row["id"]: row["discovered_at"] for row in result.mappings().all()}
            else:
                recorded_at = {}
            assertions = tuple(
                RelationshipAssertion(
                    assertion_id=assertion_id,
                    discovery_id=discovery_id,
                    tenant_id=context.tenant_id,
                    owner_principal_id=context.principal_id,
                    source=source,
                    candidate=candidate,
                    discovered_at=recorded_at[assertion_id],
                )
                for assertion_id, candidate in zip(assertion_ids, candidates, strict=True)
            )
        return RelationshipDiscoveryResult(discovery_id, source, discovered_at, assertions)

    async def find_related(
        self,
        context: SecurityContext,
        entity_mentions: tuple[str, ...],
        *,
        limit: int = DEFAULT_RELATED_ASSERTIONS,
    ) -> RelationshipAssertionPage:
        """Find exact normalized entity mentions, scoped before reading any evidence."""
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(entity_mentions, tuple) or not all(
            isinstance(value, str) and value.strip() for value in entity_mentions
        ):
            raise TypeError("entity_mentions must be a tuple of non-empty strings")
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise TypeError("limit must be an integer")
        if not 1 <= limit <= MAX_RELATED_ASSERTIONS:
            raise ValueError(f"limit must be between 1 and {MAX_RELATED_ASSERTIONS}")
        normalized = tuple(dict.fromkeys(value.strip().casefold() for value in entity_mentions))
        if not normalized:
            return RelationshipAssertionPage(())

        statement = (
            select(
                relationship_assertions.c.id,
                relationship_assertions.c.discovery_id,
                relationship_assertions.c.tenant_id,
                relationship_assertions.c.owner_principal_id,
                relationship_assertions.c.subject,
                relationship_assertions.c.predicate,
                relationship_assertions.c.object,
                relationship_assertions.c.evidence,
                relationship_assertions.c.model_confidence,
                relationship_assertions.c.temporal_context,
                relationship_assertions.c.discovered_at,
                relationship_discoveries.c.source_system,
                relationship_discoveries.c.source_id,
                relationship_discoveries.c.source_locator,
            )
            .join(
                relationship_discoveries,
                relationship_discoveries.c.id == relationship_assertions.c.discovery_id,
            )
            .where(
                relationship_assertions.c.tenant_id == context.tenant_id,
                relationship_assertions.c.owner_principal_id == context.principal_id,
                or_(
                    relationship_assertions.c.subject_key.in_(normalized),
                    relationship_assertions.c.object_key.in_(normalized),
                ),
            )
            .order_by(
                relationship_assertions.c.discovered_at.desc(),
                relationship_assertions.c.id.desc(),
            )
            .limit(limit)
        )
        async with self._database.authorized_transaction(context) as session:
            result = await session.execute(statement)
            rows = result.mappings().all()
        return RelationshipAssertionPage(tuple(self._to_assertion(row) for row in rows))

    @staticmethod
    def _to_assertion(row: RowMapping) -> RelationshipAssertion:
        return RelationshipAssertion(
            assertion_id=row["id"],
            discovery_id=row["discovery_id"],
            tenant_id=row["tenant_id"],
            owner_principal_id=row["owner_principal_id"],
            source=RelationshipSource(
                source_system=row["source_system"],
                source_id=row["source_id"],
                source_locator=row["source_locator"],
            ),
            candidate=RelationshipCandidate(
                subject=row["subject"],
                predicate=row["predicate"],
                object=row["object"],
                evidence=row["evidence"],
                model_confidence=row["model_confidence"],
                temporal_context=row["temporal_context"],
            ),
            discovered_at=row["discovered_at"],
        )
