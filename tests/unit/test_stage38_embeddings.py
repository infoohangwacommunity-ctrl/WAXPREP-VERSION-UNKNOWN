from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from waxprep.embeddings import (
    EmbeddingContractError,
    EmbeddingProfile,
    EmbeddingPurpose,
    EmbeddingReference,
    EmbeddingVector,
    NotebookEmbeddingIndexer,
    SemanticCandidate,
    SemanticNotebookRetrieval,
    _chunks,
)
from waxprep.notebook import (
    NotebookEntryKind,
    NotebookRevision,
    NotebookSourceReference,
)
from waxprep.retrieval import RetrievalMode, RetrievalPage, RetrievalRequest
from waxprep.security import SecurityContext

NOW = datetime(2026, 12, 7, tzinfo=UTC)


def profile(**kwargs: object) -> EmbeddingProfile:
    values = {
        "profile_id": "profile-v1",
        "provider": "test-adapter",
        "model": "model-x",
        "model_version": "revision-1",
        "dimensions": 2,
    }
    values.update(kwargs)
    return EmbeddingProfile(**values)


def revision(*, revision_id: UUID | None = None, text: str = "content") -> NotebookRevision:
    entry_id = uuid4()
    return NotebookRevision(
        revision_id=revision_id or uuid4(),
        entry_id=entry_id,
        revision_number=1,
        kind=NotebookEntryKind.OBSERVATION,
        title="Learning note",
        content=text,
        source_references=(NotebookSourceReference("conversation_history", "source-1"),),
        created_at=NOW,
    )


def test_indexer_requires_owner_repository_vector_store_and_provider() -> None:
    for notebook, repository, provider in (
        (None, object(), object()),
        (object(), None, object()),
        (object(), object(), None),
    ):
        with pytest.raises(TypeError):
            NotebookEmbeddingIndexer(notebook, repository, provider, profile())


def test_profile_validates_identity_limits_and_input_controls() -> None:
    assert profile().provider == "test-adapter"
    for kwargs in (
        {"profile_id": " "},
        {"provider": "p" * 129},
        {"model": ""},
        {"model_version": ""},
        {"dimensions": True},
        {"dimensions": 0},
        {"dimensions": 2001},
        {"max_input_characters": True},
        {"max_input_characters": 0},
        {"chunk_overlap_characters": 8000},
        {"query_prefix": "x" * 2001},
        {"passage_prefix": 1},
        {"max_input_characters": 4, "chunk_overlap_characters": 0, "query_prefix": "four"},
        {"output_dimensions_parameter": 1},
        {"batch_size": False},
        {"batch_size": 65},
    ):
        with pytest.raises(EmbeddingContractError):
            profile(**kwargs)


def test_profile_fingerprint_is_stable_and_changes_for_vector_compatibility() -> None:
    baseline = profile(query_prefix="query: ", passage_prefix="passage: ")
    assert (
        baseline.compatibility_fingerprint
        == profile(query_prefix="query: ", passage_prefix="passage: ").compatibility_fingerprint
    )
    for changed in (
        profile(model="model-y", query_prefix="query: ", passage_prefix="passage: "),
        profile(query_prefix="search: ", passage_prefix="passage: "),
        profile(query_prefix="query: ", passage_prefix="document: "),
        profile(dimensions=3, query_prefix="query: ", passage_prefix="passage: "),
        profile(max_input_characters=4000, query_prefix="query: ", passage_prefix="passage: "),
    ):
        assert changed.compatibility_fingerprint != baseline.compatibility_fingerprint


def test_vector_rejects_invalid_shape_values_zero_and_profile_mismatch() -> None:
    assert EmbeddingVector((0.25, -0.5)).values == (0.25, -0.5)
    for values in ((), (True,), (math.nan,), (math.inf,), (0.0, 0.0), (1.0,) * 4097):
        with pytest.raises(EmbeddingContractError):
            EmbeddingVector(values)
    with pytest.raises(EmbeddingContractError):
        EmbeddingVector((1.0,)).validate_profile(profile())


def test_reference_and_candidate_preserve_validated_revision_identity() -> None:
    ref = EmbeddingReference(
        "student_notebook_revision",
        str(uuid4()),
        str(uuid4()),
        "entry:e1:revision:2:chars:0-20",
        NOW,
        "a" * 64,
        0,
        20,
    )
    assert SemanticCandidate(ref, 0.5, "profile-v1").reference == ref
    for change in (
        {"source_system": ""},
        {"source_id": " "},
        {"source_revision_id": ""},
        {"locator": "x" * 1025},
        {"recorded_at": datetime(2026, 12, 7)},
        {"content_digest": "A" * 64},
        {"chunk_start": -1},
        {"chunk_end": 0},
    ):
        args = {
            "source_system": "student_notebook_revision",
            "source_id": "source",
            "source_revision_id": "revision",
            "locator": "entry:e1",
            "recorded_at": NOW,
            "content_digest": "a" * 64,
            "chunk_start": 0,
            "chunk_end": 20,
        }
        args.update(change)
        with pytest.raises(EmbeddingContractError):
            EmbeddingReference(**args)
    for similarity, profile_id in ((True, "p"), (1.01, "p"), (float("nan"), "p"), (0.3, "")):
        with pytest.raises(EmbeddingContractError):
            SemanticCandidate(ref, similarity, profile_id)
    with pytest.raises(TypeError):
        SemanticCandidate("not-reference", 0.3, "p")


