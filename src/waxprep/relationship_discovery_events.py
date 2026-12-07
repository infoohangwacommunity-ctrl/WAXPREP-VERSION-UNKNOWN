"""Trusted source-available events and transactional outbox contract for Stage 33B."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import UUID, uuid4

from pydantic import Field

from waxprep.background.registration import JobContributor
from waxprep.background.registry import JobHandler, JobRegistry
from waxprep.background.runtime import BackgroundRuntime
from waxprep.contracts.envelopes import MessageEnvelope, MessageKind
from waxprep.contracts.models.base import ContractModel
from waxprep.contracts.models.result import (
    OperationResult,
    OperationStatus,
    OperationSuccess,
)
from waxprep.database.postgres import PostgresDatabase
from waxprep.database.relationship_discovery_infrastructure_schema import (
    relationship_discovery_outbox,
)
from waxprep.relationship_discovery import RelationshipSource
from waxprep.relationship_discovery_infrastructure import (
    DiscoveryRunKey,
    DiscoveryWorkBudget,
    DurableDiscoveryWorker,
    ModelExecutionProvenance,
    SourceRevision,
)
from waxprep.security import SecurityContext

MAX_OUTBOX_BATCH = 100
MAX_OUTBOX_LEASE_SECONDS = 3_600


class SourceDiscoveryPayload(ContractModel):
    """No source text in the event; trusted worker must resolve it with the source owner."""

    event_id: UUID
    source_system: str = Field(min_length=1, max_length=128)
    source_id: UUID
    source_locator: str | None = Field(default=None, max_length=1_024)
    source_revision_id: str = Field(min_length=1, max_length=256)
    source_content_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_type: str = Field(min_length=1, max_length=256)
    occurred_at: datetime | None = None
    source_created_at: datetime | None = None
    source_modified_at: datetime | None = None
    idempotency_key: str = Field(min_length=1, max_length=256)
    principal_id: UUID
    tenant_id: UUID


@dataclass(frozen=True, slots=True)
class SourceAvailableEvent:
    """Source owner's committed, immutable revision signal."""

    event_id: UUID
    context: SecurityContext
    revision: SourceRevision
    idempotency_key: str

    def __post_init__(self) -> None:
        if not isinstance(self.event_id, UUID):
            raise TypeError("event_id must be a UUID")
        if not isinstance(self.context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(self.revision, SourceRevision):
            raise TypeError("revision must be a SourceRevision")
        if (
            not isinstance(self.idempotency_key, str)
            or not self.idempotency_key.strip()
            or len(self.idempotency_key) > 256
        ):
            raise ValueError("idempotency_key must be bounded non-empty text")


async def insert_source_available_event(session: object, event: SourceAvailableEvent) -> None:
    """Insert into the outbox using the source owner's existing DB transaction.

    The source owner calls this before committing its source revision. No commit
    occurs here: source data and notification share the source transaction.
    """
    from sqlalchemy.dialects.postgresql import insert

    if not isinstance(event, SourceAvailableEvent):
        raise TypeError("event must be a SourceAvailableEvent")
    execute = getattr(session, "execute", None)
    if not callable(execute):
        raise TypeError("session must be an active SQLAlchemy session")
    revision = event.revision
    await execute(
        insert(relationship_discovery_outbox).values(
            event_id=event.event_id,
            tenant_id=event.context.tenant_id,
            owner_principal_id=event.context.principal_id,
            source_system=revision.source.source_system,
            source_id=revision.source.source_id,
            source_locator=revision.source.source_locator,
            source_revision_id=revision.revision_id,
            source_content_digest=revision.content_digest,
            source_type=revision.source_type,
            source_occurred_at=revision.occurred_at,
            source_created_at=revision.source_created_at,
            source_modified_at=revision.source_modified_at,
            idempotency_key=event.idempotency_key,
        )
    )


class DiscoveryOutboxRepository:
    """Tenant-scoped leased outbox; retry publication is safe via run idempotency."""

    def __init__(self, database: PostgresDatabase) -> None:
        if not callable(getattr(database, "authorized_transaction", None)):
            raise TypeError("database must provide authorized_transaction")
        self._database = database

    async def claim(
        self,
        context: SecurityContext,
        *,
        limit: int = 25,
        lease_seconds: int = 120,
    ) -> tuple[SourceAvailableEvent, ...]:
        from sqlalchemy import func, select, update

        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_OUTBOX_BATCH
        ):
            raise ValueError(f"limit must be between 1 and {MAX_OUTBOX_BATCH}")
        if (
            isinstance(lease_seconds, bool)
            or not isinstance(lease_seconds, int)
            or not 1 <= lease_seconds <= MAX_OUTBOX_LEASE_SECONDS
        ):
            raise ValueError("lease_seconds is outside the supported range")
        async with self._database.authorized_transaction(context) as session:
            candidates = (
                select(relationship_discovery_outbox.c.event_id)
                .where(
                    relationship_discovery_outbox.c.tenant_id == context.tenant_id,
                    relationship_discovery_outbox.c.owner_principal_id == context.principal_id,
                    relationship_discovery_outbox.c.status.in_(("pending", "leased")),
                    relationship_discovery_outbox.c.available_at <= func.now(),
                    (relationship_discovery_outbox.c.status == "pending")
                    | (relationship_discovery_outbox.c.lease_expires_at <= func.now()),
                    (relationship_discovery_outbox.c.lease_expires_at.is_(None))
                    | (relationship_discovery_outbox.c.lease_expires_at <= func.now()),
                )
                .order_by(
                    relationship_discovery_outbox.c.available_at,
                    relationship_discovery_outbox.c.event_id,
                )
                .limit(limit)
                .with_for_update(skip_locked=True)
                .cte("claimable_outbox")
            )
            result = await session.execute(
                update(relationship_discovery_outbox)
                .where(
                    relationship_discovery_outbox.c.event_id == candidates.c.event_id,
                    relationship_discovery_outbox.c.tenant_id == context.tenant_id,
                    relationship_discovery_outbox.c.owner_principal_id == context.principal_id,
                )
                .values(
                    status="leased",
                    attempts=relationship_discovery_outbox.c.attempts + 1,
                    lease_expires_at=func.now() + timedelta(seconds=lease_seconds),
                )
                .returning(relationship_discovery_outbox)
            )
            rows = result.mappings().all()
        return tuple(
            SourceAvailableEvent(
                event_id=row["event_id"],
                context=context,
                revision=SourceRevision(
                    source=RelationshipSource(
                        row["source_system"], row["source_id"], row["source_locator"]
                    ),
                    revision_id=row["source_revision_id"],
                    content_digest=row["source_content_digest"],
                    source_type=row["source_type"],
                    occurred_at=row["source_occurred_at"],
                    source_created_at=row["source_created_at"],
                    source_modified_at=row["source_modified_at"],
                ),
                idempotency_key=row["idempotency_key"],
            )
            for row in rows
        )

    async def mark_enqueued(self, context: SecurityContext, event_id: UUID, job_id: str) -> bool:
        from sqlalchemy import update

        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(event_id, UUID):
            raise TypeError("event_id must be a UUID")
        if not isinstance(job_id, str) or not job_id.strip() or len(job_id) > 256:
            raise ValueError("job_id must be bounded non-empty text")
        async with self._database.authorized_transaction(context) as session:
            result = await session.execute(
                update(relationship_discovery_outbox)
                .where(
                    relationship_discovery_outbox.c.event_id == event_id,
                    relationship_discovery_outbox.c.tenant_id == context.tenant_id,
                    relationship_discovery_outbox.c.owner_principal_id == context.principal_id,
                    relationship_discovery_outbox.c.status == "leased",
                )
                .values(status="enqueued", job_id=job_id, lease_expires_at=None)
            )
            return bool(result.rowcount)

    async def release_for_retry(
        self, context: SecurityContext, event_id: UUID, *, delay_seconds: int
    ) -> bool:
        from sqlalchemy import func, update

        if (
            isinstance(delay_seconds, bool)
            or not isinstance(delay_seconds, int)
            or not 0 <= delay_seconds <= 86_400
        ):
            raise ValueError("delay_seconds must be between 0 and 86400")
        async with self._database.authorized_transaction(context) as session:
            result = await session.execute(
                update(relationship_discovery_outbox)
                .where(
                    relationship_discovery_outbox.c.event_id == event_id,
                    relationship_discovery_outbox.c.tenant_id == context.tenant_id,
                    relationship_discovery_outbox.c.owner_principal_id == context.principal_id,
                    relationship_discovery_outbox.c.status == "leased",
                )
                .values(
                    status="pending",
                    available_at=func.now() + timedelta(seconds=delay_seconds),
                    lease_expires_at=None,
                )
            )
            return bool(result.rowcount)


