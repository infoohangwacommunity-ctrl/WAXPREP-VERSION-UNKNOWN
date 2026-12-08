"""PostgreSQL persistence for durable, staged Stage 33B discovery runs."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import case, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping

from waxprep.database.postgres import PostgresDatabase
from waxprep.database.relationship_discovery_infrastructure_schema import (
    relationship_discovery_run_batches,
    relationship_discovery_runs,
)
from waxprep.database.relationship_discovery_schema import (
    relationship_assertions,
    relationship_cross_source_links,
    relationship_discoveries,
)
from waxprep.relationship_discovery import RelationshipCandidate, RelationshipSource
from waxprep.relationship_discovery_infrastructure import (
    AssertionAssessment,
    ComparisonBatch,
    DiscoveryCheckpoint,
    DiscoveryInfrastructureError,
    DiscoveryRun,
    DiscoveryRunKey,
    DiscoveryRunRepository,
    DiscoveryRunState,
    EvidenceSpan,
    ModelExecutionProvenance,
    SourceRevision,
)
from waxprep.security import SecurityContext


class PostgresDiscoveryRunRepository(DiscoveryRunRepository):
    """RLS-scoped idempotent run store with atomic batches and publication."""

    def __init__(self, database: PostgresDatabase) -> None:
        self._database = database

    async def create_or_get_run(
        self, context: SecurityContext, key: DiscoveryRunKey
    ) -> DiscoveryRun:
        _validate_context(context)
        if not isinstance(key, DiscoveryRunKey):
            raise TypeError("key must be a DiscoveryRunKey")
        revision = key.revision
        async with self._database.authorized_transaction(context) as session:
            await session.execute(
                pg_insert(relationship_discovery_runs)
                .values(
                    id=uuid4(),
                    tenant_id=context.tenant_id,
                    owner_principal_id=context.principal_id,
                    source_system=revision.source.source_system,
                    source_id=revision.source.source_id,
                    source_locator=revision.source.source_locator,
                    source_revision_id=revision.revision_id,
                    source_content_digest=revision.content_digest,
                    source_type=revision.source_type,
                    source_occurred_at=revision.occurred_at,
                    source_created_at=revision.source_created_at,
                    source_modified_at=revision.source_modified_at,
                    idempotency_key=key.idempotency_key,
                    pipeline_version=key.pipeline_version,
                    status=DiscoveryRunState.QUEUED.value,
                    checkpoint=_checkpoint_json(DiscoveryCheckpoint(DiscoveryRunState.QUEUED)),
                )
                .on_conflict_do_nothing(constraint="uq_relationship_discovery_run_idempotency")
            )
            row = (
                (
                    await session.execute(
                        select(relationship_discovery_runs).where(
                            relationship_discovery_runs.c.tenant_id == context.tenant_id,
                            relationship_discovery_runs.c.owner_principal_id
                            == context.principal_id,
                            relationship_discovery_runs.c.idempotency_key == key.idempotency_key,
                        )
                    )
                )
                .mappings()
                .one()
            )
        run = self._to_run(row)
        if run.key != key:
            raise DiscoveryInfrastructureError(
                "idempotency key was already used for a different source revision or pipeline"
            )
        return run

    async def claim_run(
        self, context: SecurityContext, run_id: UUID, *, lease_seconds: int
    ) -> DiscoveryRun | None:
        _validate_context(context)
        _validate_run_id(run_id)
        if (
            isinstance(lease_seconds, bool)
            or not isinstance(lease_seconds, int)
            or not 1 <= lease_seconds <= 3_600
        ):
            raise ValueError("lease_seconds must be between 1 and 3600")
        now = func.now()
        lease_token = uuid4()
        async with self._database.authorized_transaction(context) as session:
            row = (
                (
                    await session.execute(
                        update(relationship_discovery_runs)
                        .where(
                            relationship_discovery_runs.c.id == run_id,
                            relationship_discovery_runs.c.tenant_id == context.tenant_id,
                            relationship_discovery_runs.c.owner_principal_id
                            == context.principal_id,
                            relationship_discovery_runs.c.status.in_(
                                tuple(
                                    state.value
                                    for state in (
                                        DiscoveryRunState.QUEUED,
                                        DiscoveryRunState.EXTRACTING,
                                        DiscoveryRunState.COMPARING,
                                        DiscoveryRunState.PARTIAL,
                                        DiscoveryRunState.FAILED,
                                        DiscoveryRunState.READY_TO_PUBLISH,
                                    )
                                )
                            ),
                            (relationship_discovery_runs.c.lease_expires_at.is_(None))
                            | (relationship_discovery_runs.c.lease_expires_at <= now),
                        )
                        .values(
                            status=case(
                                (
                                    relationship_discovery_runs.c.checkpoint["stage"].astext.in_((
                                        DiscoveryRunState.QUEUED.value,
                                        DiscoveryRunState.EXTRACTING.value,
                                    )),
                                    DiscoveryRunState.EXTRACTING.value,
                                ),
                                (
                                    relationship_discovery_runs.c.checkpoint["stage"].astext
                                    == DiscoveryRunState.READY_TO_PUBLISH.value,
                                    DiscoveryRunState.READY_TO_PUBLISH.value,
                                ),
                                else_=DiscoveryRunState.COMPARING.value,
                            ),
                            lease_expires_at=now + timedelta(seconds=lease_seconds),
                            lease_token=lease_token,
                            updated_at=now,
                        )
                        .returning(relationship_discovery_runs)
                    )
                )
                .mappings()
                .first()
            )
        return None if row is None else self._to_run(row)

    async def renew_run_lease(
        self,
        context: SecurityContext,
        run_id: UUID,
        *,
        lease_token: UUID,
        lease_seconds: int,
    ) -> bool:
        _validate_context(context)
        _validate_run_id(run_id)
        _validate_lease_token(lease_token)
        if (
            isinstance(lease_seconds, bool)
            or not isinstance(lease_seconds, int)
            or not 1 <= lease_seconds <= 3_600
        ):
            raise ValueError("lease_seconds must be between 1 and 3600")
        async with self._database.authorized_transaction(context) as session:
            result = await session.execute(
                update(relationship_discovery_runs)
                .where(
                    relationship_discovery_runs.c.id == run_id,
                    relationship_discovery_runs.c.tenant_id == context.tenant_id,
                    relationship_discovery_runs.c.owner_principal_id == context.principal_id,
                    relationship_discovery_runs.c.lease_token == lease_token,
                    relationship_discovery_runs.c.lease_expires_at > func.now(),
                    relationship_discovery_runs.c.status.in_((
                        DiscoveryRunState.EXTRACTING.value,
                        DiscoveryRunState.COMPARING.value,
                        DiscoveryRunState.PARTIAL.value,
                        DiscoveryRunState.READY_TO_PUBLISH.value,
                    )),
                )
                .values(
                    lease_expires_at=func.now() + timedelta(seconds=lease_seconds),
                    updated_at=func.now(),
                )
            )
            return bool(result.rowcount)

    async def load_staged_candidates(
        self, context: SecurityContext, run_id: UUID
    ) -> tuple[RelationshipCandidate, ...]:
        row = await self._load_row(context, run_id)
        return tuple(_candidate_from_json(item["candidate"]) for item in row["staged_candidates"])

    async def save_extraction(
        self,
        context: SecurityContext,
        run_id: UUID,
        candidates: tuple[RelationshipCandidate, ...],
        evidence_spans: tuple[EvidenceSpan, ...],
        assessments: tuple[AssertionAssessment, ...],
        provenance: ModelExecutionProvenance,
        *,
        lease_token: UUID,
    ) -> DiscoveryRun:
        _validate_context(context)
        _validate_run_id(run_id)
        _validate_lease_token(lease_token)
        if (
            not isinstance(candidates, tuple)
            or not isinstance(evidence_spans, tuple)
            or not isinstance(assessments, tuple)
            or not (len(candidates) == len(evidence_spans) == len(assessments))
            or not isinstance(provenance, ModelExecutionProvenance)
        ):
            raise TypeError("candidate, evidence, assessment and provenance values must align")
        if not all(isinstance(item, RelationshipCandidate) for item in candidates):
            raise TypeError("candidates must be RelationshipCandidate values")
        if not all(isinstance(item, EvidenceSpan) for item in evidence_spans):
            raise TypeError("evidence_spans must be EvidenceSpan values")
        if not all(isinstance(item, AssertionAssessment) for item in assessments):
            raise TypeError("assessments must be AssertionAssessment values")
        staged = [
            {
                "assertion_id": str(uuid4()),
                "candidate": _candidate_json(candidate),
                "evidence": _evidence_json(span),
                "assessment": _assessment_json(assessment),
            }
            for candidate, span, assessment in zip(
                candidates, evidence_spans, assessments, strict=True
            )
        ]
        async with self._database.authorized_transaction(context) as session:
            row = (
                (
                    await session.execute(
                        select(relationship_discovery_runs)
                        .where(
                            relationship_discovery_runs.c.id == run_id,
                            relationship_discovery_runs.c.tenant_id == context.tenant_id,
                            relationship_discovery_runs.c.owner_principal_id
                            == context.principal_id,
                        )
                        .with_for_update()
                    )
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                raise DiscoveryInfrastructureError("discovery run is unavailable")
            _assert_current_lease(row, lease_token)
            current = self._to_run(row)
            if current.staged_assertion_ids:
                return current
            next_stage = (
                DiscoveryRunState.READY_TO_PUBLISH
                if not candidates
                else DiscoveryRunState.COMPARING
            )
            checkpoint = DiscoveryCheckpoint(next_stage)
            result = await session.execute(
                update(relationship_discovery_runs)
                .where(relationship_discovery_runs.c.id == run_id)
                .values(
                    staged_candidates=staged,
                    provenance=_provenance_json(provenance),
                    status=next_stage.value,
                    checkpoint=_checkpoint_json(checkpoint),
                    updated_at=func.now(),
                )
                .returning(relationship_discovery_runs)
            )
            updated = result.mappings().one()
        return self._to_run(updated)

    async def save_comparison_batch(
        self,
        context: SecurityContext,
        run_id: UUID,
        batch: ComparisonBatch,
        *,
        lease_token: UUID,
    ) -> DiscoveryRun:
        _validate_context(context)
        _validate_run_id(run_id)
        _validate_lease_token(lease_token)
        if not isinstance(batch, ComparisonBatch):
            raise TypeError("batch must be a ComparisonBatch")
        async with self._database.authorized_transaction(context) as session:
            row = (
                (
                    await session.execute(
                        select(relationship_discovery_runs)
                        .where(
                            relationship_discovery_runs.c.id == run_id,
                            relationship_discovery_runs.c.tenant_id == context.tenant_id,
                            relationship_discovery_runs.c.owner_principal_id
                            == context.principal_id,
                        )
                        .with_for_update()
                    )
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                raise DiscoveryInfrastructureError("discovery run is unavailable")
            _assert_current_lease(row, lease_token)
            run = self._to_run(row)
            checkpoint = run.checkpoint
            if batch.batch_index < checkpoint.completed_batches:
                return run
            if batch.batch_index != checkpoint.completed_batches:
                raise DiscoveryInfrastructureError(
                    "comparison batch index skipped durable progress"
                )
            if batch.input_cursor != checkpoint.comparison_cursor:
                raise DiscoveryInfrastructureError(
                    "comparison batch cursor does not match checkpoint"
                )
            ordered_staged_ids = run.staged_assertion_ids
            staged_ids = set(ordered_staged_ids)
            if not staged_ids.intersection(batch.input_assertion_ids):
                raise DiscoveryInfrastructureError(
                    "comparison omitted this run's candidate assertions"
                )
            next_batch_count = checkpoint.completed_batches + 1
            if next_batch_count > len(ordered_staged_ids):
                raise DiscoveryInfrastructureError(
                    "comparison contains more batches than this run has staged candidates"
                )
            expected_target = ordered_staged_ids[checkpoint.completed_batches]
            if expected_target not in batch.input_assertion_ids:
                raise DiscoveryInfrastructureError(
                    "comparison batch omitted its staged candidate target"
                )
            expected_complete = next_batch_count == len(ordered_staged_ids)
            if batch.complete is not expected_complete:
                raise DiscoveryInfrastructureError(
                    "comparison completion does not match staged candidate exhaustion"
                )
            prior_ids = set(batch.input_assertion_ids) - staged_ids
            if prior_ids:
                prior_rows = (
                    (
                        await session.execute(
                            select(
                                relationship_assertions.c.id,
                                relationship_discoveries.c.source_system,
                                relationship_discoveries.c.source_id,
                            )
                            .join(
                                relationship_discoveries,
                                relationship_discoveries.c.id
                                == relationship_assertions.c.discovery_id,
                            )
                            .where(
                                relationship_assertions.c.id.in_(prior_ids),
                                relationship_assertions.c.tenant_id == context.tenant_id,
                                relationship_assertions.c.owner_principal_id
                                == context.principal_id,
                            )
                        )
                    )
                    .mappings()
                    .all()
                )
                if {item["id"] for item in prior_rows} != prior_ids:
                    raise DiscoveryInfrastructureError(
                        "comparison includes an unavailable prior assertion"
                    )
                source = run.key.revision.source
                if any(
                    (item["source_system"], item["source_id"])
                    == (source.source_system, source.source_id)
                    for item in prior_rows
                ):
                    raise DiscoveryInfrastructureError(
                        "comparison prior assertions must belong to distinct sources"
                    )
            link_values = [
                {
                    "left_assertion_id": str(link.left_assertion_id),
                    "right_assertion_id": str(link.right_assertion_id),
                    "relationship": link.relationship,
                    "relationship_kind": getattr(link, "relationship_kind", None),
                    "direction": getattr(link, "direction", "directed"),
                    "rationale": getattr(link, "rationale", None),
                    "model_confidence": link.model_confidence,
                }
                for link in batch.links
            ]
            await session.execute(
                insert(relationship_discovery_run_batches).values(
                    run_id=run_id,
                    batch_index=batch.batch_index,
                    tenant_id=context.tenant_id,
                    owner_principal_id=context.principal_id,
                    input_cursor=batch.input_cursor,
                    output_cursor=batch.next_cursor,
                    input_assertion_ids=[str(item) for item in batch.input_assertion_ids],
                    links=link_values,
                    complete=batch.complete,
                )
            )
            next_checkpoint = DiscoveryCheckpoint(
                stage=(
                    DiscoveryRunState.READY_TO_PUBLISH
                    if batch.complete
                    else DiscoveryRunState.COMPARING
                ),
                comparison_cursor=batch.next_cursor,
                completed_batches=checkpoint.completed_batches + 1,
                compared_candidates=checkpoint.compared_candidates + len(batch.input_assertion_ids),
                generated_links=checkpoint.generated_links + len(batch.links),
            )
            result = await session.execute(
                update(relationship_discovery_runs)
                .where(relationship_discovery_runs.c.id == run_id)
                .values(
                    status=next_checkpoint.stage.value,
                    checkpoint=_checkpoint_json(next_checkpoint),
                    comparison_pages=checkpoint.completed_batches + 1,
                    compared_candidates=next_checkpoint.compared_candidates,
                    staged_links=next_checkpoint.generated_links,
                    updated_at=func.now(),
                )
                .returning(relationship_discovery_runs)
            )
            updated = result.mappings().one()
        return self._to_run(updated)

    async def mark_run_partial(
        self, context: SecurityContext, run_id: UUID, *, reason: str, lease_token: UUID
    ) -> DiscoveryRun:
        _validate_context(context)
        _validate_run_id(run_id)
        _bounded_text(reason, "reason", 128)
        _validate_lease_token(lease_token)
        async with self._database.authorized_transaction(context) as session:
            row = await self._locked_row(session, context, run_id)
            _assert_current_lease(row, lease_token)
            checkpoint = self._to_checkpoint(row["checkpoint"])
            updated_checkpoint = DiscoveryCheckpoint(
                DiscoveryRunState.PARTIAL,
                checkpoint.comparison_cursor,
                checkpoint.completed_batches,
                checkpoint.compared_candidates,
                checkpoint.generated_links,
            )
            updated = (
                (
                    await session.execute(
                        update(relationship_discovery_runs)
                        .where(relationship_discovery_runs.c.id == run_id)
                        .values(
                            status=DiscoveryRunState.PARTIAL.value,
                            checkpoint=_checkpoint_json(updated_checkpoint),
                            error_code=reason,
                            lease_expires_at=None,
                            lease_token=None,
                            updated_at=func.now(),
                        )
                        .returning(relationship_discovery_runs)
                    )
                )
                .mappings()
                .one()
            )
        return self._to_run(updated)

    async def publish_run(
        self, context: SecurityContext, run_id: UUID, *, lease_token: UUID
    ) -> DiscoveryRun:
        """Atomically publish every staged assertion and edge only after full scan."""
        _validate_context(context)
        _validate_run_id(run_id)
        _validate_lease_token(lease_token)
        async with self._database.authorized_transaction(context) as session:
            row = await self._locked_row(session, context, run_id)
            run = self._to_run(row)
            if run.status is DiscoveryRunState.PUBLISHED:
                return run
            _assert_current_lease(row, lease_token)
            if run.status is not DiscoveryRunState.READY_TO_PUBLISH:
                raise DiscoveryInfrastructureError("only a complete run can be published")
            batches = (
                (
                    await session.execute(
                        select(relationship_discovery_run_batches)
                        .where(
                            relationship_discovery_run_batches.c.run_id == run_id,
                            relationship_discovery_run_batches.c.tenant_id == context.tenant_id,
                            relationship_discovery_run_batches.c.owner_principal_id
                            == context.principal_id,
                        )
                        .order_by(relationship_discovery_run_batches.c.batch_index)
                    )
                )
                .mappings()
                .all()
            )
            payload = row["staged_candidates"]
            if payload:
                if len(batches) != len(run.staged_assertion_ids):
                    raise DiscoveryInfrastructureError(
                        "durable comparison batches are incomplete: staged candidate targets remain"
                    )
                if not batches or not batches[-1]["complete"]:
                    raise DiscoveryInfrastructureError("durable comparison batches are incomplete")
                for index, (batch, target_id) in enumerate(
                    zip(batches, run.staged_assertion_ids, strict=True)
                ):
                    input_ids = {UUID(str(item)) for item in batch["input_assertion_ids"]}
                    if target_id not in input_ids or batch["complete"] is not (
                        index == len(batches) - 1
                    ):
                        raise DiscoveryInfrastructureError(
                            "durable comparison batches do not prove complete candidate exhaustion"
                        )
            elif batches:
                raise DiscoveryInfrastructureError(
                    "an empty extraction cannot have comparison batches"
                )
            source = run.key.revision
            await session.execute(
                insert(relationship_discoveries).values(
                    id=run_id,
                    tenant_id=context.tenant_id,
                    owner_principal_id=context.principal_id,
                    source_system=source.source.source_system,
                    source_id=source.source.source_id,
                    source_locator=source.source.source_locator,
                    source_revision_id=source.revision_id,
                    source_content_digest=source.content_digest,
                    source_type=source.source_type,
                    source_occurred_at=source.occurred_at,
                    source_created_at=source.source_created_at,
                    source_modified_at=source.source_modified_at,
                    pipeline_version=run.key.pipeline_version,
                    prompt_version=(row["provenance"] or {}).get("prompt_version"),
                    prompt_digest=(row["provenance"] or {}).get("prompt_digest"),
                    extraction_schema_version=(row["provenance"] or {}).get(
                        "extraction_schema_version"
                    ),
                    model_provider=(row["provenance"] or {}).get("model_provider"),
                    model_profile=(row["provenance"] or {}).get("model_profile"),
                    model_version=(row["provenance"] or {}).get("model_version"),
                    correlation_id=(
                        UUID((row["provenance"] or {})["correlation_id"])
                        if (row["provenance"] or {}).get("correlation_id")
                        else None
                    ),
                    comparison_exhausted=True,
                    discovery_run_id=run_id,
                )
            )
            if payload:
                assertion_rows = []
                for item in payload:
                    candidate = item["candidate"]
                    evidence = item["evidence"]
                    assessment = item["assessment"]
                    assertion_rows.append({
                        "id": UUID(item["assertion_id"]),
                        "discovery_id": run_id,
                        "tenant_id": context.tenant_id,
                        "owner_principal_id": context.principal_id,
                        "subject": candidate["subject"],
                        "subject_key": candidate["subject"].casefold(),
                        "predicate": candidate["predicate"],
                        "object": candidate["object"],
                        "object_key": candidate["object"].casefold(),
                        "evidence": candidate["evidence"],
                        "evidence_start": evidence["start_offset"],
                        "evidence_end": evidence["end_offset"],
                        "model_confidence": candidate["model_confidence"],
                        "temporal_context": candidate.get("temporal_context"),
                        "verification_outcome": assessment["outcome"],
                        "verification_method": assessment["method"],
                        "verification_score": assessment.get("score"),
                    })
                await session.execute(insert(relationship_assertions).values(assertion_rows))
            all_links = [
                (batch["batch_index"], item) for batch in batches for item in batch["links"]
            ]
            if all_links:
                endpoint_ids = {
                    UUID(link[endpoint])
                    for _, link in all_links
                    for endpoint in ("left_assertion_id", "right_assertion_id")
                }
                endpoint_rows = (
                    (
                        await session.execute(
                            select(
                                relationship_assertions.c.id,
                                relationship_discoveries.c.source_system,
                                relationship_discoveries.c.source_id,
                            )
                            .join(
                                relationship_discoveries,
                                relationship_discoveries.c.id
                                == relationship_assertions.c.discovery_id,
                            )
                            .where(
                                relationship_assertions.c.id.in_(endpoint_ids),
                                relationship_assertions.c.tenant_id == context.tenant_id,
                                relationship_assertions.c.owner_principal_id
                                == context.principal_id,
                            )
                        )
                    )
                    .mappings()
                    .all()
                )
                endpoints = {row["id"]: row for row in endpoint_rows}
                if set(endpoints) != endpoint_ids:
                    raise DiscoveryInfrastructureError(
                        "a staged edge references an unavailable assertion"
                    )
                links_by_batch = {
                    batch["batch_index"]: batch["input_assertion_ids"] for batch in batches
                }
                link_rows = []
                for batch_index, link in all_links:
                    left_id = UUID(link["left_assertion_id"])
                    right_id = UUID(link["right_assertion_id"])
                    left, right = endpoints[left_id], endpoints[right_id]
                    if (left["source_system"], left["source_id"]) == (
                        right["source_system"],
                        right["source_id"],
                    ):
                        raise DiscoveryInfrastructureError(
                            "a staged edge must connect distinct sources"
                        )
                    link_rows.append({
                        "id": uuid4(),
                        "tenant_id": context.tenant_id,
                        "owner_principal_id": context.principal_id,
                        "left_assertion_id": left_id,
                        "right_assertion_id": right_id,
                        "relationship": link["relationship"],
                        "relationship_kind": link.get("relationship_kind"),
                        "direction": link.get("direction", "directed"),
                        "rationale": link.get("rationale"),
                        "verification_outcome": "unassessed",
                        "provenance": {
                            "discovery_run_id": str(run_id),
                            "pipeline_version": run.key.pipeline_version,
                            "batch_index": batch_index,
                            "input_assertion_ids": links_by_batch[batch_index],
                        },
                        "discovery_run_id": run_id,
                        "model_confidence": link["model_confidence"],
                    })
                await session.execute(insert(relationship_cross_source_links).values(link_rows))
            checkpoint = DiscoveryCheckpoint(
                DiscoveryRunState.PUBLISHED,
                run.checkpoint.comparison_cursor,
                run.checkpoint.completed_batches,
                run.checkpoint.compared_candidates,
                run.checkpoint.generated_links,
            )
            updated = (
                (
                    await session.execute(
                        update(relationship_discovery_runs)
                        .where(relationship_discovery_runs.c.id == run_id)
                        .values(
                            status=DiscoveryRunState.PUBLISHED.value,
                            checkpoint=_checkpoint_json(checkpoint),
                            published_at=func.now(),
                            lease_expires_at=None,
                            lease_token=None,
                            error_code=None,
                            updated_at=func.now(),
                        )
                        .returning(relationship_discovery_runs)
                    )
                )
                .mappings()
                .one()
            )
        return self._to_run(updated)

    async def release_run_lease(
        self, context: SecurityContext, run_id: UUID, *, lease_token: UUID
    ) -> bool:
        """Release an interrupted worker's lease without changing its checkpoint."""
        _validate_context(context)
        _validate_run_id(run_id)
        _validate_lease_token(lease_token)
        async with self._database.authorized_transaction(context) as session:
            result = await session.execute(
                update(relationship_discovery_runs)
                .where(
                    relationship_discovery_runs.c.id == run_id,
                    relationship_discovery_runs.c.tenant_id == context.tenant_id,
                    relationship_discovery_runs.c.owner_principal_id == context.principal_id,
                    relationship_discovery_runs.c.lease_token == lease_token,
                )
                .values(
                    lease_expires_at=None,
                    lease_token=None,
                    updated_at=func.now(),
                )
            )
        return bool(result.rowcount == 1)

    async def fail_run(
        self, context: SecurityContext, run_id: UUID, *, error_code: str, lease_token: UUID
    ) -> DiscoveryRun:
        return await self._set_terminal(
            context, run_id, DiscoveryRunState.FAILED, error_code, lease_token
        )

    async def cancel_run(
        self, context: SecurityContext, run_id: UUID, *, lease_token: UUID
    ) -> DiscoveryRun:
        return await self._set_terminal(
            context, run_id, DiscoveryRunState.CANCELLED, None, lease_token
        )

    async def _set_terminal(
        self,
        context: SecurityContext,
        run_id: UUID,
        status: DiscoveryRunState,
        error_code: str | None,
        lease_token: UUID,
    ) -> DiscoveryRun:
        _validate_context(context)
        _validate_run_id(run_id)
        _validate_lease_token(lease_token)
        async with self._database.authorized_transaction(context) as session:
            row = await self._locked_row(session, context, run_id)
            _assert_current_lease(row, lease_token)
            old = self._to_checkpoint(row["checkpoint"])
            checkpoint = (
                old
                if status is DiscoveryRunState.FAILED
                else DiscoveryCheckpoint(
                    status,
                    old.comparison_cursor,
                    old.completed_batches,
                    old.compared_candidates,
                    old.generated_links,
                )
            )
            updated = (
                (
                    await session.execute(
                        update(relationship_discovery_runs)
                        .where(relationship_discovery_runs.c.id == run_id)
                        .values(
                            status=status.value,
                            checkpoint=_checkpoint_json(checkpoint),
                            error_code=error_code,
                            lease_expires_at=None,
                            lease_token=None,
                            updated_at=func.now(),
                        )
                        .returning(relationship_discovery_runs)
                    )
                )
                .mappings()
                .one()
            )
        return self._to_run(updated)

    async def _load_row(self, context: SecurityContext, run_id: UUID) -> RowMapping:
        _validate_context(context)
        _validate_run_id(run_id)
        async with self._database.authorized_transaction(context) as session:
            row = (
                (
                    await session.execute(
                        select(relationship_discovery_runs).where(
                            relationship_discovery_runs.c.id == run_id,
                            relationship_discovery_runs.c.tenant_id == context.tenant_id,
                            relationship_discovery_runs.c.owner_principal_id
                            == context.principal_id,
                        )
                    )
                )
                .mappings()
                .one_or_none()
            )
        if row is None:
            raise DiscoveryInfrastructureError("discovery run is unavailable")
        return cast(RowMapping, row)

    @staticmethod
    async def _locked_row(session: Any, context: SecurityContext, run_id: UUID) -> RowMapping:
        row = (
            (
                await session.execute(
                    select(relationship_discovery_runs)
                    .where(
                        relationship_discovery_runs.c.id == run_id,
                        relationship_discovery_runs.c.tenant_id == context.tenant_id,
                        relationship_discovery_runs.c.owner_principal_id == context.principal_id,
                    )
                    .with_for_update()
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise DiscoveryInfrastructureError("discovery run is unavailable")
        return cast(RowMapping, row)

    @staticmethod
    def _to_run(row: RowMapping) -> DiscoveryRun:
        source = SourceRevision(
            source=RelationshipSource(
                row["source_system"], row["source_id"], row["source_locator"]
            ),
            revision_id=row["source_revision_id"],
            content_digest=row["source_content_digest"],
            source_type=row["source_type"],
            occurred_at=row.get("source_occurred_at"),
            source_created_at=row.get("source_created_at"),
            source_modified_at=row.get("source_modified_at"),
        )
        key = DiscoveryRunKey(source, row["idempotency_key"], row["pipeline_version"])
        staged = row["staged_candidates"] or []
        status = DiscoveryRunState(row["status"])
        return DiscoveryRun(
            run_id=row["id"],
            key=key,
            tenant_id=row["tenant_id"],
            owner_principal_id=row["owner_principal_id"],
            status=status,
            checkpoint=PostgresDiscoveryRunRepository._to_checkpoint(row["checkpoint"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            error_code=row["error_code"],
            published_at=row["published_at"],
            staged_assertion_ids=tuple(UUID(item["assertion_id"]) for item in staged),
            lease_token=row.get("lease_token"),
        )

    @staticmethod
    def _to_checkpoint(value: dict[str, Any]) -> DiscoveryCheckpoint:
        return DiscoveryCheckpoint(
            stage=DiscoveryRunState(value["stage"]),
            comparison_cursor=value.get("comparison_cursor"),
            completed_batches=value.get("completed_batches", 0),
            compared_candidates=value.get("compared_candidates", 0),
            generated_links=value.get("generated_links", 0),
        )


def _checkpoint_json(value: DiscoveryCheckpoint) -> dict[str, object]:
    return {
        "stage": value.stage.value,
        "comparison_cursor": value.comparison_cursor,
        "completed_batches": value.completed_batches,
        "compared_candidates": value.compared_candidates,
        "generated_links": value.generated_links,
    }


def _candidate_json(candidate: RelationshipCandidate) -> dict[str, object]:
    return {
        "subject": candidate.subject,
        "predicate": candidate.predicate,
        "object": candidate.object,
        "evidence": candidate.evidence,
        "model_confidence": candidate.model_confidence,
        "temporal_context": candidate.temporal_context,
        "evidence_start_offset": candidate.evidence_start_offset,
    }


def _candidate_from_json(value: dict[str, Any]) -> RelationshipCandidate:
    return RelationshipCandidate(
        subject=value["subject"],
        predicate=value["predicate"],
        object=value["object"],
        evidence=value["evidence"],
        model_confidence=value["model_confidence"],
        temporal_context=value.get("temporal_context"),
        evidence_start_offset=value.get("evidence_start_offset"),
    )


def _evidence_json(value: EvidenceSpan) -> dict[str, object]:
    return {
        "revision_id": value.revision_id,
        "content_digest": value.content_digest,
        "quote": value.quote,
        "start_offset": value.start_offset,
        "end_offset": value.end_offset,
        "segment_id": value.segment_id,
        "evidence_type": value.evidence_type,
        "extraction_method": value.extraction_method,
    }


def _assessment_json(value: AssertionAssessment) -> dict[str, object]:
    return {
        "outcome": value.outcome.value,
        "method": value.method,
        "verifier_version": value.verifier_version,
        "rationale": value.rationale,
        "score": value.score,
    }


def _provenance_json(value: ModelExecutionProvenance) -> dict[str, object]:
    return {
        "pipeline_version": value.pipeline_version,
        "extraction_schema_version": value.extraction_schema_version,
        "prompt_version": value.prompt_version,
        "prompt_digest": value.prompt_digest,
        "model_provider": value.model_provider,
        "model_profile": value.model_profile,
        "model_version": value.model_version,
        "correlation_id": str(value.correlation_id) if value.correlation_id else None,
        "input_tokens": value.input_tokens,
        "output_tokens": value.output_tokens,
    }


def _validate_lease_token(token: UUID) -> None:
    if not isinstance(token, UUID):
        raise TypeError("lease_token must be a UUID")


def _assert_current_lease(row: RowMapping, token: UUID) -> None:
    _validate_lease_token(token)
    expires = row.get("lease_expires_at")
    if row.get("lease_token") != token or not isinstance(expires, datetime):
        raise DiscoveryInfrastructureError("discovery run lease was lost")
    if expires.tzinfo is None or expires <= datetime.now(UTC):
        raise DiscoveryInfrastructureError("discovery run lease expired before commit")


def _validate_context(context: SecurityContext) -> None:
    if not isinstance(context, SecurityContext):
        raise TypeError("context must be a SecurityContext")


def _validate_run_id(run_id: UUID) -> None:
    if not isinstance(run_id, UUID):
        raise TypeError("run_id must be a UUID")


def _bounded_text(value: str, name: str, maximum: int) -> None:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError(f"{name} must be non-empty text up to {maximum} characters")
