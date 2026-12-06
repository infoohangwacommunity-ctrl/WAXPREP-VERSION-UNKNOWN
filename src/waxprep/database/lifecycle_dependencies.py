"""Read-only Stage 28 impact discovery for Stage 33B source-derived records."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import or_, select

from waxprep.database.notebook_knowledge_schema import knowledge_evidence
from waxprep.database.postgres import PostgresDatabase
from waxprep.database.relationship_discovery_infrastructure_schema import (
    relationship_discovery_outbox,
    relationship_discovery_runs,
    relationship_entity_match_candidates,
    relationship_entity_mentions,
)
from waxprep.database.relationship_discovery_schema import (
    relationship_assertions,
    relationship_cross_source_links,
    relationship_discoveries,
)
from waxprep.relationship_discovery_infrastructure import (
    DiscoveryInfrastructureError,
    LifecycleDependency,
    LifecycleDependencyPort,
    SourceRevision,
)
from waxprep.security import SecurityContext

MAX_LIFECYCLE_DEPENDENCIES = 5_000


class PostgresLifecycleDependencyRepository(LifecycleDependencyPort):
    """Enumerate scoped impact; never executes policy, deletion or propagation."""

    def __init__(self, database: PostgresDatabase) -> None:
        self._database = database

    async def find_dependencies(
        self, context: SecurityContext, revision: SourceRevision
    ) -> tuple[LifecycleDependency, ...]:
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(revision, SourceRevision):
            raise TypeError("revision must be a SourceRevision")
        source = revision.source
        async with self._database.authorized_transaction(context) as session:
            run_rows = (
                (
                    await session.execute(
                        select(relationship_discovery_runs.c.id)
                        .where(
                            relationship_discovery_runs.c.tenant_id == context.tenant_id,
                            relationship_discovery_runs.c.owner_principal_id
                            == context.principal_id,
                            relationship_discovery_runs.c.source_system == source.source_system,
                            relationship_discovery_runs.c.source_id == source.source_id,
                            relationship_discovery_runs.c.source_revision_id
                            == revision.revision_id,
                        )
                        .limit(MAX_LIFECYCLE_DEPENDENCIES + 1)
                    )
                )
                .scalars()
                .all()
            )
            outbox_rows = (
                (
                    await session.execute(
                        select(relationship_discovery_outbox.c.event_id)
                        .where(
                            relationship_discovery_outbox.c.tenant_id == context.tenant_id,
                            relationship_discovery_outbox.c.owner_principal_id
                            == context.principal_id,
                            relationship_discovery_outbox.c.source_system == source.source_system,
                            relationship_discovery_outbox.c.source_id == source.source_id,
                            relationship_discovery_outbox.c.source_revision_id
                            == revision.revision_id,
                        )
                        .limit(MAX_LIFECYCLE_DEPENDENCIES + 1)
                    )
                )
                .scalars()
                .all()
            )
            discovery_rows = (
                (
                    await session.execute(
                        select(
                            relationship_discoveries.c.id,
                            relationship_discoveries.c.source_revision_id,
                            relationship_discoveries.c.discovery_run_id,
                        )
                        .where(
                            relationship_discoveries.c.tenant_id == context.tenant_id,
                            relationship_discoveries.c.owner_principal_id == context.principal_id,
                            relationship_discoveries.c.source_system == source.source_system,
                            relationship_discoveries.c.source_id == source.source_id,
                            or_(
                                relationship_discoveries.c.source_revision_id
                                == revision.revision_id,
                                relationship_discoveries.c.source_revision_id.is_(None),
                            ),
                        )
                        .limit(MAX_LIFECYCLE_DEPENDENCIES + 1)
                    )
                )
                .mappings()
                .all()
            )
            discovery_ids = tuple(row["id"] for row in discovery_rows)
            if discovery_ids:
                assertion_rows = (
                    (
                        await session.execute(
                            select(
                                relationship_assertions.c.id, relationship_assertions.c.discovery_id
                            )
                            .where(
                                relationship_assertions.c.tenant_id == context.tenant_id,
                                relationship_assertions.c.owner_principal_id
                                == context.principal_id,
                                relationship_assertions.c.discovery_id.in_(discovery_ids),
                            )
                            .limit(MAX_LIFECYCLE_DEPENDENCIES + 1)
                        )
                    )
                    .mappings()
                    .all()
                )
            else:
                assertion_rows = []
            assertion_ids = tuple(row["id"] for row in assertion_rows)
            if assertion_ids:
                link_rows = (
                    (
                        await session.execute(
                            select(
                                relationship_cross_source_links.c.id,
                                relationship_cross_source_links.c.discovery_run_id,
                            )
                            .where(
                                relationship_cross_source_links.c.tenant_id == context.tenant_id,
                                relationship_cross_source_links.c.owner_principal_id
                                == context.principal_id,
                                or_(
                                    relationship_cross_source_links.c.left_assertion_id.in_(
                                        assertion_ids
                                    ),
                                    relationship_cross_source_links.c.right_assertion_id.in_(
                                        assertion_ids
                                    ),
                                ),
                            )
                            .limit(MAX_LIFECYCLE_DEPENDENCIES + 1)
                        )
                    )
                    .mappings()
                    .all()
                )
                mention_rows = (
                    (
                        await session.execute(
                            select(relationship_entity_mentions.c.id)
                            .where(
                                relationship_entity_mentions.c.tenant_id == context.tenant_id,
                                relationship_entity_mentions.c.owner_principal_id
                                == context.principal_id,
                                relationship_entity_mentions.c.assertion_id.in_(assertion_ids),
                            )
                            .limit(MAX_LIFECYCLE_DEPENDENCIES + 1)
                        )
                    )
                    .scalars()
                    .all()
                )
                evidence_rows = (
                    (
                        await session.execute(
                            select(
                                knowledge_evidence.c.id,
                                knowledge_evidence.c.claim_id,
                                knowledge_evidence.c.source_id,
                            )
                            .where(
                                knowledge_evidence.c.tenant_id == context.tenant_id,
                                knowledge_evidence.c.owner_principal_id == context.principal_id,
                                knowledge_evidence.c.source_system == "relationship_discovery",
                                knowledge_evidence.c.source_id.in_(
                                    tuple(str(item) for item in assertion_ids)
                                ),
                            )
                            .limit(MAX_LIFECYCLE_DEPENDENCIES + 1)
                        )
                    )
                    .mappings()
                    .all()
                )
            else:
                link_rows = []
                mention_rows = []
                evidence_rows = []
            mention_ids = tuple(mention_rows)
            if mention_ids:
                match_rows = (
                    (
                        await session.execute(
                            select(relationship_entity_match_candidates.c.id)
                            .where(
                                relationship_entity_match_candidates.c.tenant_id
                                == context.tenant_id,
                                relationship_entity_match_candidates.c.owner_principal_id
                                == context.principal_id,
                                or_(
                                    relationship_entity_match_candidates.c.left_mention_id.in_(
                                        mention_ids
                                    ),
                                    relationship_entity_match_candidates.c.right_mention_id.in_(
                                        mention_ids
                                    ),
                                ),
                            )
                            .limit(MAX_LIFECYCLE_DEPENDENCIES + 1)
                        )
                    )
                    .scalars()
                    .all()
                )
            else:
                match_rows = []
        all_counts = (
            len(run_rows)
            + len(outbox_rows)
            + len(discovery_rows)
            + len(assertion_rows)
            + len(link_rows)
            + len(mention_rows)
            + len(match_rows)
            + 2 * len(evidence_rows)
        )
        if all_counts > MAX_LIFECYCLE_DEPENDENCIES or any(
            len(items) > MAX_LIFECYCLE_DEPENDENCIES
            for items in (
                run_rows,
                outbox_rows,
                discovery_rows,
                assertion_rows,
                link_rows,
                mention_rows,
                match_rows,
                evidence_rows,
            )
        ):
            raise DiscoveryInfrastructureError(
                "lifecycle dependency set exceeds the bounded enumeration limit"
            )
        dependencies: list[LifecycleDependency] = []
        for run_id in run_rows:
            dependencies.append(_dependency(context, revision, "discovery_run", run_id, run_id))
        for event_id in outbox_rows:
            dependencies.append(_dependency(context, revision, "source_event", event_id, None))
        for row in discovery_rows:
            dependencies.append(
                _dependency(
                    context,
                    revision,
                    "discovery_record"
                    if row["source_revision_id"]
                    else "unversioned_discovery_record",
                    row["id"],
                    row["discovery_run_id"],
                )
            )
        discovery_run_by_id = {row["id"]: row.get("discovery_run_id") for row in discovery_rows}
        for row in assertion_rows:
            dependencies.append(
                _dependency(
                    context,
                    revision,
                    "relationship_assertion",
                    row["id"],
                    discovery_run_by_id.get(row["discovery_id"]),
                )
            )
        for row in link_rows:
            dependencies.append(
                _dependency(
                    context, revision, "relationship_link", row["id"], row["discovery_run_id"]
                )
            )
        for mention_id in mention_rows:
            dependencies.append(_dependency(context, revision, "entity_mention", mention_id, None))
        for match_id in match_rows:
            dependencies.append(
                _dependency(context, revision, "entity_match_candidate", match_id, None)
            )
        for row in evidence_rows:
            dependencies.append(
                _dependency(context, revision, "notebook_knowledge_evidence", row["id"], None)
            )
            dependencies.append(
                _dependency(context, revision, "notebook_knowledge_claim", row["claim_id"], None)
            )
        return tuple(
            sorted(dependencies, key=lambda item: (item.dependent_kind, str(item.dependent_id)))
        )


def _dependency(
    context: SecurityContext,
    revision: SourceRevision,
    kind: str,
    dependent_id: UUID,
    run_id: UUID | None,
) -> LifecycleDependency:
    return LifecycleDependency(
        source_revision=revision,
        dependent_kind=kind,
        dependent_id=dependent_id,
        derivation_run_id=run_id,
        owner_principal_id=context.principal_id,
        tenant_id=context.tenant_id,
    )
