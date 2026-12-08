"""Durable, source-owner-scoped handoff and worker for Notebook embeddings.

The outbox contains identifiers only. Notebook writes insert a row in their own
transaction; a dispatcher may replay submissions, while the worker re-resolves
the exact current revision before any provider call.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import ClassVar, Protocol
from uuid import UUID, uuid4

from waxprep.background.registration import JobContributor
from waxprep.background.registry import JobHandler, JobRegistry
from waxprep.background.runtime import BackgroundRuntime
from waxprep.contracts.envelopes import MessageEnvelope, MessageKind
from waxprep.contracts.models.base import ContractModel
from waxprep.contracts.models.result import (
    ErrorDetail,
    OperationDeferred,
    OperationFailure,
    OperationResult,
    OperationStatus,
    OperationSuccess,
)
from waxprep.database.postgres import PostgresDatabase
from waxprep.embeddings import IndexingResult, NotebookEmbeddingIndexer
from waxprep.errors.taxonomy import ErrorCategory, WaxPrepError
from waxprep.security import SecurityContext

TASK_NAME = "notebook.embedding.revision.index"
MAX_DISPATCH_BATCH = 100
MAX_LEASE_SECONDS = 3_600
MAX_ATTEMPTS = 8


class NotebookEmbeddingAttemptsExhaustedError(WaxPrepError):
    """The fenced work transition recorded terminal exhaustion, not a retry."""

    code: ClassVar[str] = "WAX-7006"
    category: ClassVar[ErrorCategory] = ErrorCategory.UNKNOWN
    default_message: ClassVar[str] = "Notebook embedding work exhausted its attempts"


class NotebookEmbeddingWorkPayload(ContractModel):
    """Minimal non-content message. Scope is re-authorized by the worker."""

    work_id: UUID
    revision_id: UUID
    principal_id: UUID
    tenant_id: UUID


@dataclass(frozen=True, slots=True)
class NotebookEmbeddingWorkItem:
    work_id: UUID
    revision_id: UUID
    lease_token: UUID
    attempts: int


class NotebookEmbeddingWorkStore(Protocol):
    async def claim_dispatch(
        self, context: SecurityContext, *, limit: int, lease_seconds: int
    ) -> tuple[NotebookEmbeddingWorkItem, ...]: ...

    async def mark_enqueued(
        self, context: SecurityContext, work_id: UUID, lease_token: UUID, broker_job_id: str
    ) -> bool: ...

    async def release_dispatch(
        self, context: SecurityContext, work_id: UUID, lease_token: UUID, delay_seconds: int
    ) -> bool: ...

    async def claim_work(
        self, context: SecurityContext, work_id: UUID, *, lease_seconds: int
    ) -> NotebookEmbeddingWorkItem | None: ...

    async def finish(
        self, context: SecurityContext, work_id: UUID, lease_token: UUID, *, stale: bool
    ) -> bool: ...

    async def retry(
        self,
        context: SecurityContext,
        work_id: UUID,
        lease_token: UUID,
        *,
        failure_code: str,
        delay_seconds: int,
    ) -> bool: ...


class PostgresNotebookEmbeddingWorkStore:
    """Tenant-authorized claims with lease fencing and idempotent completion."""

    def __init__(self, database: PostgresDatabase) -> None:
        if not callable(getattr(database, "authorized_transaction", None)):
            raise TypeError("database must provide authorized_transaction")
        self._database = database

    async def claim_dispatch(
        self,
        context: SecurityContext,
        *,
        limit: int = 25,
        lease_seconds: int = 120,
    ) -> tuple[NotebookEmbeddingWorkItem, ...]:
        from sqlalchemy import func, select, update

        from waxprep.database.embedding_work_schema import notebook_embedding_work as work

        _validate_bounds(limit, MAX_DISPATCH_BATCH, "limit")
        _validate_bounds(lease_seconds, MAX_LEASE_SECONDS, "lease_seconds")
        async with self._database.authorized_transaction(context) as session:
            await session.execute(
                update(work)
                .where(
                    work.c.tenant_id == context.tenant_id,
                    work.c.owner_principal_id == context.principal_id,
                    work.c.status == "processing",
                    work.c.lease_expires_at <= func.now(),
                    work.c.attempts >= MAX_ATTEMPTS,
                )
                .values(
                    status="failed",
                    lease_token=None,
                    lease_expires_at=None,
                    failure_code="attempts_exhausted_after_expiry",
                    updated_at=func.now(),
                )
            )
            candidates = (
                select(work.c.id)
                .where(
                    work.c.tenant_id == context.tenant_id,
                    work.c.owner_principal_id == context.principal_id,
                    work.c.available_at <= func.now(),
                    (work.c.status == "pending")
                    | (
                        work.c.status.in_(("leased", "enqueued"))
                        & (work.c.lease_expires_at <= func.now())
                    )
                    | (
                        (work.c.status == "processing")
                        & (work.c.lease_expires_at <= func.now())
                        & (work.c.attempts < MAX_ATTEMPTS)
                    ),
                )
                .order_by(work.c.available_at, work.c.id)
                .limit(limit)
                .with_for_update(skip_locked=True)
                .cte("claimable_notebook_embedding_work")
            )
            ids_result = await session.execute(select(candidates.c.id))
            ids = tuple(ids_result.scalars().all())
            items: list[NotebookEmbeddingWorkItem] = []
            for work_id in ids:
                token = uuid4()
                result = await session.execute(
                    update(work)
                    .where(
                        work.c.id == work_id,
                        work.c.tenant_id == context.tenant_id,
                        work.c.owner_principal_id == context.principal_id,
                        (work.c.status == "pending")
                        | (
                            work.c.status.in_(("leased", "enqueued"))
                            & (work.c.lease_expires_at <= func.now())
                        )
                        | (
                            (work.c.status == "processing")
                            & (work.c.lease_expires_at <= func.now())
                            & (work.c.attempts < MAX_ATTEMPTS)
                        ),
                    )
                    .values(
                        status="leased",
                        lease_token=token,
                        lease_expires_at=func.now() + timedelta(seconds=lease_seconds),
                        updated_at=func.now(),
                    )
                    .returning(work.c.revision_id)
                )
                row = result.first()
                if row is not None:
                    items.append(NotebookEmbeddingWorkItem(work_id, row.revision_id, token, 0))
        return tuple(items)

    async def mark_enqueued(
        self, context: SecurityContext, work_id: UUID, lease_token: UUID, broker_job_id: str
    ) -> bool:
        from sqlalchemy import func, update

        from waxprep.database.embedding_work_schema import notebook_embedding_work as work

        if not broker_job_id.strip() or len(broker_job_id) > 256:
            raise ValueError("broker_job_id must be bounded non-empty text")
        async with self._database.authorized_transaction(context) as session:
            result = await session.execute(
                update(work)
                .where(
                    work.c.id == work_id,
                    work.c.tenant_id == context.tenant_id,
                    work.c.owner_principal_id == context.principal_id,
                    work.c.status == "leased",
                    work.c.lease_token == lease_token,
                    work.c.lease_expires_at > func.now(),
                )
                .values(
                    status="enqueued",
                    broker_job_id=broker_job_id,
                    updated_at=func.now(),
                )
            )
            return bool(result.rowcount)

    async def release_dispatch(
        self, context: SecurityContext, work_id: UUID, lease_token: UUID, delay_seconds: int
    ) -> bool:
        from sqlalchemy import func, update

        from waxprep.database.embedding_work_schema import notebook_embedding_work as work

        _validate_bounds(delay_seconds, 86_400, "delay_seconds", allow_zero=True)
        async with self._database.authorized_transaction(context) as session:
            result = await session.execute(
                update(work)
                .where(
                    work.c.id == work_id,
                    work.c.tenant_id == context.tenant_id,
                    work.c.owner_principal_id == context.principal_id,
                    work.c.status == "leased",
                    work.c.lease_token == lease_token,
                )
                .values(
                    status="pending",
                    available_at=func.now() + timedelta(seconds=delay_seconds),
                    lease_token=None,
                    lease_expires_at=None,
                    updated_at=func.now(),
                )
            )
            return bool(result.rowcount)

    async def claim_work(
        self, context: SecurityContext, work_id: UUID, *, lease_seconds: int = 600
    ) -> NotebookEmbeddingWorkItem | None:
        from sqlalchemy import func, update

        from waxprep.database.embedding_work_schema import notebook_embedding_work as work

        _validate_bounds(lease_seconds, MAX_LEASE_SECONDS, "lease_seconds")
        token = uuid4()
        async with self._database.authorized_transaction(context) as session:
            result = await session.execute(
                update(work)
                .where(
                    work.c.id == work_id,
                    work.c.tenant_id == context.tenant_id,
                    work.c.owner_principal_id == context.principal_id,
                    (
                        work.c.status.in_(("leased", "enqueued"))
                        & (work.c.lease_expires_at > func.now())
                        & (work.c.attempts < MAX_ATTEMPTS)
                    )
                    | (
                        (work.c.status == "processing")
                        & (work.c.lease_expires_at <= func.now())
                        & (work.c.attempts < MAX_ATTEMPTS)
                    ),
                )
                .values(
                    status="processing",
                    attempts=work.c.attempts + 1,
                    lease_token=token,
                    lease_expires_at=func.now() + timedelta(seconds=lease_seconds),
                    updated_at=func.now(),
                )
                .returning(work.c.revision_id, work.c.attempts)
            )
            row = result.first()
        return (
            None
            if row is None
            else NotebookEmbeddingWorkItem(work_id, row.revision_id, token, row.attempts)
        )

    async def finish(
        self, context: SecurityContext, work_id: UUID, lease_token: UUID, *, stale: bool
    ) -> bool:
        from sqlalchemy import func, update

        from waxprep.database.embedding_work_schema import notebook_embedding_work as work

        async with self._database.authorized_transaction(context) as session:
            result = await session.execute(
                update(work)
                .where(
                    work.c.id == work_id,
                    work.c.tenant_id == context.tenant_id,
                    work.c.owner_principal_id == context.principal_id,
                    work.c.status == "processing",
                    work.c.lease_token == lease_token,
                    work.c.lease_expires_at > func.now(),
                )
                .values(
                    status="stale" if stale else "completed",
                    lease_token=None,
                    lease_expires_at=None,
                    failure_code=None,
                    updated_at=func.now(),
                )
            )
            return bool(result.rowcount)

    async def retry(
        self,
        context: SecurityContext,
        work_id: UUID,
        lease_token: UUID,
        *,
        failure_code: str,
        delay_seconds: int,
    ) -> bool:
        from sqlalchemy import case, func, update

        from waxprep.database.embedding_work_schema import notebook_embedding_work as work

        _validate_bounds(delay_seconds, 86_400, "delay_seconds", allow_zero=True)
        if not failure_code or len(failure_code) > 64:
            raise ValueError("failure_code must be bounded non-empty text")
        async with self._database.authorized_transaction(context) as session:
            result = await session.execute(
                update(work)
                .where(
                    work.c.id == work_id,
                    work.c.tenant_id == context.tenant_id,
                    work.c.owner_principal_id == context.principal_id,
                    work.c.status == "processing",
                    work.c.lease_token == lease_token,
                    work.c.lease_expires_at > func.now(),
                )
                .values(
                    status=case((work.c.attempts >= MAX_ATTEMPTS, "failed"), else_="pending"),
                    available_at=func.now() + timedelta(seconds=delay_seconds),
                    lease_token=None,
                    lease_expires_at=None,
                    failure_code=failure_code,
                    updated_at=func.now(),
                )
            )
            return bool(result.rowcount)


def _validate_bounds(value: int, maximum: int, name: str, *, allow_zero: bool = False) -> None:
    lower = 0 if allow_zero else 1
    if isinstance(value, bool) or not isinstance(value, int) or not lower <= value <= maximum:
        raise ValueError(f"{name} is outside the supported bounds")


class NotebookEmbeddingOutboxDispatcher:
    """Lease and submit pending rows; expired leases make publish crashes replayable."""

    def __init__(self, store: NotebookEmbeddingWorkStore, background: BackgroundRuntime) -> None:
        if not callable(getattr(store, "claim_dispatch", None)):
            raise TypeError("store must implement claim_dispatch")
        if not callable(getattr(background, "submit", None)):
            raise TypeError("background must implement submit")
        self._store = store
        self._background = background

    async def dispatch(self, context: SecurityContext, *, limit: int = 25) -> int:
        items = await self._store.claim_dispatch(context, limit=limit, lease_seconds=120)
        sent = 0
        for item in items:
            payload = NotebookEmbeddingWorkPayload(
                work_id=item.work_id,
                revision_id=item.revision_id,
                principal_id=context.principal_id,
                tenant_id=context.tenant_id,
            )
            envelope = MessageEnvelope[NotebookEmbeddingWorkPayload](
                message_id=uuid4(),
                message_kind=MessageKind.COMMAND,
                message_type=TASK_NAME,
                contract_version="1.0.0",
                correlation_id=item.work_id,
                causation_id=item.work_id,
                created_at=datetime.now(UTC),
                producer="notebook-embedding",
                payload=payload,
            )
            try:
                broker_id = await self._background.submit(envelope)
            except asyncio.CancelledError:
                await self._store.release_dispatch(context, item.work_id, item.lease_token, 0)
                raise
            except Exception:
                await self._store.release_dispatch(context, item.work_id, item.lease_token, 30)
                continue
            sent += int(
                await self._store.mark_enqueued(context, item.work_id, item.lease_token, broker_id)
            )
        return sent


class NotebookEmbeddingJobContributor(JobContributor):
    """Existing Stage 19 worker registration for exact-revision embedding jobs."""

    task_name = TASK_NAME

    def __init__(
        self, indexer: NotebookEmbeddingIndexer, store: NotebookEmbeddingWorkStore
    ) -> None:
        if not callable(getattr(indexer, "index_revision", None)):
            raise TypeError("indexer must implement index_revision")
        if not all(
            callable(getattr(store, name, None)) for name in ("claim_work", "finish", "retry")
        ):
            raise TypeError("store must implement worker state transitions")
        self._indexer = indexer
        self._store = store

    def register_jobs(self, registry: JobRegistry) -> None:
        registry.register(JobHandler(self.task_name, NotebookEmbeddingWorkPayload, self._handle))

    async def _handle(
        self, envelope: MessageEnvelope[NotebookEmbeddingWorkPayload]
    ) -> OperationResult:
        payload = envelope.payload
        context = SecurityContext(payload.principal_id, payload.tenant_id)
        claim = await self._store.claim_work(
            context, payload.work_id, lease_seconds=MAX_LEASE_SECONDS
        )
        if claim is None:
            return OperationResult(
                OperationDeferred(status=OperationStatus.DEFERRED, retry_after_seconds=30)
            )
        try:
            result: IndexingResult = await self._indexer.index_revision(context, claim.revision_id)
        except asyncio.CancelledError:
            await self._store.retry(
                context, claim.work_id, claim.lease_token, failure_code="cancelled", delay_seconds=0
            )
            raise
        except Exception as exc:
            delay = min(3_600, 2 ** min(claim.attempts, 10))
            recorded = await self._store.retry(
                context,
                claim.work_id,
                claim.lease_token,
                failure_code=type(exc).__name__[:64],
                delay_seconds=delay,
            )
            if recorded and claim.attempts >= MAX_ATTEMPTS:
                return OperationResult(
                    OperationFailure(
                        status=OperationStatus.FAILED,
                        error=ErrorDetail.from_error(NotebookEmbeddingAttemptsExhaustedError()),
                    )
                )
            # DEFERRED is an observation, not a broker requeue. A scoped caller
            # still has to drain pending/expired rows; a lost fence gives us no
            # authority to assert which state the winning worker recorded.
            return OperationResult(
                OperationDeferred(status=OperationStatus.DEFERRED, retry_after_seconds=delay)
            )
        recorded = await self._store.finish(
            context, claim.work_id, claim.lease_token, stale=result.unavailable
        )
        if not recorded:
            return OperationResult(
                OperationDeferred(status=OperationStatus.DEFERRED, retry_after_seconds=30)
            )
        return OperationResult(
            OperationSuccess(
                status=OperationStatus.SUCCESS,
                detail="Notebook revision indexing completed"
                if not result.unavailable
                else "Notebook revision was unavailable or no longer current; work marked stale",
            )
        )


__all__ = [
    "NotebookEmbeddingJobContributor",
    "NotebookEmbeddingOutboxDispatcher",
    "NotebookEmbeddingWorkItem",
    "NotebookEmbeddingWorkPayload",
    "PostgresNotebookEmbeddingWorkStore",
]