def test_chunks_are_bounded_deterministic_and_overlap_is_explicit() -> None:
    assert _chunks("short", profile(max_input_characters=5, chunk_overlap_characters=1)) == (
        (0, 5, "short"),
    )
    assert _chunks(
        "abcdefghij",
        profile(max_input_characters=6, chunk_overlap_characters=1, passage_prefix="doc: "),
    ) == (
        (0, 1, "a"),
        (1, 2, "b"),
        (2, 3, "c"),
        (3, 4, "d"),
        (4, 5, "e"),
        (5, 6, "f"),
        (6, 7, "g"),
        (7, 8, "h"),
        (8, 9, "i"),
        (9, 10, "j"),
    )
    assert _chunks("abcdefghij", profile(max_input_characters=4, chunk_overlap_characters=1)) == (
        (0, 4, "abcd"),
        (3, 7, "defg"),
        (6, 10, "ghij"),
        (9, 10, "j"),
    )


class _Notebook:
    def __init__(
        self, revisions: dict[UUID, NotebookRevision | None], entries=(), *, current=True
    ) -> None:
        self.revisions = revisions
        self.entries = entries
        self.current = current
        self.calls: list[tuple[str, object]] = []

    async def get_revision_by_id(self, context: SecurityContext, revision_id: UUID):
        self.calls.append(("get", revision_id))
        return self.revisions.get(revision_id)

    async def is_current_revision(self, context: SecurityContext, revision_id: UUID):
        return self.current and revision_id in self.revisions

    async def list_active_entries(self, context: SecurityContext, **kwargs):
        self.calls.append(("list", kwargs))
        return SimpleNamespace(
            entries=self.entries,
            next_before_updated_at=NOW if self.entries else None,
            next_before_entry_id=self.entries[-1].entry_id if self.entries else None,
        )


class _Provider:
    name = "deterministic-test-provider"

    def __init__(
        self,
        *,
        wrong_count: bool = False,
        wrong_dimension: bool = False,
        wrong_type: bool = False,
        fail_text: str | None = None,
    ):
        self.wrong_count = wrong_count
        self.wrong_dimension = wrong_dimension
        self.wrong_type = wrong_type
        self.fail_text = fail_text
        self.calls: list[tuple[tuple[str, ...], EmbeddingPurpose]] = []

    async def embed(self, texts: tuple[str, ...], *, purpose: EmbeddingPurpose):
        self.calls.append((texts, purpose))
        if self.fail_text and any(self.fail_text in text for text in texts):
            raise RuntimeError("transient provider failure")
        vectors = tuple(
            "invalid-vector"
            if self.wrong_type
            else EmbeddingVector((0.1,))
            if self.wrong_dimension
            else EmbeddingVector((0.1, 0.2))
            for _ in texts
        )
        return vectors[:-1] if self.wrong_count else vectors


class _VectorStore:
    def __init__(self) -> None:
        self.items: list[tuple[EmbeddingReference, EmbeddingProfile, EmbeddingVector]] = []
        self.search_args = None

    async def upsert(self, context, reference, selected_profile, vector):
        self.items.append((reference, selected_profile, vector))

    async def search(self, context, selected_profile, vector, **kwargs):
        self.search_args = (context, selected_profile, vector, kwargs)
        return RetrievalPage(())


@pytest.mark.asyncio
async def test_index_revision_resolves_source_chunks_and_uses_profile() -> None:
    rev = revision(text="abcdefghijk")
    notebook = _Notebook({rev.revision_id: rev})
    store = _VectorStore()
    provider = _Provider()
    indexer = NotebookEmbeddingIndexer(
        notebook,
        store,
        provider,
        profile(max_input_characters=20, chunk_overlap_characters=2, batch_size=1),
    )
    result = await indexer.index_revision(SecurityContext(uuid4(), uuid4()), rev.revision_id)
    assert result.indexed_chunks == 2
    assert result.content_digest is not None and len(result.content_digest) == 64
    assert len(store.items) == 2
    assert store.items[0][0].chunk_start == 0
    assert store.items[1][0].chunk_start == 18
    assert all(item[0].source_revision_id == str(rev.revision_id) for item in store.items)
    assert all(call[1] is EmbeddingPurpose.PASSAGE for call in provider.calls)
    assert indexer.profile.dimensions == 2


