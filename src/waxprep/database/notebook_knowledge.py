"""PostgreSQL persistence for evidence-linked Stage 36 Notebook claims."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, func, insert, or_, select, update
from sqlalchemy.engine import RowMapping

from waxprep.database.notebook_knowledge_schema import (
    knowledge_claims,
    knowledge_decisions,
    knowledge_evidence,
    knowledge_items,
)
from waxprep.database.notebook_schema import notebook_entries, notebooks
from waxprep.database.postgres import PostgresDatabase
from waxprep.notebook import (
    NotebookEntryStatus,
    NotebookReadStatus,
    NotebookSourceReference,
)
from waxprep.notebook_knowledge import (
    KnowledgeClaimStance,
    KnowledgeClaimState,
    KnowledgeDecisionActor,
    KnowledgeEvidenceRole,
    NotebookKnowledgeClaim,
    NotebookKnowledgeClaimPage,
    NotebookKnowledgeConflictError,
    NotebookKnowledgeDecision,
    NotebookKnowledgeEvidence,
    NotebookKnowledgeItem,
    allowed_claim_transition,
)
from waxprep.security import SecurityContext

_PAGE_MAX = 20
_VISIBLE_STATES = (
    KnowledgeClaimState.CANDIDATE.value,
    KnowledgeClaimState.RETAINED.value,
    KnowledgeClaimState.DISPUTED.value,
)


class PostgresNotebookKnowledgeRepository:
    """Scope all reads/writes through authorized transactions and composite keys."""

    def __init__(self, database: PostgresDatabase) -> None:
        self._database = database

    async def create_item(
        self,
        context: SecurityContext,
        *,
        item_id: UUID,
        notebook_entry_id: UUID,
        label: str,
        item_kind: str,
    ) -> NotebookKnowledgeItem:
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(item_id, UUID) or not isinstance(notebook_entry_id, UUID):
            raise TypeError("item and Notebook entry IDs must be UUIDs")
        async with self._database.authorized_transaction(context) as session:
            await self._lock_notebook(session, context)
            entry = (
                (
                    await session.execute(
                        select(notebook_entries).where(
                            notebook_entries.c.id == notebook_entry_id,
                            notebook_entries.c.tenant_id == context.tenant_id,
                            notebook_entries.c.owner_principal_id == context.principal_id,
                            notebook_entries.c.status == NotebookEntryStatus.ACTIVE.value,
                        )
                    )
                )
                .mappings()
                .first()
            )
            if entry is None:
                raise NotebookKnowledgeConflictError(
                    "knowledge items must reference an active in-scope Notebook entry"
                )
            now = datetime.now(UTC)
            row = {
                "id": item_id,
                "notebook_id": entry["notebook_id"],
                "notebook_entry_id": notebook_entry_id,
                "tenant_id": context.tenant_id,
                "owner_principal_id": context.principal_id,
                "label": label,
                "item_kind": item_kind,
                "created_at": now,
            }
            await session.execute(insert(knowledge_items).values(**row))
            await self._touch_notebook(session, context, entry["notebook_id"])
            return NotebookKnowledgeItem(
                item_id=item_id,
                notebook_entry_id=notebook_entry_id,
                label=label,
                item_kind=item_kind,
                created_at=now,
            )

    async def propose_claim(
        self,
        context: SecurityContext,
        *,
        claim: NotebookKnowledgeClaim,
    ) -> NotebookKnowledgeClaim:
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(claim, NotebookKnowledgeClaim):
            raise TypeError("claim must be a NotebookKnowledgeClaim")
        if claim.state is not KnowledgeClaimState.CANDIDATE:
            raise ValueError("new claims must enter as candidates")
        async with self._database.authorized_transaction(context) as session:
            await self._lock_notebook(session, context)
            items = (
                (
                    await session.execute(
                        select(knowledge_items).where(
                            knowledge_items.c.id.in_((claim.subject_item_id, claim.object_item_id)),
                            knowledge_items.c.tenant_id == context.tenant_id,
                            knowledge_items.c.owner_principal_id == context.principal_id,
                        )
                    )
                )
                .mappings()
                .all()
            )
            by_id = {row["id"]: row for row in items}
            subject = by_id.get(claim.subject_item_id)
            obj = by_id.get(claim.object_item_id)
            if subject is None or obj is None or subject["notebook_id"] != obj["notebook_id"]:
                raise NotebookKnowledgeConflictError(
                    "both relationship endpoints must be in the same scoped Notebook"
                )
            entry_status = (
                (
                    await session.execute(
                        select(notebook_entries.c.id).where(
                            notebook_entries.c.id.in_((
                                subject["notebook_entry_id"],
                                obj["notebook_entry_id"],
                            )),
                            notebook_entries.c.tenant_id == context.tenant_id,
                            notebook_entries.c.owner_principal_id == context.principal_id,
                            notebook_entries.c.status == NotebookEntryStatus.ACTIVE.value,
                        )
                    )
                )
                .scalars()
                .all()
            )
            if set(entry_status) != {subject["notebook_entry_id"], obj["notebook_entry_id"]}:
                raise NotebookKnowledgeConflictError(
                    "relationship endpoints must refer to active Notebook entries"
                )
            values = {
                "id": claim.claim_id,
                "notebook_id": subject["notebook_id"],
                "tenant_id": context.tenant_id,
                "owner_principal_id": context.principal_id,
                "subject_item_id": claim.subject_item_id,
                "predicate": claim.predicate,
                "object_item_id": claim.object_item_id,
                "stance": claim.stance.value,
                "state": KnowledgeClaimState.CANDIDATE.value,
                "revision": claim.revision,
                "recorded_at": claim.recorded_at,
                "observed_at": claim.observed_at,
                "valid_from": claim.valid_from,
                "valid_until": claim.valid_until,
                "supersedes_claim_id": claim.supersedes_claim_id,
                "confidence_uncalibrated": claim.confidence_uncalibrated,
            }
            await session.execute(insert(knowledge_claims).values(**values))
            for evidence in claim.evidence:
                reference = evidence.source_reference
                await session.execute(
                    insert(knowledge_evidence).values(
                        id=uuid4(),
                        claim_id=claim.claim_id,
                        notebook_id=subject["notebook_id"],
                        tenant_id=context.tenant_id,
                        owner_principal_id=context.principal_id,
                        source_system=reference.source_system,
                        source_id=reference.source_id,
                        source_locator=reference.locator,
                        source_recorded_at=reference.source_recorded_at,
                        excerpt=evidence.excerpt,
                        role=evidence.role.value,
                    )
                )
            await self._touch_notebook(session, context, subject["notebook_id"])
            return await self._load_claim(session, context, claim.claim_id)

    async def decide_claim(
        self,
        context: SecurityContext,
        *,
        claim_id: UUID,
        expected_revision: int,
        new_state: KnowledgeClaimState,
        actor: KnowledgeDecisionActor,
        rationale: str,
        operation_id: UUID,
    ) -> tuple[NotebookKnowledgeClaim, NotebookKnowledgeDecision]:
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(claim_id, UUID) or not isinstance(operation_id, UUID):
            raise TypeError("claim_id and operation_id must be UUIDs")
        if (
            isinstance(expected_revision, bool)
            or not isinstance(expected_revision, int)
            or expected_revision < 1
        ):
            raise ValueError("expected_revision must be a positive integer")
        if not isinstance(new_state, KnowledgeClaimState):
            raise TypeError("new_state must be a KnowledgeClaimState")
        if not isinstance(actor, KnowledgeDecisionActor):
            raise TypeError("actor must be a KnowledgeDecisionActor")
        async with self._database.authorized_transaction(context) as session:
            replay = (
                (
                    await session.execute(
                        select(knowledge_decisions).where(
                            knowledge_decisions.c.operation_id == operation_id,
                            knowledge_decisions.c.tenant_id == context.tenant_id,
                            knowledge_decisions.c.owner_principal_id == context.principal_id,
                        )
                    )
                )
                .mappings()
                .first()
            )
            if replay is not None:
                if (
                    replay["claim_id"] != claim_id
                    or replay["revision"] != expected_revision + 1
                    or replay["new_state"] != new_state.value
                    or replay["actor"] != actor.value
                    or replay["rationale"] != rationale
                ):
                    raise NotebookKnowledgeConflictError(
                        "operation ID was already used for a different knowledge decision"
                    )
                claim = await self._load_claim(session, context, claim_id)
                decision = self._decision_from_row(replay)
                return claim, decision
            await self._lock_notebook(session, context)
            row = (
                (
                    await session.execute(
                        select(knowledge_claims)
                        .where(
                            knowledge_claims.c.id == claim_id,
                            knowledge_claims.c.tenant_id == context.tenant_id,
                            knowledge_claims.c.owner_principal_id == context.principal_id,
                        )
                        .with_for_update()
                    )
                )
                .mappings()
                .first()
            )
            if row is None:
                raise NotebookKnowledgeConflictError("knowledge claim is unavailable in this scope")
            if row["revision"] != expected_revision:
                raise NotebookKnowledgeConflictError("knowledge claim changed since it was read")
            previous = KnowledgeClaimState(row["state"])
            if not allowed_claim_transition(previous, new_state):
                raise NotebookKnowledgeConflictError(
                    f"claim transition from {previous.value} to {new_state.value} is not supported"
                )
            next_revision = expected_revision + 1
            decision_id = uuid4()
            decision_time = datetime.now(UTC)
            await session.execute(
                update(knowledge_claims)
                .where(
                    knowledge_claims.c.id == claim_id,
                    knowledge_claims.c.tenant_id == context.tenant_id,
                    knowledge_claims.c.owner_principal_id == context.principal_id,
                    knowledge_claims.c.revision == expected_revision,
                )
                .values(state=new_state.value, revision=next_revision)
            )
            await session.execute(
                insert(knowledge_decisions).values(
                    id=decision_id,
                    operation_id=operation_id,
                    claim_id=claim_id,
                    notebook_id=row["notebook_id"],
                    tenant_id=context.tenant_id,
                    owner_principal_id=context.principal_id,
                    revision=next_revision,
                    previous_state=previous.value,
                    new_state=new_state.value,
                    actor=actor.value,
                    rationale=rationale,
                    created_at=decision_time,
                )
            )
            await self._touch_notebook(session, context, row["notebook_id"])
            updated = await self._load_claim(session, context, claim_id)
            return updated, NotebookKnowledgeDecision(
                decision_id=decision_id,
                claim_id=claim_id,
                revision=next_revision,
                previous_state=previous,
                new_state=new_state,
                actor=actor,
                rationale=rationale,
                created_at=decision_time,
            )

    async def get_claim_by_id(
        self, context: SecurityContext, claim_id: UUID
    ) -> NotebookKnowledgeClaim | None:
        """Resolve a source-owned claim without treating it as canonical truth."""
        if not isinstance(context, SecurityContext) or not isinstance(claim_id, UUID):
            raise TypeError("trusted context and claim UUID are required")
        async with self._database.authorized_transaction(context) as session:
            subject = knowledge_items.alias("resolved_subject_item")
            obj = knowledge_items.alias("resolved_object_item")
            subject_entry = notebook_entries.alias("resolved_subject_entry")
            object_entry = notebook_entries.alias("resolved_object_entry")
            row = (
                (
                    await session.execute(
                        select(
                            knowledge_claims,
                            subject.c.label.label("subject_label"),
                            subject.c.notebook_entry_id.label("subject_notebook_entry_id"),
                            obj.c.label.label("object_label"),
                            obj.c.notebook_entry_id.label("object_notebook_entry_id"),
                        )
                        .join(
                            subject,
                            and_(
                                subject.c.id == knowledge_claims.c.subject_item_id,
                                subject.c.notebook_id == knowledge_claims.c.notebook_id,
                            ),
                        )
                        .join(
                            obj,
                            and_(
                                obj.c.id == knowledge_claims.c.object_item_id,
                                obj.c.notebook_id == knowledge_claims.c.notebook_id,
                            ),
                        )
                        .join(
                            subject_entry,
                            and_(
                                subject_entry.c.id == subject.c.notebook_entry_id,
                                subject_entry.c.notebook_id == subject.c.notebook_id,
                                subject_entry.c.tenant_id == context.tenant_id,
                                subject_entry.c.owner_principal_id == context.principal_id,
                            ),
                        )
                        .join(
                            object_entry,
                            and_(
                                object_entry.c.id == obj.c.notebook_entry_id,
                                object_entry.c.notebook_id == obj.c.notebook_id,
                                object_entry.c.tenant_id == context.tenant_id,
                                object_entry.c.owner_principal_id == context.principal_id,
                            ),
                        )
                        .where(
                            knowledge_claims.c.id == claim_id,
                            knowledge_claims.c.tenant_id == context.tenant_id,
                            knowledge_claims.c.owner_principal_id == context.principal_id,
                            knowledge_claims.c.state.in_(_VISIBLE_STATES),
                            subject_entry.c.status == NotebookEntryStatus.ACTIVE.value,
                            object_entry.c.status == NotebookEntryStatus.ACTIVE.value,
                        )
                    )
                )
                .mappings()
                .first()
            )
            if row is None:
                return None
            return await self._load_claim(session, context, claim_id, row=row)

    async def find_neighborhood(
        self,
        context: SecurityContext,
        notebook_entry_ids: tuple[UUID, ...],
        *,
        limit: int = 20,
        before_recorded_at: datetime | None = None,
        before_claim_id: UUID | None = None,
    ) -> NotebookKnowledgeClaimPage:
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(notebook_entry_ids, tuple) or not notebook_entry_ids:
            raise ValueError("notebook_entry_ids must be a non-empty tuple")
        if not all(isinstance(value, UUID) for value in notebook_entry_ids):
            raise TypeError("notebook_entry_ids must contain UUIDs")
        if len(set(notebook_entry_ids)) != len(notebook_entry_ids):
            raise ValueError("notebook_entry_ids must be unique")
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise TypeError("limit must be an integer")
        if not 1 <= limit <= _PAGE_MAX:
            raise ValueError(f"limit must be between 1 and {_PAGE_MAX}")
        if (before_recorded_at is None) != (before_claim_id is None):
            raise ValueError("claim cursor fields must both be set or absent")
        if before_recorded_at is not None and before_recorded_at.utcoffset() is None:
            raise ValueError("before_recorded_at must be timezone-aware")
        if before_claim_id is not None and not isinstance(before_claim_id, UUID):
            raise TypeError("before_claim_id must be a UUID")
        async with self._database.authorized_transaction(context) as session:
            anchor_items = (
                select(knowledge_items.c.id)
                .join(
                    notebook_entries,
                    and_(
                        notebook_entries.c.id == knowledge_items.c.notebook_entry_id,
                        notebook_entries.c.notebook_id == knowledge_items.c.notebook_id,
                        notebook_entries.c.tenant_id == knowledge_items.c.tenant_id,
                        notebook_entries.c.owner_principal_id
                        == knowledge_items.c.owner_principal_id,
                    ),
                )
                .where(
                    knowledge_items.c.notebook_entry_id.in_(notebook_entry_ids),
                    knowledge_items.c.tenant_id == context.tenant_id,
                    knowledge_items.c.owner_principal_id == context.principal_id,
                    notebook_entries.c.status == NotebookEntryStatus.ACTIVE.value,
                )
            )
            subject = knowledge_items.alias("subject_knowledge_item")
            obj = knowledge_items.alias("object_knowledge_item")
            subject_entry = notebook_entries.alias("subject_notebook_entry")
            object_entry = notebook_entries.alias("object_notebook_entry")
            statement = (
                select(
                    knowledge_claims,
                    subject.c.label.label("subject_label"),
                    subject.c.notebook_entry_id.label("subject_notebook_entry_id"),
                    obj.c.label.label("object_label"),
                    obj.c.notebook_entry_id.label("object_notebook_entry_id"),
                )
                .join(
                    subject,
                    and_(
                        subject.c.id == knowledge_claims.c.subject_item_id,
                        subject.c.notebook_id == knowledge_claims.c.notebook_id,
                    ),
                )
                .join(
                    obj,
                    and_(
                        obj.c.id == knowledge_claims.c.object_item_id,
                        obj.c.notebook_id == knowledge_claims.c.notebook_id,
                    ),
                )
                .join(
                    subject_entry,
                    and_(
                        subject_entry.c.id == subject.c.notebook_entry_id,
                        subject_entry.c.notebook_id == subject.c.notebook_id,
                        subject_entry.c.tenant_id == context.tenant_id,
                        subject_entry.c.owner_principal_id == context.principal_id,
                    ),
                )
                .join(
                    object_entry,
                    and_(
                        object_entry.c.id == obj.c.notebook_entry_id,
                        object_entry.c.notebook_id == obj.c.notebook_id,
                        object_entry.c.tenant_id == context.tenant_id,
                        object_entry.c.owner_principal_id == context.principal_id,
                    ),
                )
                .where(
                    subject_entry.c.status == NotebookEntryStatus.ACTIVE.value,
                    object_entry.c.status == NotebookEntryStatus.ACTIVE.value,
                    knowledge_claims.c.tenant_id == context.tenant_id,
                    knowledge_claims.c.owner_principal_id == context.principal_id,
                    knowledge_claims.c.state.in_(_VISIBLE_STATES),
                    or_(
                        knowledge_claims.c.subject_item_id.in_(anchor_items),
                        knowledge_claims.c.object_item_id.in_(anchor_items),
                    ),
                )
            )
            if before_recorded_at is not None and before_claim_id is not None:
                statement = statement.where(
                    or_(
                        knowledge_claims.c.recorded_at < before_recorded_at,
                        and_(
                            knowledge_claims.c.recorded_at == before_recorded_at,
                            knowledge_claims.c.id < before_claim_id,
                        ),
                    )
                )
            statement = statement.order_by(
                knowledge_claims.c.recorded_at.desc(), knowledge_claims.c.id.desc()
            ).limit(limit + 1)
            rows = (await session.execute(statement)).mappings().all()
            has_more = len(rows) > limit
            selected = rows[:limit]
            loaded_claims = []
            for row in selected:
                loaded_claims.append(await self._load_claim(session, context, row["id"], row=row))
            claims = tuple(loaded_claims)
            last = claims[-1] if has_more and claims else None
            return NotebookKnowledgeClaimPage(
                claims,
                last.recorded_at if last is not None else None,
                last.claim_id if last is not None else None,
            )

    async def _lock_notebook(self, session: Any, context: SecurityContext) -> UUID:
        """Take the aggregate lock before any endpoint/item lock for safe lifecycle races."""
        notebook_id = await session.scalar(
            select(notebooks.c.id)
            .where(
                notebooks.c.tenant_id == context.tenant_id,
                notebooks.c.owner_principal_id == context.principal_id,
            )
            .with_for_update()
        )
        if notebook_id is None:
            raise NotebookKnowledgeConflictError(
                "Notebook knowledge operations require an initialized scoped Notebook"
            )
        return UUID(str(notebook_id))

    async def _touch_notebook(
        self, session: Any, context: SecurityContext, notebook_id: UUID
    ) -> None:
        """Make the aggregate version and overview reflect knowledge-layer writes."""
        result = await session.execute(
            update(notebooks)
            .where(
                notebooks.c.id == notebook_id,
                notebooks.c.tenant_id == context.tenant_id,
                notebooks.c.owner_principal_id == context.principal_id,
            )
            .values(
                version=notebooks.c.version + 1,
                overview_status=NotebookReadStatus.STALE.value,
                updated_at=func.now(),
            )
        )
        if result.rowcount != 1:
            raise NotebookKnowledgeConflictError(
                "knowledge write could not update the scoped Notebook aggregate"
            )

    async def _load_claim(
        self,
        session: Any,
        context: SecurityContext,
        claim_id: UUID,
        *,
        row: RowMapping | None = None,
    ) -> NotebookKnowledgeClaim:
        if row is None:
            subject = knowledge_items.alias("subject_knowledge_item")
            obj = knowledge_items.alias("object_knowledge_item")
            row = (
                (
                    await session.execute(
                        select(
                            knowledge_claims,
                            subject.c.label.label("subject_label"),
                            subject.c.notebook_entry_id.label("subject_notebook_entry_id"),
                            obj.c.label.label("object_label"),
                            obj.c.notebook_entry_id.label("object_notebook_entry_id"),
                        )
                        .join(subject, subject.c.id == knowledge_claims.c.subject_item_id)
                        .join(obj, obj.c.id == knowledge_claims.c.object_item_id)
                        .where(
                            knowledge_claims.c.id == claim_id,
                            knowledge_claims.c.tenant_id == context.tenant_id,
                            knowledge_claims.c.owner_principal_id == context.principal_id,
                        )
                    )
                )
                .mappings()
                .first()
            )
            if row is None:
                raise NotebookKnowledgeConflictError("knowledge claim is unavailable in this scope")
        evidence_rows = (
            (
                await session.execute(
                    select(knowledge_evidence)
                    .where(
                        knowledge_evidence.c.claim_id == claim_id,
                        knowledge_evidence.c.tenant_id == context.tenant_id,
                        knowledge_evidence.c.owner_principal_id == context.principal_id,
                    )
                    .order_by(knowledge_evidence.c.id)
                )
            )
            .mappings()
            .all()
        )
        evidence = tuple(
            NotebookKnowledgeEvidence(
                NotebookSourceReference(
                    source_system=e["source_system"],
                    source_id=e["source_id"],
                    locator=e["source_locator"],
                    source_recorded_at=e["source_recorded_at"],
                ),
                excerpt=e["excerpt"],
                role=KnowledgeEvidenceRole(e["role"]),
            )
            for e in evidence_rows
        )
        return NotebookKnowledgeClaim(
            claim_id=row["id"],
            subject_item_id=row["subject_item_id"],
            predicate=row["predicate"],
            object_item_id=row["object_item_id"],
            stance=KnowledgeClaimStance(row["stance"]),
            state=KnowledgeClaimState(row["state"]),
            evidence=evidence,
            recorded_at=row["recorded_at"],
            revision=row["revision"],
            observed_at=row["observed_at"],
            valid_from=row["valid_from"],
            valid_until=row["valid_until"],
            supersedes_claim_id=row["supersedes_claim_id"],
            confidence_uncalibrated=row["confidence_uncalibrated"],
            subject_label=row["subject_label"],
            object_label=row["object_label"],
            subject_notebook_entry_id=row["subject_notebook_entry_id"],
            object_notebook_entry_id=row["object_notebook_entry_id"],
        )

    @staticmethod
    def _decision_from_row(row: RowMapping) -> NotebookKnowledgeDecision:
        return NotebookKnowledgeDecision(
            decision_id=row["id"],
            claim_id=row["claim_id"],
            revision=row["revision"],
            previous_state=KnowledgeClaimState(row["previous_state"]),
            new_state=KnowledgeClaimState(row["new_state"]),
            actor=KnowledgeDecisionActor(row["actor"]),
            rationale=row["rationale"],
            created_at=row["created_at"],
        )


__all__ = ["PostgresNotebookKnowledgeRepository"]
