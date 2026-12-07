from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from waxprep.background.registry import JobRegistry
from waxprep.contracts.envelopes import MessageEnvelope, MessageKind
from waxprep.embeddings import IndexingResult
from waxprep.notebook_embedding_jobs import (
    TASK_NAME,
    NotebookEmbeddingJobContributor,
    NotebookEmbeddingOutboxDispatcher,
    NotebookEmbeddingWorkItem,
    NotebookEmbeddingWorkPayload,
    PostgresNotebookEmbeddingWorkStore,
)
from waxprep.security import SecurityContext


class _Result:
    def __init__(self, *, ids=(), row=None, rowcount=1):
        self._ids = ids
        self._row = row
        self.rowcount = rowcount

    def scalars(self):
        return self

    def all(self):
        return self._ids

    def first(self):
        return self._row


class _Session:
    def __init__(self, results):
        self.results = list(results)
        self.statements = []

    async def execute(self, statement):
        self.statements.append(statement)
        return self.results.pop(0)


class _Database:
    def __init__(self, results):
        self.session = _Session(results)

    @asynccontextmanager
    async def authorized_transaction(self, _context):
        yield self.session


def _context():
    return SecurityContext(uuid4(), uuid4())


def _row(revision_id, attempts=1):
    return SimpleNamespace(revision_id=revision_id, attempts=attempts)


def test_store_dispatch_claim_and_fenced_state_transitions() -> None:
    context, work_id, revision_id = _context(), uuid4(), uuid4()
    db = _Database([
        _Result(rowcount=0),
        _Result(ids=(work_id,)),
        _Result(row=_row(revision_id)),
        _Result(rowcount=1),
        _Result(rowcount=1),
        _Result(row=_row(revision_id, 2)),
        _Result(rowcount=1),
        _Result(rowcount=1),
    ])
    store = PostgresNotebookEmbeddingWorkStore(db)
    claimed = asyncio.run(store.claim_dispatch(context, limit=1, lease_seconds=10))
    assert claimed == (NotebookEmbeddingWorkItem(work_id, revision_id, claimed[0].lease_token, 0),)
    dispatch_update_sql = str(db.session.statements[2].compile(dialect=postgresql.dialect()))
    assert "attempts =" not in dispatch_update_sql
    assert asyncio.run(store.mark_enqueued(context, work_id, claimed[0].lease_token, "broker-1"))
    assert asyncio.run(store.release_dispatch(context, work_id, claimed[0].lease_token, 0))
    worker = asyncio.run(store.claim_work(context, work_id, lease_seconds=20))
    assert worker is not None and worker.attempts == 2 and worker.revision_id == revision_id
    worker_claim = db.session.statements[5].compile(dialect=postgresql.dialect())
    worker_claim_sql = str(worker_claim)
    assert "attempts=" in worker_claim_sql
    assert "lease_expires_at" in worker_claim_sql
    assert "processing" in worker_claim.params.values()
    assert asyncio.run(store.finish(context, work_id, worker.lease_token, stale=False))
    assert asyncio.run(
        store.retry(
            context, work_id, worker.lease_token, failure_code="TemporaryError", delay_seconds=2
        )
    )
    retry_statement = db.session.statements[7].compile(dialect=postgresql.dialect())
    assert 8 in retry_statement.params.values()
    assert len(db.session.statements) == 8


def test_dispatch_claim_skips_work_rows_lost_to_a_concurrent_claim() -> None:
    context, work_id = _context(), uuid4()
    store = PostgresNotebookEmbeddingWorkStore(
        _Database([_Result(rowcount=0), _Result(ids=(work_id,)), _Result(row=None)])
    )
    assert asyncio.run(store.claim_dispatch(context, limit=1)) == ()


def test_store_returns_lost_fences_and_validates_inputs() -> None:
    with pytest.raises(TypeError, match="authorized_transaction"):
        PostgresNotebookEmbeddingWorkStore(object())
    context, work_id, token = _context(), uuid4(), uuid4()
    db = _Database([
        _Result(rowcount=0),
        _Result(ids=()),
        _Result(rowcount=0),
        _Result(rowcount=0),
        _Result(row=None),
        _Result(rowcount=0),
        _Result(rowcount=0),
    ])
    store = PostgresNotebookEmbeddingWorkStore(db)
    assert asyncio.run(store.claim_dispatch(context)) == ()
    assert not asyncio.run(store.mark_enqueued(context, work_id, token, "job"))
    assert not asyncio.run(store.release_dispatch(context, work_id, token, 0))
    assert asyncio.run(store.claim_work(context, work_id)) is None
    assert not asyncio.run(store.finish(context, work_id, token, stale=True))
    assert not asyncio.run(store.retry(context, work_id, token, failure_code="x", delay_seconds=0))
    for kwargs in ({"limit": 0}, {"limit": True}, {"lease_seconds": 0}):
        with pytest.raises(ValueError):
            asyncio.run(store.claim_dispatch(context, **kwargs))
    for delay in (-1, 86_401):
        with pytest.raises(ValueError):
            asyncio.run(store.release_dispatch(context, work_id, token, delay))
    with pytest.raises(ValueError, match="broker_job_id"):
        asyncio.run(store.mark_enqueued(context, work_id, token, ""))
    with pytest.raises(ValueError, match="failure_code"):
        asyncio.run(store.retry(context, work_id, token, failure_code="", delay_seconds=0))
    with pytest.raises(ValueError):
        asyncio.run(store.claim_work(context, work_id, lease_seconds=MAX_LEASE + 1))


