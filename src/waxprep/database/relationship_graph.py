"""Owner-scoped PostgreSQL adjacency adapter for bounded Stage 33B graph reads."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import or_, select
from sqlalchemy.engine import RowMapping

from waxprep.database.postgres import PostgresDatabase
from waxprep.database.relationship_discovery_schema import (
    relationship_assertions,
    relationship_cross_source_links,
    relationship_discoveries,
)
from waxprep.relationship_discovery import (
    CrossSourceRelationshipLink,
    RelationshipAssertion,
    RelationshipCandidate,
    RelationshipSource,
)
from waxprep.relationship_discovery_infrastructure import (
    AdjacentLinkPage,
    GraphDirection,
    RelationshipGraphRepository,
)
from waxprep.security import SecurityContext


class _GraphLinkRow(BaseModel):
    """Strict typed projection of one scoped edge and its two owner records."""

    model_config = ConfigDict(extra="ignore", strict=True)

    id: UUID
    left_assertion_id: UUID
    right_assertion_id: UUID
    tenant_id: UUID
    owner_principal_id: UUID
    relationship: str
    relationship_kind: str | None
    direction: str
    rationale: str | None
    verification_outcome: str
    model_confidence: float
    discovered_at: datetime
    left_discovery_id: UUID
    left_subject: str
    left_predicate: str
    left_object: str
    left_evidence: str
    left_confidence: float
    left_temporal_context: str | None
    left_discovered_at: datetime
    left_source_system: str
    left_source_id: UUID
    left_source_locator: str | None
    right_discovery_id: UUID
    right_subject: str
    right_predicate: str
    right_object: str
    right_evidence: str
    right_confidence: float
    right_temporal_context: str | None
    right_discovered_at: datetime
    right_source_system: str
    right_source_id: UUID
    right_source_locator: str | None


class PostgresRelationshipGraphRepository(RelationshipGraphRepository):
    """Fetch one bounded layer; never uses unscoped recursion or source-label authority."""

    def __init__(self, database: PostgresDatabase) -> None:
        self._database = database

    async def find_adjacent_links(
        self,
        context: SecurityContext,
        assertion_id: UUID,
        direction: GraphDirection,
        *,
        relationship_types: tuple[str, ...] | None,
        source_systems: tuple[str, ...] | None,
        limit: int,
    ) -> AdjacentLinkPage:
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(assertion_id, UUID):
            raise TypeError("assertion_id must be a UUID")
        if not isinstance(direction, GraphDirection):
            raise TypeError("direction must be a GraphDirection")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 51:
            raise ValueError("limit must be between 1 and 51")
        left_assertion = relationship_assertions.alias("graph_left_assertion")
        right_assertion = relationship_assertions.alias("graph_right_assertion")
        left_discovery = relationship_discoveries.alias("graph_left_discovery")
        right_discovery = relationship_discoveries.alias("graph_right_discovery")
        statement = (
            select(
                relationship_cross_source_links,
                left_assertion.c.discovery_id.label("left_discovery_id"),
                left_assertion.c.subject.label("left_subject"),
                left_assertion.c.predicate.label("left_predicate"),
                left_assertion.c.object.label("left_object"),
                left_assertion.c.evidence.label("left_evidence"),
                left_assertion.c.model_confidence.label("left_confidence"),
                left_assertion.c.temporal_context.label("left_temporal_context"),
                left_assertion.c.discovered_at.label("left_discovered_at"),
                left_discovery.c.source_system.label("left_source_system"),
                left_discovery.c.source_id.label("left_source_id"),
                left_discovery.c.source_locator.label("left_source_locator"),
                right_assertion.c.discovery_id.label("right_discovery_id"),
                right_assertion.c.subject.label("right_subject"),
                right_assertion.c.predicate.label("right_predicate"),
                right_assertion.c.object.label("right_object"),
                right_assertion.c.evidence.label("right_evidence"),
                right_assertion.c.model_confidence.label("right_confidence"),
                right_assertion.c.temporal_context.label("right_temporal_context"),
                right_assertion.c.discovered_at.label("right_discovered_at"),
                right_discovery.c.source_system.label("right_source_system"),
                right_discovery.c.source_id.label("right_source_id"),
                right_discovery.c.source_locator.label("right_source_locator"),
            )
            .join(
                left_assertion,
                left_assertion.c.id == relationship_cross_source_links.c.left_assertion_id,
            )
            .join(
                right_assertion,
                right_assertion.c.id == relationship_cross_source_links.c.right_assertion_id,
            )
            .join(left_discovery, left_discovery.c.id == left_assertion.c.discovery_id)
            .join(right_discovery, right_discovery.c.id == right_assertion.c.discovery_id)
            .where(
                relationship_cross_source_links.c.tenant_id == context.tenant_id,
                relationship_cross_source_links.c.owner_principal_id == context.principal_id,
                left_assertion.c.tenant_id == context.tenant_id,
                left_assertion.c.owner_principal_id == context.principal_id,
                right_assertion.c.tenant_id == context.tenant_id,
                right_assertion.c.owner_principal_id == context.principal_id,
            )
        )
        if direction is GraphDirection.OUTGOING:
            statement = statement.where(
                relationship_cross_source_links.c.left_assertion_id == assertion_id
            )
        elif direction is GraphDirection.INCOMING:
            statement = statement.where(
                relationship_cross_source_links.c.right_assertion_id == assertion_id
            )
        else:
            statement = statement.where(
                or_(
                    relationship_cross_source_links.c.left_assertion_id == assertion_id,
                    relationship_cross_source_links.c.right_assertion_id == assertion_id,
                )
            )
        if relationship_types:
            statement = statement.where(
                relationship_cross_source_links.c.relationship_kind.in_(relationship_types)
            )
        if source_systems:
            statement = statement.where(
                or_(
                    left_discovery.c.source_system.in_(source_systems),
                    right_discovery.c.source_system.in_(source_systems),
                )
            )
        statement = statement.order_by(
            relationship_cross_source_links.c.discovered_at.desc(),
            relationship_cross_source_links.c.id.desc(),
        ).limit(limit + 1)
        async with self._database.authorized_transaction(context) as session:
            rows = (await session.execute(statement)).mappings().all()
        has_more = len(rows) > limit
        selected = rows[:limit]
        links = tuple(self._link_from_row(row, context) for row in selected)
        return AdjacentLinkPage(links, has_more)

    @staticmethod
    def _link_from_row(row: RowMapping, context: SecurityContext) -> CrossSourceRelationshipLink:
        record = _GraphLinkRow.model_validate(dict(row))

        def assertion(prefix: str, assertion_id: UUID) -> RelationshipAssertion:
            return RelationshipAssertion(
                assertion_id=assertion_id,
                discovery_id=getattr(record, f"{prefix}_discovery_id"),
                tenant_id=context.tenant_id,
                owner_principal_id=context.principal_id,
                source=RelationshipSource(
                    getattr(record, f"{prefix}_source_system"),
                    getattr(record, f"{prefix}_source_id"),
                    getattr(record, f"{prefix}_source_locator"),
                ),
                candidate=RelationshipCandidate(
                    subject=getattr(record, f"{prefix}_subject"),
                    predicate=getattr(record, f"{prefix}_predicate"),
                    object=getattr(record, f"{prefix}_object"),
                    evidence=getattr(record, f"{prefix}_evidence"),
                    model_confidence=getattr(record, f"{prefix}_confidence"),
                    temporal_context=getattr(record, f"{prefix}_temporal_context"),
                ),
                discovered_at=getattr(record, f"{prefix}_discovered_at"),
            )

        return CrossSourceRelationshipLink(
            link_id=record.id,
            tenant_id=context.tenant_id,
            owner_principal_id=context.principal_id,
            left=assertion("left", record.left_assertion_id),
            right=assertion("right", record.right_assertion_id),
            relationship=record.relationship,
            model_confidence=record.model_confidence,
            discovered_at=record.discovered_at,
            relationship_kind=record.relationship_kind,
            direction=record.direction,
            rationale=record.rationale,
            verification_outcome=record.verification_outcome,
        )