@pytest.mark.asyncio
async def test_indexer_suppresses_obsolete_revision_before_provider_call() -> None:
    rev = revision()
    notebook = _Notebook({rev.revision_id: rev}, current=False)
    provider = _Provider()
    indexer = NotebookEmbeddingIndexer(notebook, _VectorStore(), provider, profile())
    result = await indexer.index_revision(SecurityContext(uuid4(), uuid4()), rev.revision_id)
    assert result.unavailable is True and result.indexed_chunks == 0
    assert provider.calls == []


@pytest.mark.asyncio
async def test_index_revision_reports_unavailable_and_rejects_provider_contract_errors() -> None:
    revision_id = uuid4()
    notebook = _Notebook({revision_id: None})
    indexer = NotebookEmbeddingIndexer(notebook, _VectorStore(), _Provider(), profile())
    unavailable = await indexer.index_revision(SecurityContext(uuid4(), uuid4()), revision_id)
    assert unavailable.unavailable is True
    assert unavailable.content_digest is None

    rev = revision(text="ordinary")
    for provider in (
        _Provider(wrong_count=True),
        _Provider(wrong_dimension=True),
        _Provider(wrong_type=True),
    ):
        indexer = NotebookEmbeddingIndexer(
            _Notebook({rev.revision_id: rev}), _VectorStore(), provider, profile()
        )
        with pytest.raises(EmbeddingContractError):
            await indexer.index_revision(SecurityContext(uuid4(), uuid4()), rev.revision_id)


@pytest.mark.asyncio
async def test_backfill_is_bounded_resumable_and_reports_partial_failures() -> None:
    good, missing, failed = revision(), revision(), revision(text="provider fails")
    entries = tuple(
        SimpleNamespace(entry_id=item.entry_id, revision=item) for item in (good, missing, failed)
    )
    notebook = _Notebook(
        {good.revision_id: good, missing.revision_id: None, failed.revision_id: failed}, entries
    )
    store = _VectorStore()
    indexer = NotebookEmbeddingIndexer(
        notebook,
        store,
        _Provider(fail_text="provider fails"),
        profile(),
    )
    result = await indexer.index_current_notebook(
        SecurityContext(uuid4(), uuid4()), page_size=20, max_entries=2
    )
    assert result.indexed_revisions == 1
    assert result.unavailable_revisions == 1
    assert result.indexed_chunks == 1
    assert result.next_before_entry_id == entries[-1].entry_id
    assert not result.failed_revision_ids
    partial = await indexer.index_current_notebook(
        SecurityContext(uuid4(), uuid4()), page_size=3, max_entries=3
    )
    assert partial.failed_revision_ids == (str(failed.revision_id),)
    assert partial.notes
    list_calls = [call for call in notebook.calls if call[0] == "list"]
    assert list_calls[-1][1]["page_size"] == 3
    for kwargs in ({"page_size": True}, {"page_size": 0}, {"max_entries": 1001}):
        with pytest.raises(ValueError):
            await indexer.index_current_notebook(SecurityContext(uuid4(), uuid4()), **kwargs)


@pytest.mark.asyncio
async def test_semantic_retrieval_requires_exactly_one_query_vector_and_passes_scope() -> None:
    context = SecurityContext(uuid4(), uuid4())
    store = _VectorStore()
    provider = _Provider()
    retrieval = SemanticNotebookRetrieval(store, provider, profile())
    request = RetrievalRequest("different wording", mode=RetrievalMode.SEMANTIC)
    await retrieval.search(context, request)
    assert provider.calls[-1][1] is EmbeddingPurpose.QUERY
    assert store.search_args[0] == context
    assert store.search_args[3]["limit"] == request.page_size

    class _WrongProvider:
        async def embed(self, texts, *, purpose):
            return ()

    with pytest.raises(EmbeddingContractError):
        await SemanticNotebookRetrieval(store, _WrongProvider(), profile()).search(context, request)
    with pytest.raises(ValueError):
        await retrieval.search(context, RetrievalRequest("x", mode=RetrievalMode.LEXICAL))

    class _BadVectorProvider:
        async def embed(self, texts, *, purpose):
            return ("not-a-vector",)

    with pytest.raises(EmbeddingContractError):
        await SemanticNotebookRetrieval(store, _BadVectorProvider(), profile()).search(
            context, request
        )


@dataclass
class _ProviderWithResult:
    result: tuple[object, ...]

    async def embed(self, texts, *, purpose):
        return self.result


