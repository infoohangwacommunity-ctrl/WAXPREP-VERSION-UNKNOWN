"""PostgreSQL persistence for tenant-scoped sourced relationship candidates."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, insert, not_, or_, select
from sqlalchemy.engine import RowMapping

from waxprep.database.postgres import PostgresDatabase
from waxprep.database.relationship_discovery_schema import (
    relationship_assertions,
    relationship_cross_source_links,
    relationship_discoveries,
)
from waxprep.id import generate_id
from waxprep.relationship_discovery import (
    DEFAULT_CROSS_SOURCE_LINKS,
    DEFAULT_RELATED_ASSERTIONS,
    MAX_ASSERTIONS_PER_SOURCE,
    MAX_CROSS_SOURCE_PAGE_SIZE,
    MAX_RELATED_ASSERTIONS,
    MAX_RELEVANCE_PAGE_SIZE,
    CrossSourceRelationshipCandidate,
    CrossSourceRelationshipLink,
    CrossSourceRelationshipLinkPage,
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

    async def get_assertion_by_id(
        self, context: SecurityContext, assertion_id: UUID
    ) -> RelationshipAssertion | None:
        """Resolve one source-linked candidate for a downstream provenance check."""
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(assertion_id, UUID):
            raise TypeError("assertion_id must be a UUID")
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
                relationship_assertions.c.evidence_start,
                relationship_assertions.c.evidence_end,
                relationship_assertions.c.verification_outcome,
                relationship_assertions.c.verification_method,
                relationship_assertions.c.verification_score,
                relationship_assertions.c.valid_from,
                relationship_assertions.c.valid_to,
                relationship_assertions.c.temporal_origin,
                relationship_assertions.c.model_confidence,
                relationship_assertions.c.temporal_context,
                relationship_assertions.c.discovered_at,
                relationship_discoveries.c.source_system,
                relationship_discoveries.c.source_id,
                relationship_discoveries.c.source_locator,
                relationship_discoveries.c.source_revision_id,
                relationship_discoveries.c.source_content_digest,
            )
            .join(
                relationship_discoveries,
                relationship_discoveries.c.id == relationship_assertions.c.discovery_id,
            )
            .where(
                relationship_assertions.c.id == assertion_id,
                relationship_assertions.c.tenant_id == context.tenant_id,
                relationship_assertions.c.owner_principal_id == context.principal_id,
            )
        )
        async with self._database.authorized_transaction(context) as session:
            row = (await session.execute(statement)).mappings().first()
        return None if row is None else self._to_assertion(row)

    async def save_candidates(
        self,
        context: SecurityContext,
        source: RelationshipSource,
        candidates: tuple[RelationshipCandidate, ...],
    ) -> RelationshipDiscoveryResult:
        """Compatibility helper for saving a discovery without cross-source links."""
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
        ids = tuple(UUID(generate_id()) for _ in candidates)
        return await self.save_discovery(context, source, candidates, ids, (), ())

    async def find_comparison_pool(
        self,
        context: SecurityContext,
        exclude_source: RelationshipSource,
        *,
        limit: int = MAX_CROSS_SOURCE_PAGE_SIZE,
        before_discovered_at: datetime | None = None,
        before_assertion_id: UUID | None = None,
    ) -> RelationshipAssertionPage:
        """Load one bounded owner-scoped page with a cursor to older source candidates."""
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(exclude_source, RelationshipSource):
            raise TypeError("exclude_source must be a RelationshipSource")
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise TypeError("limit must be an integer")
        if not 1 <= limit <= MAX_CROSS_SOURCE_PAGE_SIZE:
            raise ValueError(f"limit must be between 1 and {MAX_CROSS_SOURCE_PAGE_SIZE}")
        if (before_discovered_at is None) != (before_assertion_id is None):
            raise ValueError("comparison cursor fields must both be set or absent")
        if before_discovered_at is not None and before_discovered_at.utcoffset() is None:
            raise ValueError("before_discovered_at must be timezone-aware")
        if before_assertion_id is not None and not isinstance(before_assertion_id, UUID):
            raise TypeError("before_assertion_id must be a UUID")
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
                relationship_assertions.c.evidence_start,
                relationship_assertions.c.evidence_end,
                relationship_assertions.c.verification_outcome,
                relationship_assertions.c.verification_method,
                relationship_assertions.c.verification_score,
                relationship_assertions.c.valid_from,
                relationship_assertions.c.valid_to,
                relationship_assertions.c.temporal_origin,
                relationship_assertions.c.model_confidence,
                relationship_assertions.c.temporal_context,
                relationship_assertions.c.discovered_at,
                relationship_discoveries.c.source_system,
                relationship_discoveries.c.source_id,
                relationship_discoveries.c.source_locator,
                relationship_discoveries.c.source_revision_id,
                relationship_discoveries.c.source_content_digest,
            )
            .join(
                relationship_discoveries,
                relationship_discoveries.c.id == relationship_assertions.c.discovery_id,
            )
            .where(
                relationship_assertions.c.tenant_id == context.tenant_id,
                relationship_assertions.c.owner_principal_id == context.principal_id,
                not_(
                    and_(
                        relationship_discoveries.c.source_system == exclude_source.source_system,
                        relationship_discoveries.c.source_id == exclude_source.source_id,
                    )
                ),
            )
        )
        if before_discovered_at is not None and before_assertion_id is not None:
            statement = statement.where(
                or_(
                    relationship_assertions.c.discovered_at < before_discovered_at,
                    and_(
                        relationship_assertions.c.discovered_at == before_discovered_at,
                        relationship_assertions.c.id < before_assertion_id,
                    ),
                )
            )
        statement = statement.order_by(
            relationship_assertions.c.discovered_at.desc(),
            relationship_assertions.c.id.desc(),
        ).limit(limit + 1)
        async with self._database.authorized_transaction(context) as session:
            result = await session.execute(statement)
            rows = result.mappings().all()
        has_more = len(rows) > limit
        selected = rows[:limit]
        assertions = tuple(self._to_assertion(row) for row in selected)
        cursor = assertions[-1] if has_more and assertions else None
        return RelationshipAssertionPage(
            assertions,
            cursor.discovered_at if cursor else None,
            cursor.assertion_id if cursor else None,
        )

    async def find_recent_assertions(
        self,
        context: SecurityContext,
        *,
        limit: int = MAX_RELEVANCE_PAGE_SIZE,
        before_discovered_at: datetime | None = None,
        before_assertion_id: UUID | None = None,
    ) -> RelationshipAssertionPage:
        """Return one stable owner-scoped batch and cursor to older assertions."""
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise TypeError("limit must be an integer")
        if not 1 <= limit <= MAX_RELEVANCE_PAGE_SIZE:
            raise ValueError(f"limit must be between 1 and {MAX_RELEVANCE_PAGE_SIZE}")
        if (before_discovered_at is None) != (before_assertion_id is None):
            raise ValueError("assertion cursor fields must both be set or absent")
        if before_discovered_at is not None and before_discovered_at.utcoffset() is None:
            raise ValueError("before_discovered_at must be timezone-aware")
        if before_assertion_id is not None and not isinstance(before_assertion_id, UUID):
            raise TypeError("before_assertion_id must be a UUID")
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
                relationship_assertions.c.evidence_start,
                relationship_assertions.c.evidence_end,
                relationship_assertions.c.verification_outcome,
                relationship_assertions.c.verification_method,
                relationship_assertions.c.verification_score,
                relationship_assertions.c.valid_from,
                relationship_assertions.c.valid_to,
                relationship_assertions.c.temporal_origin,
                relationship_assertions.c.model_confidence,
                relationship_assertions.c.temporal_context,
                relationship_assertions.c.discovered_at,
                relationship_discoveries.c.source_system,
                relationship_discoveries.c.source_id,
                relationship_discoveries.c.source_locator,
                relationship_discoveries.c.source_revision_id,
                relationship_discoveries.c.source_content_digest,
            )
            .join(
                relationship_discoveries,
                relationship_discoveries.c.id == relationship_assertions.c.discovery_id,
            )
            .where(
                relationship_assertions.c.tenant_id == context.tenant_id,
                relationship_assertions.c.owner_principal_id == context.principal_id,
            )
        )
        if before_discovered_at is not None and before_assertion_id is not None:
            statement = statement.where(
                or_(
                    relationship_assertions.c.discovered_at < before_discovered_at,
                    and_(
                        relationship_assertions.c.discovered_at == before_discovered_at,
                        relationship_assertions.c.id < before_assertion_id,
                    ),
                )
            )
        statement = statement.order_by(
            relationship_assertions.c.discovered_at.desc(),
            relationship_assertions.c.id.desc(),
        ).limit(limit + 1)
        async with self._database.authorized_transaction(context) as session:
            result = await session.execute(statement)
            rows = result.mappings().all()
        has_more = len(rows) > limit
        selected = rows[:limit]
        assertions = tuple(self._to_assertion(row) for row in selected)
        last = assertions[-1] if has_more and assertions else None
        return RelationshipAssertionPage(
            assertions,
            last.discovered_at if last else None,
            last.assertion_id if last else None,
        )

    async def save_discovery(
        self,
        context: SecurityContext,
        source: RelationshipSource,
        candidates: tuple[RelationshipCandidate, ...],
        assertion_ids: tuple[UUID, ...],
        comparison_pool: tuple[RelationshipAssertion, ...],
        cross_source_links: tuple[CrossSourceRelationshipCandidate, ...],
    ) -> RelationshipDiscoveryResult:
        """Atomically store source candidates and model-proposed links to prior sources."""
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
        if (
            not isinstance(assertion_ids, tuple)
            or len(assertion_ids) != len(candidates)
            or not all(isinstance(item, UUID) for item in assertion_ids)
            or len(set(assertion_ids)) != len(assertion_ids)
        ):
            raise ValueError("assertion_ids must be unique UUIDs matching the candidate count")
        if not isinstance(comparison_pool, tuple) or not all(
            isinstance(item, RelationshipAssertion) for item in comparison_pool
        ):
            raise TypeError("comparison_pool must be a tuple of RelationshipAssertion values")
        if len({item.assertion_id for item in comparison_pool}) != len(comparison_pool):
            raise ValueError("comparison_pool assertion IDs must be unique across pages")
        if any(
            (item.tenant_id, item.owner_principal_id) != (context.tenant_id, context.principal_id)
            for item in comparison_pool
        ):
            raise ValueError("comparison pool must have the current owner and tenant scope")
        if any(
            (item.source.source_system, item.source.source_id)
            == (source.source_system, source.source_id)
            for item in comparison_pool
        ):
            raise ValueError("comparison pool must exclude the current source")
        if not isinstance(cross_source_links, tuple) or not all(
            isinstance(item, CrossSourceRelationshipCandidate) for item in cross_source_links
        ):
            raise TypeError("cross_source_links must be a tuple of cross-source candidates")
        prior_by_id = {item.assertion_id: item for item in comparison_pool}
        if any(
            item.left_assertion_id not in set(assertion_ids)
            or item.right_assertion_id not in prior_by_id
            for item in cross_source_links
        ):
            raise ValueError("each cross-source link must reference this discovery and its pool")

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
            discovery_time = discovery_result.scalar_one()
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
                assertion_result = await session.execute(
                    insert(relationship_assertions)
                    .values(values)
                    .returning(
                        relationship_assertions.c.id, relationship_assertions.c.discovered_at
                    )
                )
                assertion_times = {
                    row["id"]: row["discovered_at"] for row in assertion_result.mappings().all()
                }
            else:
                assertion_times = {}
            new_assertions = tuple(
                RelationshipAssertion(
                    assertion_id=assertion_id,
                    discovery_id=discovery_id,
                    tenant_id=context.tenant_id,
                    owner_principal_id=context.principal_id,
                    source=source,
                    candidate=candidate,
                    discovered_at=assertion_times[assertion_id],
                )
                for assertion_id, candidate in zip(assertion_ids, candidates, strict=True)
            )
            assertions_by_id = {
                item.assertion_id: item for item in (*comparison_pool, *new_assertions)
            }
            if cross_source_links:
                link_ids = tuple(UUID(generate_id()) for _ in cross_source_links)
                link_result = await session.execute(
                    insert(relationship_cross_source_links)
                    .values([
                        {
                            "id": link_id,
                            "tenant_id": context.tenant_id,
                            "owner_principal_id": context.principal_id,
                            "left_assertion_id": link.left_assertion_id,
                            "right_assertion_id": link.right_assertion_id,
                            "relationship": link.relationship,
                            "relationship_kind": link.relationship_kind,
                            "direction": link.direction,
                            "rationale": link.rationale,
                            "verification_outcome": "unassessed",
                            "model_confidence": link.model_confidence,
                        }
                        for link_id, link in zip(link_ids, cross_source_links, strict=True)
                    ])
                    .returning(
                        relationship_cross_source_links.c.id,
                        relationship_cross_source_links.c.discovered_at,
                    )
                )
                link_times = {
                    row["id"]: row["discovered_at"] for row in link_result.mappings().all()
                }
                persisted_links = tuple(
                    CrossSourceRelationshipLink(
                        link_id=link_id,
                        tenant_id=context.tenant_id,
                        owner_principal_id=context.principal_id,
                        left=assertions_by_id[link.left_assertion_id],
                        right=assertions_by_id[link.right_assertion_id],
                        relationship=link.relationship,
                        model_confidence=link.model_confidence,
                        discovered_at=link_times[link_id],
                        relationship_kind=link.relationship_kind,
                        direction=link.direction,
                        rationale=link.rationale,
                    )
                    for link_id, link in zip(link_ids, cross_source_links, strict=True)
                )
            else:
                persisted_links = ()
        return RelationshipDiscoveryResult(
            discovery_id, source, discovery_time, new_assertions, persisted_links
        )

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
                relationship_assertions.c.evidence_start,
                relationship_assertions.c.evidence_end,
                relationship_assertions.c.verification_outcome,
                relationship_assertions.c.verification_method,
                relationship_assertions.c.verification_score,
                relationship_assertions.c.valid_from,
                relationship_assertions.c.valid_to,
                relationship_assertions.c.temporal_origin,
                relationship_assertions.c.model_confidence,
                relationship_assertions.c.temporal_context,
                relationship_assertions.c.discovered_at,
                relationship_discoveries.c.source_system,
                relationship_discoveries.c.source_id,
                relationship_discoveries.c.source_locator,
                relationship_discoveries.c.source_revision_id,
                relationship_discoveries.c.source_content_digest,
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

    async def find_cross_source_links(
        self,
        context: SecurityContext,
        assertion_ids: tuple[UUID, ...],
        *,
        limit: int = DEFAULT_CROSS_SOURCE_LINKS,
    ) -> CrossSourceRelationshipLinkPage:
        """Return one-hop candidate links adjacent to supplied scoped assertions."""
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(assertion_ids, tuple) or not all(
            isinstance(item, UUID) for item in assertion_ids
        ):
            raise TypeError("assertion_ids must be a tuple of UUID values")
        if len(assertion_ids) > MAX_ASSERTIONS_PER_SOURCE:
            raise ValueError(f"assertion_ids may not exceed {MAX_ASSERTIONS_PER_SOURCE}")
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise TypeError("limit must be an integer")
        if not 1 <= limit <= MAX_RELATED_ASSERTIONS:
            raise ValueError(f"limit must be between 1 and {MAX_RELATED_ASSERTIONS}")
        normalized_ids = tuple(dict.fromkeys(assertion_ids))
        if not normalized_ids:
            return CrossSourceRelationshipLinkPage(())
        link_statement = (
            select(
                relationship_cross_source_links.c.id,
                relationship_cross_source_links.c.left_assertion_id,
                relationship_cross_source_links.c.right_assertion_id,
                relationship_cross_source_links.c.tenant_id,
                relationship_cross_source_links.c.owner_principal_id,
                relationship_cross_source_links.c.relationship,
                relationship_cross_source_links.c.relationship_kind,
                relationship_cross_source_links.c.direction,
                relationship_cross_source_links.c.rationale,
                relationship_cross_source_links.c.verification_outcome,
                relationship_cross_source_links.c.model_confidence,
                relationship_cross_source_links.c.discovered_at,
            )
            .where(
                relationship_cross_source_links.c.tenant_id == context.tenant_id,
                relationship_cross_source_links.c.owner_principal_id == context.principal_id,
                or_(
                    relationship_cross_source_links.c.left_assertion_id.in_(normalized_ids),
                    relationship_cross_source_links.c.right_assertion_id.in_(normalized_ids),
                ),
            )
            .order_by(
                relationship_cross_source_links.c.discovered_at.desc(),
                relationship_cross_source_links.c.id.desc(),
            )
            .limit(limit)
        )
        assertion_ids_needed: set[UUID] = set()
        async with self._database.authorized_transaction(context) as session:
            link_result = await session.execute(link_statement)
            link_rows = link_result.mappings().all()
            for row in link_rows:
                assertion_ids_needed.add(row["left_assertion_id"])
                assertion_ids_needed.add(row["right_assertion_id"])
            if assertion_ids_needed:
                assertion_statement = (
                    select(
                        relationship_assertions.c.id,
                        relationship_assertions.c.discovery_id,
                        relationship_assertions.c.tenant_id,
                        relationship_assertions.c.owner_principal_id,
                        relationship_assertions.c.subject,
                        relationship_assertions.c.predicate,
                        relationship_assertions.c.object,
                        relationship_assertions.c.evidence,
                        relationship_assertions.c.evidence_start,
                        relationship_assertions.c.evidence_end,
                        relationship_assertions.c.verification_outcome,
                        relationship_assertions.c.verification_method,
                        relationship_assertions.c.verification_score,
                        relationship_assertions.c.valid_from,
                        relationship_assertions.c.valid_to,
                        relationship_assertions.c.temporal_origin,
                        relationship_assertions.c.model_confidence,
                        relationship_assertions.c.temporal_context,
                        relationship_assertions.c.discovered_at,
                        relationship_discoveries.c.source_system,
                        relationship_discoveries.c.source_id,
                        relationship_discoveries.c.source_locator,
                        relationship_discoveries.c.source_revision_id,
                        relationship_discoveries.c.source_content_digest,
                    )
                    .join(
                        relationship_discoveries,
                        relationship_discoveries.c.id == relationship_assertions.c.discovery_id,
                    )
                    .where(
                        relationship_assertions.c.tenant_id == context.tenant_id,
                        relationship_assertions.c.owner_principal_id == context.principal_id,
                        relationship_assertions.c.id.in_(assertion_ids_needed),
                    )
                )
                assertion_result = await session.execute(assertion_statement)
                assertion_rows = {
                    row["id"]: self._to_assertion(row) for row in assertion_result.mappings().all()
                }
            else:
                assertion_rows = {}
        links = tuple(
            CrossSourceRelationshipLink(
                link_id=row["id"],
                tenant_id=row["tenant_id"],
                owner_principal_id=row["owner_principal_id"],
                left=assertion_rows[row["left_assertion_id"]],
                right=assertion_rows[row["right_assertion_id"]],
                relationship=row["relationship"],
                model_confidence=row["model_confidence"],
                discovered_at=row["discovered_at"],
                relationship_kind=row.get("relationship_kind"),
                direction=row.get("direction", "directed"),
                rationale=row.get("rationale"),
                verification_outcome=row.get("verification_outcome", "unassessed"),
            )
            for row in link_rows
        )
        return CrossSourceRelationshipLinkPage(links)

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
            source_revision_id=row.get("source_revision_id"),
            source_content_digest=row.get("source_content_digest"),
            evidence_start=row.get("evidence_start"),
            evidence_end=row.get("evidence_end"),
            verification_outcome=row.get("verification_outcome", "unassessed"),
            verification_method=row.get("verification_method"),
            verification_score=row.get("verification_score"),
            valid_from=row.get("valid_from"),
            valid_to=row.get("valid_to"),
            temporal_origin=row.get("temporal_origin"),
        )