MAX_LEASE = 3_601


class _Store:
    def __init__(self, claim=None, *, mark_result=True):
        self.claim = claim
        self.mark_result = mark_result
        self.calls = []

    async def claim_dispatch(self, _context, *, limit, lease_seconds):
        self.calls.append(("dispatch", limit, lease_seconds))
        return self.claim or ()

    async def mark_enqueued(self, *_args):
        self.calls.append(("enqueued",))
        return self.mark_result

    async def release_dispatch(self, *_args):
        self.calls.append(("released",))
        return True

    async def claim_work(self, _context, work_id, *, lease_seconds):
        self.calls.append(("work", work_id, lease_seconds))
        return self.claim_work_item

    async def finish(self, *_args, **kwargs):
        self.calls.append(("finish", kwargs["stale"]))
        return True

    async def retry(self, *_args, **kwargs):
        self.calls.append(("retry", kwargs["failure_code"], kwargs["delay_seconds"]))
        return True

    claim_work_item = None


class _Background:
    def __init__(self, result="broker-id", error=None):
        self.result = result
        self.error = error
        self.envelopes = []

    async def submit(self, envelope):
        self.envelopes.append(envelope)
        if self.error:
            raise self.error
        return self.result


def test_outbox_dispatch_is_scoped_and_releases_failed_publication() -> None:
    context, work_id, revision_id, token = _context(), uuid4(), uuid4(), uuid4()
    store = _Store((NotebookEmbeddingWorkItem(work_id, revision_id, token, 1),))
    background = _Background()
    with pytest.raises(TypeError, match="claim_dispatch"):
        NotebookEmbeddingOutboxDispatcher(object(), background)
    with pytest.raises(TypeError, match="submit"):
        NotebookEmbeddingOutboxDispatcher(store, object())
    dispatcher = NotebookEmbeddingOutboxDispatcher(store, background)
    assert asyncio.run(dispatcher.dispatch(context, limit=1)) == 1
    payload = background.envelopes[0].payload
    assert payload.work_id == work_id and payload.revision_id == revision_id
    assert payload.principal_id == context.principal_id and payload.tenant_id == context.tenant_id
    assert store.calls[-1] == ("enqueued",)

    raced_store = _Store(
        (NotebookEmbeddingWorkItem(work_id, revision_id, token, 1),), mark_result=False
    )
    assert (
        asyncio.run(NotebookEmbeddingOutboxDispatcher(raced_store, _Background()).dispatch(context))
        == 0
    )

    cancelled_store = _Store((NotebookEmbeddingWorkItem(work_id, revision_id, token, 1),))
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            NotebookEmbeddingOutboxDispatcher(
                cancelled_store, _Background(error=asyncio.CancelledError())
            ).dispatch(context)
        )
    assert cancelled_store.calls[-1] == ("released",)

    failed_store = _Store((NotebookEmbeddingWorkItem(work_id, revision_id, token, 1),))
    failed = NotebookEmbeddingOutboxDispatcher(failed_store, _Background(error=RuntimeError()))
    assert asyncio.run(failed.dispatch(context)) == 0
    assert failed_store.calls[-1] == ("released",)


def _envelope(context, work_id, revision_id):
    return MessageEnvelope[NotebookEmbeddingWorkPayload](
        message_id=uuid4(),
        message_kind=MessageKind.COMMAND,
        message_type=TASK_NAME,
        contract_version="1.0.0",
        correlation_id=work_id,
        causation_id=work_id,
        created_at=datetime.now(UTC),
        producer="test",
        payload=NotebookEmbeddingWorkPayload(
            work_id=work_id,
            revision_id=revision_id,
            principal_id=context.principal_id,
            tenant_id=context.tenant_id,
        ),
    )


class _Indexer:
    def __init__(self, result=None, error=None):
        self.result = result or IndexingResult(2, "revision", "a" * 64)
        self.error = error

    async def index_revision(self, _context, _revision_id):
        if self.error:
            raise self.error
        return self.result