@pytest.mark.asyncio
async def test_semantic_retrieval_checks_vector_dimensions_and_provider_result_count() -> None:
    context = SecurityContext(uuid4(), uuid4())
    request = RetrievalRequest("question", mode=RetrievalMode.HYBRID)
    store = _VectorStore()
    bad_size = _ProviderWithResult((EmbeddingVector((1.0, 2.0)), EmbeddingVector((2.0, 1.0))))
    with pytest.raises(EmbeddingContractError):
        await SemanticNotebookRetrieval(store, bad_size, profile()).search(context, request)
    wrong_dimensions = _ProviderWithResult((EmbeddingVector((1.0,)),))
    with pytest.raises(EmbeddingContractError):
        await SemanticNotebookRetrieval(store, wrong_dimensions, profile()).search(context, request)


@pytest.mark.asyncio
async def test_indexer_requires_definitive_current_owner_check_before_provider():
    rev = revision()
    context = SecurityContext(uuid4(), uuid4())
    vector_store = _VectorStore()
    provider = _Provider()

    class MissingCheck:
        async def get_revision_by_id(self, _context, _revision_id):
            return rev

    with pytest.raises(EmbeddingContractError, match="must verify"):
        await NotebookEmbeddingIndexer(
            MissingCheck(), vector_store, provider, profile()
        ).index_revision(context, rev.revision_id)

    class InvalidCheck(MissingCheck):
        async def is_current_revision(self, _context, _revision_id):
            return None

    with pytest.raises(EmbeddingContractError, match="invalid revision check"):
        await NotebookEmbeddingIndexer(
            InvalidCheck(), vector_store, provider, profile()
        ).index_revision(context, rev.revision_id)
    assert not provider.calls


@pytest.mark.asyncio
@pytest.mark.parametrize("check_mode", ["missing", "invalid", "unavailable"])
async def test_missing_current_check_via_registered_worker_retries_not_marks_stale(check_mode):
    from waxprep.background.registry import JobRegistry
    from waxprep.contracts.envelopes import MessageEnvelope, MessageKind
    from waxprep.notebook_embedding_jobs import (
        TASK_NAME,
        NotebookEmbeddingJobContributor,
        NotebookEmbeddingWorkItem,
        NotebookEmbeddingWorkPayload,
    )

    rev, context, work_id, lease = revision(), SecurityContext(uuid4(), uuid4()), uuid4(), uuid4()

    class MissingCheck:
        async def get_revision_by_id(self, _context, _revision_id):
            return rev

    class CheckedOwner(MissingCheck):
        async def is_current_revision(self, _context, _revision_id):
            if check_mode == "unavailable":
                raise TimeoutError("private upstream detail")
            return None

    owner = MissingCheck() if check_mode == "missing" else CheckedOwner()

    class Store:
        def __init__(self):
            self.retry_calls = []
            self.finish_calls = []

        async def claim_work(self, _context, _work_id, *, lease_seconds):
            return NotebookEmbeddingWorkItem(work_id, rev.revision_id, lease, 1)

        async def retry(self, *args, **kwargs):
            self.retry_calls.append(kwargs)
            return True

        async def finish(self, *args, **kwargs):
            self.finish_calls.append(kwargs)
            return True

    store, provider = Store(), _Provider()
    indexer = NotebookEmbeddingIndexer(owner, _VectorStore(), provider, profile())
    registry = JobRegistry()
    NotebookEmbeddingJobContributor(indexer, store).register_jobs(registry)
    envelope = MessageEnvelope[NotebookEmbeddingWorkPayload](
        message_id=uuid4(),
        message_kind=MessageKind.COMMAND,
        message_type=TASK_NAME,
        contract_version="1.0.0",
        correlation_id=work_id,
        causation_id=work_id,
        created_at=NOW,
        producer="test",
        payload=NotebookEmbeddingWorkPayload(
            work_id=work_id,
            revision_id=rev.revision_id,
            principal_id=context.principal_id,
            tenant_id=context.tenant_id,
        ),
    )
    result = await registry.execute(envelope.model_dump(mode="json"))
    assert result.status == "deferred"
    assert store.retry_calls[0]["failure_code"] == (
        "TimeoutError" if check_mode == "unavailable" else "EmbeddingContractError"
    )
    assert store.finish_calls == [] and provider.calls == []


def test_numeric_overflow_is_a_bounded_contract_error():
    for value in (10**400, 1e200, 1e308):
        with pytest.raises(EmbeddingContractError, match="out of range") as error:
            EmbeddingVector((value,))
        assert str(value) not in str(error.value)
    ref = EmbeddingReference("notebook", "s", "r", "loc", NOW, "a" * 64, 0, 1)
    with pytest.raises(EmbeddingContractError, match="cosine similarity"):
        SemanticCandidate(ref, 10**400, "p")
    # Existing float-squared norm policy can underflow tiny non-zero values.
    with pytest.raises(EmbeddingContractError, match="zero vectors"):
        EmbeddingVector((1e-300,))