class ContinuationUnavailableError(RuntimeError):
    """A bounded durable run remains partial but no continuation path is composed."""


class ContinuationSubmitter(Protocol):
    """Stage 19 submission seam for one persisted-budget continuation message."""

    async def submit(self, envelope: MessageEnvelope[SourceDiscoveryPayload]) -> str: ...


class RelationshipDiscoveryJobContributor(JobContributor):
    """Stage 19 worker registration for the owner-resolved durable run processor."""

    task_name = "relationship.discovery.source.available"

    def __init__(
        self,
        worker: DurableDiscoveryWorker,
        provenance_factory: Callable[[SourceDiscoveryPayload], ModelExecutionProvenance],
        *,
        budget: DiscoveryWorkBudget = DiscoveryWorkBudget(),
        continuation_submitter: ContinuationSubmitter | None = None,
    ) -> None:
        if not callable(getattr(worker, "process", None)):
            raise TypeError("worker must provide process")
        if not callable(provenance_factory):
            raise TypeError("provenance_factory must be callable")
        self._worker = worker
        self._provenance_factory = provenance_factory
        self._budget = budget
        if continuation_submitter is not None and not callable(
            getattr(continuation_submitter, "submit", None)
        ):
            raise TypeError("continuation_submitter must provide submit")
        self._continuation_submitter = continuation_submitter

    def register_jobs(self, registry: JobRegistry) -> None:
        registry.register(
            JobHandler(
                task_name=self.task_name,
                payload_type=SourceDiscoveryPayload,
                handler=self._handle,
            )
        )

    async def _handle(self, envelope: MessageEnvelope[SourceDiscoveryPayload]) -> OperationResult:
        payload = envelope.payload
        context = SecurityContext(payload.principal_id, payload.tenant_id)
        revision = SourceRevision(
            source=RelationshipSource(
                payload.source_system, payload.source_id, payload.source_locator
            ),
            revision_id=payload.source_revision_id,
            content_digest=payload.source_content_digest,
            source_type=payload.source_type,
            occurred_at=payload.occurred_at,
            source_created_at=payload.source_created_at,
            source_modified_at=payload.source_modified_at,
        )
        execution = self._provenance_factory(payload)
        outcome = await self._worker.process(
            context,
            DiscoveryRunKey(revision, payload.idempotency_key, execution.pipeline_version),
            execution,
            budget=self._budget,
        )
        if outcome.run.complete:
            return OperationResult(
                OperationSuccess(
                    status=OperationStatus.SUCCESS,
                    detail="Stage 33B discovery run published",
                )
            )
        if self._continuation_submitter is not None:
            continuation = MessageEnvelope[SourceDiscoveryPayload](
                message_id=uuid4(),
                message_kind=MessageKind.COMMAND,
                message_type=self.task_name,
                contract_version="1.0.0",
                correlation_id=envelope.correlation_id,
                causation_id=envelope.message_id,
                created_at=datetime.now(UTC),
                producer="relationship-discovery",
                payload=payload,
            )
            await self._continuation_submitter.submit(continuation)
            return OperationResult(
                OperationSuccess(
                    status=OperationStatus.SUCCESS,
                    detail="A bounded Stage 33B continuation was queued",
                )
            )
        # A successful `OperationDeferred` is still an acknowledged handler
        # result to Taskiq; the adapter does not interpret it as a requeue request.
        # Surface missing continuation wiring as a handler failure rather than
        # falsely completing this source event. The durable checkpoint is retained
        # and can be explicitly resumed once a submitter is configured.
        raise ContinuationUnavailableError(
            "bounded Stage 33B run is partial but no continuation submitter is configured"
        )