def test_job_contributor_processes_success_stale_retry_and_cancellation() -> None:
    context, work_id, revision_id, token = _context(), uuid4(), uuid4(), uuid4()
    envelope = _envelope(context, work_id, revision_id)

    async def run(indexer, store):
        contributor = NotebookEmbeddingJobContributor(indexer, store)
        registry = JobRegistry()
        contributor.register_jobs(registry)
        assert registry.task_names == (TASK_NAME,)
        return await contributor._handle(envelope)

    with pytest.raises(TypeError, match="index_revision"):
        NotebookEmbeddingJobContributor(object(), _Store())
    with pytest.raises(TypeError, match="state transitions"):
        NotebookEmbeddingJobContributor(_Indexer(), object())

    no_claim_store = _Store()
    result = asyncio.run(run(_Indexer(), no_claim_store))
    assert str(result.status) == "deferred"

    completed_store = _Store()
    completed_store.claim_work_item = NotebookEmbeddingWorkItem(work_id, revision_id, token, 1)
    asyncio.run(run(_Indexer(), completed_store))
    assert completed_store.calls[-1] == ("finish", False)

    stale_store = _Store()
    stale_store.claim_work_item = NotebookEmbeddingWorkItem(work_id, revision_id, token, 1)
    asyncio.run(run(_Indexer(IndexingResult(0, "revision", None, unavailable=True)), stale_store))
    assert stale_store.calls[-1] == ("finish", True)

    retry_store = _Store()
    retry_store.claim_work_item = NotebookEmbeddingWorkItem(work_id, revision_id, token, 2)
    asyncio.run(run(_Indexer(error=RuntimeError("provider unavailable")), retry_store))
    assert retry_store.calls[-1] == ("retry", "RuntimeError", 4)

    cancelled_store = _Store()
    cancelled_store.claim_work_item = NotebookEmbeddingWorkItem(work_id, revision_id, token, 1)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(run(_Indexer(error=asyncio.CancelledError()), cancelled_store))
    assert cancelled_store.calls[-1] == ("retry", "cancelled", 0)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("scenario", "expected_status", "is_error"),
    [
        ("no_claim", "deferred", False),
        ("finish_lost", "deferred", False),
        ("retry_lost", "deferred", False),
        ("retry_lost_at_ceiling", "deferred", False),
        ("retry_recorded", "deferred", False),
        ("exhausted", "failed", False),
        ("completed", "success", False),
        ("unexpected", None, True),
        ("typed_exception", "failed", False),
    ],
)
async def test_real_taskiq_receiver_registered_job_acknowledges_result_and_errors(
    scenario, expected_status, is_error
):
    # AckableMessage drives Taskiq's actual Receiver; the callback is a synthetic
    # broker acknowledgement, not a durable broker or an independent process.
    from taskiq import InMemoryBroker, TaskiqMiddleware
    from taskiq.acks import AckableMessage
    from taskiq.message import TaskiqMessage
    from taskiq.receiver import Receiver

    from waxprep.background.taskiq import DISPATCHER_TASK_NAME, TaskiqBackgroundRuntime
    from waxprep.errors.taxonomy import ConfigurationError

    context, work_id, revision_id, token = _context(), uuid4(), uuid4(), uuid4()
    envelope = _envelope(context, work_id, revision_id)

    class ControlledStore(_Store):
        async def claim_work(self, *args, **kwargs):
            if scenario == "unexpected":
                raise RuntimeError("synthetic")
            if scenario == "typed_exception":
                raise ConfigurationError()
            return await super().claim_work(*args, **kwargs)

        async def finish(self, *args, **kwargs):
            return scenario != "finish_lost"

        async def retry(self, *args, **kwargs):
            return scenario not in ("retry_lost", "retry_lost_at_ceiling")

    store = ControlledStore()
    if scenario != "no_claim":
        attempts = (
            8
            if scenario in ("exhausted", "retry_lost_at_ceiling")
            else 7
            if scenario == "retry_recorded"
            else 2
        )
        store.claim_work_item = NotebookEmbeddingWorkItem(work_id, revision_id, token, attempts)
    provider_error = scenario in (
        "retry_lost",
        "retry_lost_at_ceiling",
        "retry_recorded",
        "exhausted",
    )
    registry = JobRegistry()
    NotebookEmbeddingJobContributor(
        _Indexer(error=RuntimeError("synthetic") if provider_error else None), store
    ).register_jobs(registry)
    seen = []

    class Capture(TaskiqMiddleware):
        async def post_execute(self, _message, result):
            seen.append(result)

    broker = InMemoryBroker()
    TaskiqBackgroundRuntime(registry, broker=broker, middlewares=(Capture(),))
    receiver = Receiver(broker, run_startup=False, propagate_exceptions=False)
    message = TaskiqMessage(
        task_id=str(uuid4()),
        task_name=DISPATCHER_TASK_NAME,
        labels={},
        args=[envelope.model_dump(mode="json")],
        kwargs={},
    )
    acknowledged = []
    await receiver.callback(
        AckableMessage(
            data=broker.formatter.dumps(message).message, ack=lambda: acknowledged.append(True)
        )
    )
    assert acknowledged == [True]
    assert len(seen) == 1 and seen[0].is_err is is_error
    if expected_status is not None:
        assert seen[0].return_value["status"] == expected_status
        if scenario == "exhausted":
            assert seen[0].return_value["error"]["code"] == "WAX-7006"
            assert not seen[0].return_value["error"]["retryable"]
    else:
        assert isinstance(seen[0].error, RuntimeError)