class DiscoveryOutboxDispatcher:
    """Publish leased outbox events to Stage 19; expired leases make crashes replayable."""

    def __init__(
        self, repository: DiscoveryOutboxRepository, background: BackgroundRuntime
    ) -> None:
        self._repository = repository
        self._background = background

    async def dispatch(self, context: SecurityContext, *, limit: int = 25) -> int:
        events = await self._repository.claim(context, limit=limit)
        sent = 0
        for event in events:
            payload = SourceDiscoveryPayload(
                event_id=event.event_id,
                source_system=event.revision.source.source_system,
                source_id=event.revision.source.source_id,
                source_locator=event.revision.source.source_locator,
                source_revision_id=event.revision.revision_id,
                source_content_digest=event.revision.content_digest,
                source_type=event.revision.source_type,
                occurred_at=event.revision.occurred_at,
                source_created_at=event.revision.source_created_at,
                source_modified_at=event.revision.source_modified_at,
                idempotency_key=event.idempotency_key,
                principal_id=context.principal_id,
                tenant_id=context.tenant_id,
            )
            envelope = MessageEnvelope[SourceDiscoveryPayload](
                message_id=uuid4(),
                message_kind=MessageKind.EVENT,
                message_type="relationship.discovery.source.available",
                contract_version="1.0.0",
                correlation_id=uuid4(),
                causation_id=event.event_id,
                created_at=datetime.now(UTC),
                producer="relationship-discovery",
                payload=payload,
            )
            try:
                job_id = await self._background.submit(envelope)
            except Exception:
                await self._repository.release_for_retry(context, event.event_id, delay_seconds=30)
                continue
            sent += int(await self._repository.mark_enqueued(context, event.event_id, job_id))
        return sent
