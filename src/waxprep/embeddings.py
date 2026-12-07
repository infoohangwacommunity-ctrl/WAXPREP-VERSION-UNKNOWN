"""Stage 38 provider-neutral embedding, versioned indexing, and reference contracts.

Vectors are derived representations, never source content or truth judgments. The
source owner must resolve every returned reference under the current trusted scope.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol, runtime_checkable
from uuid import UUID

from waxprep.notebook import NotebookRepository
from waxprep.retrieval import RetrievalMode, RetrievalPage, RetrievalRequest
from waxprep.security import SecurityContext

MAX_EMBEDDING_BATCH_SIZE = 64
MAX_EMBEDDING_DIMENSIONS = 2000
MAX_PROFILE_ID_LENGTH = 128
NOTEBOOK_REVISION_SOURCE_SYSTEM = "student_notebook_revision"


class EmbeddingError(Exception):
    """Base class for safe Stage 38 contract and provider failures."""


class EmbeddingContractError(EmbeddingError, ValueError):
    """An embedding request, vector, or profile is incompatible or invalid."""


class EmbeddingPurpose(StrEnum):
    """Input role where a model supports different query/document instructions."""

    QUERY = "query"
    PASSAGE = "passage"


@dataclass(frozen=True, slots=True)
class EmbeddingProfile:
    """Immutable identity and compatibility boundary for one embedding space."""

    profile_id: str
    provider: str
    model: str
    model_version: str
    dimensions: int
    max_input_characters: int = 8_000
    chunk_overlap_characters: int = 200
    batch_size: int = 32
    query_prefix: str = ""
    passage_prefix: str = ""
    output_dimensions_parameter: bool = False

    def __post_init__(self) -> None:
        for name in ("profile_id", "provider", "model", "model_version"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise EmbeddingContractError(f"{name} must be non-empty text")
            if len(value) > MAX_PROFILE_ID_LENGTH:
                raise EmbeddingContractError(f"{name} is too long")
        if (
            isinstance(self.dimensions, bool)
            or not isinstance(self.dimensions, int)
            or not 1 <= self.dimensions <= MAX_EMBEDDING_DIMENSIONS
        ):
            raise EmbeddingContractError("dimensions must be between 1 and 2000")
        if (
            isinstance(self.max_input_characters, bool)
            or not isinstance(self.max_input_characters, int)
            or not 1 <= self.max_input_characters <= 100_000
        ):
            raise EmbeddingContractError("max_input_characters must be between 1 and 100000")
        if (
            isinstance(self.chunk_overlap_characters, bool)
            or not isinstance(self.chunk_overlap_characters, int)
            or not 0 <= self.chunk_overlap_characters < self.max_input_characters
        ):
            raise EmbeddingContractError("chunk overlap must be smaller than the input limit")
        if any(
            not isinstance(value, str) or len(value) > 2_000
            for value in (self.query_prefix, self.passage_prefix)
        ):
            raise EmbeddingContractError("embedding instructions must be bounded text")
        if (
            len(self.query_prefix) >= self.max_input_characters
            or len(self.passage_prefix) >= self.max_input_characters
        ):
            raise EmbeddingContractError("embedding instructions must leave room for source text")
        if not isinstance(self.output_dimensions_parameter, bool):
            raise EmbeddingContractError("output_dimensions_parameter must be boolean")
        if (
            isinstance(self.batch_size, bool)
            or not isinstance(self.batch_size, int)
            or not 1 <= self.batch_size <= MAX_EMBEDDING_BATCH_SIZE
        ):
            raise EmbeddingContractError("batch_size must be between 1 and 64")

    @property
    def compatibility_fingerprint(self) -> str:
        """Canonical SHA-256 identity for every setting that can affect vectors."""
        manifest = {
            "profile_id": self.profile_id,
            "provider": self.provider,
            "model": self.model,
            "model_version": self.model_version,
            "dimensions": self.dimensions,
            "max_input_characters": self.max_input_characters,
            "chunk_overlap_characters": self.chunk_overlap_characters,
            "query_prefix": self.query_prefix,
            "passage_prefix": self.passage_prefix,
            "output_dimensions_parameter": self.output_dimensions_parameter,
        }
        canonical = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class EmbeddingVector:
    """Finite, non-zero vector produced by the selected embedding profile."""

    values: tuple[float, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.values, tuple) or not self.values:
            raise EmbeddingContractError("embedding values must be a non-empty tuple")
        if len(self.values) > MAX_EMBEDDING_DIMENSIONS:
            raise EmbeddingContractError("embedding exceeds the maximum supported dimensions")
        try:
            if any(
                isinstance(value, bool)
                or not isinstance(value, int | float)
                or not math.isfinite(value)
                for value in self.values
            ):
                raise EmbeddingContractError("embedding values must be finite numbers")
            magnitude_squared = math.fsum(float(value) ** 2 for value in self.values)
        except OverflowError:
            raise EmbeddingContractError("embedding numeric values are out of range") from None
        if magnitude_squared <= 0:
            raise EmbeddingContractError("zero vectors cannot be used for cosine similarity")

    def validate_profile(self, profile: EmbeddingProfile) -> None:
        """Reject silent comparisons between different vector dimensions."""
        if len(self.values) != profile.dimensions:
            raise EmbeddingContractError("embedding dimensions do not match the selected profile")


class EmbeddingProvider(Protocol):
    """Independent model capability; text generation is not an embedding operation."""

    async def embed(
        self, texts: tuple[str, ...], *, purpose: EmbeddingPurpose
    ) -> tuple[EmbeddingVector, ...]: ...


@runtime_checkable
class LifecycleManagedEmbeddingProvider(EmbeddingProvider, Protocol):
    """Embedding transport that explicitly owns async startup and cleanup."""

    async def start(self) -> None: ...

    async def stop(self) -> None: ...


@dataclass(frozen=True, slots=True)
class EmbeddingReference:
    """Address and exact source revision represented by one derived vector."""

    source_system: str
    source_id: str
    source_revision_id: str
    locator: str
    recorded_at: datetime | None
    content_digest: str
    chunk_start: int
    chunk_end: int

    def __post_init__(self) -> None:
        for name, limit in (
            ("source_system", 128),
            ("source_id", 256),
            ("source_revision_id", 256),
            ("locator", 1024),
        ):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip() or len(value) > limit:
                raise EmbeddingContractError(f"{name} is invalid")
        if self.recorded_at is not None and (
            not isinstance(self.recorded_at, datetime) or self.recorded_at.utcoffset() is None
        ):
            raise EmbeddingContractError("recorded_at must be timezone-aware or None")
        if len(self.content_digest) != 64 or any(
            ch not in "0123456789abcdef" for ch in self.content_digest
        ):
            raise EmbeddingContractError("content_digest must be a lowercase SHA-256 digest")
        if (
            isinstance(self.chunk_start, bool)
            or isinstance(self.chunk_end, bool)
            or self.chunk_start < 0
            or self.chunk_end <= self.chunk_start
        ):
            raise EmbeddingContractError("chunk span must be a valid half-open character range")


@dataclass(frozen=True, slots=True)
class SemanticCandidate:
    """A source reference and cosine similarity, never a calibrated confidence."""

    reference: EmbeddingReference
    similarity: float
    profile_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.reference, EmbeddingReference):
            raise TypeError("reference must be an EmbeddingReference")
        if (
            isinstance(self.similarity, bool)
            or not isinstance(self.similarity, int | float)
            or not -1.000001 <= self.similarity <= 1.000001
            or not math.isfinite(self.similarity)
        ):
            raise EmbeddingContractError("cosine similarity must be finite and within [-1, 1]")
        if not isinstance(self.profile_id, str) or not self.profile_id.strip():
            raise EmbeddingContractError("profile_id must be non-empty")


class EmbeddingRepository(Protocol):
    """Owner-scoped storage of derived vectors and source references."""

    async def upsert(
        self,
        context: SecurityContext,
        reference: EmbeddingReference,
        profile: EmbeddingProfile,
        vector: EmbeddingVector,
    ) -> None: ...

    async def search(
        self,
        context: SecurityContext,
        profile: EmbeddingProfile,
        vector: EmbeddingVector,
        *,
        source_systems: tuple[str, ...] | None,
        limit: int,
        request: RetrievalRequest,
    ) -> RetrievalPage: ...


@dataclass(frozen=True, slots=True)
class IndexingResult:
    """Accurate bounded outcome for one revision indexing attempt."""

    indexed_chunks: int
    source_revision_id: str
    content_digest: str | None
    unavailable: bool = False


@dataclass(frozen=True, slots=True)
class NotebookBackfillResult:
    """Bounded current-entry backfill outcome, resumable with the returned cursor."""

    indexed_revisions: int
    indexed_chunks: int
    unavailable_revisions: int
    failed_revision_ids: tuple[str, ...]
    next_before_updated_at: datetime | None = None
    next_before_entry_id: UUID | None = None
    notes: tuple[str, ...] = ()


def _chunks(text: str, profile: EmbeddingProfile) -> tuple[tuple[int, int, str], ...]:
    """Split content using explicit bounded character spans without language rules."""
    content_limit = profile.max_input_characters - len(profile.passage_prefix)
    if len(text) <= content_limit:
        return ((0, len(text), text),)
    step = content_limit - min(profile.chunk_overlap_characters, content_limit - 1)
    return tuple(
        (start, min(len(text), start + content_limit), text[start : start + content_limit])
        for start in range(0, len(text), step)
    )


class NotebookEmbeddingIndexer:
    """Index current Notebook revisions through their owner, idempotently by profile."""

    source_system = NOTEBOOK_REVISION_SOURCE_SYSTEM

    def __init__(
        self,
        notebook: NotebookRepository,
        repository: EmbeddingRepository,
        provider: EmbeddingProvider,
        profile: EmbeddingProfile,
    ) -> None:
        for name, value in (
            ("notebook", notebook),
            ("repository", repository),
            ("provider", provider),
        ):
            if value is None:
                raise TypeError(f"{name} is required")
        self._notebook = notebook
        self._repository = repository
        self._provider = provider
        self._profile = profile

    @property
    def profile(self) -> EmbeddingProfile:
        """Return the immutable active indexing/search profile."""
        return self._profile

    async def index_revision(self, context: SecurityContext, revision_id: UUID) -> IndexingResult:
        """Resolve an active revision from the Notebook owner before embedding it."""
        revision = await self._notebook.get_revision_by_id(context, revision_id)
        if revision is None:
            return IndexingResult(0, str(revision_id), None, unavailable=True)
        is_current = getattr(self._notebook, "is_current_revision", None)
        if not callable(is_current):
            raise EmbeddingContractError("notebook owner must verify the current revision")
        current = await is_current(context, revision_id)
        if not isinstance(current, bool):
            raise EmbeddingContractError("notebook owner returned an invalid revision check")
        if not current:
            return IndexingResult(0, str(revision_id), None, unavailable=True)
        text = f"{revision.title}\n{revision.content}"
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        chunks = _chunks(text, self._profile)
        indexed = 0
        for offset in range(0, len(chunks), self._profile.batch_size):
            batch = chunks[offset : offset + self._profile.batch_size]
            vectors = await self._provider.embed(
                tuple(chunk[2] for chunk in batch), purpose=EmbeddingPurpose.PASSAGE
            )
            if len(vectors) != len(batch):
                raise EmbeddingContractError("provider returned a different number of vectors")
            for start, end, _content, vector in zip(
                (item[0] for item in batch),
                (item[1] for item in batch),
                (item[2] for item in batch),
                vectors,
                strict=True,
            ):
                if not isinstance(vector, EmbeddingVector):
                    raise EmbeddingContractError("provider returned an invalid vector")
                vector.validate_profile(self._profile)
                reference = EmbeddingReference(
                    source_system=self.source_system,
                    source_id=str(revision.revision_id),
                    source_revision_id=str(revision.revision_id),
                    locator=(
                        f"entry:{revision.entry_id}:revision:{revision.revision_number}"
                        f":chars:{start}-{end}"
                    ),
                    recorded_at=revision.created_at,
                    content_digest=digest,
                    chunk_start=start,
                    chunk_end=end,
                )
                await self._repository.upsert(context, reference, self._profile, vector)
                indexed += 1
        return IndexingResult(indexed, str(revision.revision_id), digest)

    async def index_current_notebook(
        self,
        context: SecurityContext,
        *,
        page_size: int = 20,
        max_entries: int = 100,
        before_updated_at: datetime | None = None,
        before_entry_id: UUID | None = None,
    ) -> NotebookBackfillResult:
        """Index one bounded page of active entries; callers can safely resume."""
        if (
            isinstance(page_size, bool)
            or not isinstance(page_size, int)
            or isinstance(max_entries, bool)
            or not isinstance(max_entries, int)
            or not 1 <= page_size <= 100
            or not 1 <= max_entries <= 1_000
        ):
            raise ValueError("backfill bounds are invalid")
        if page_size > max_entries:
            page_size = max_entries
        page = await self._notebook.list_active_entries(
            context,
            page_size=page_size,
            before_updated_at=before_updated_at,
            before_entry_id=before_entry_id,
        )
        indexed_revisions = indexed_chunks = unavailable = 0
        failed: list[str] = []
        for entry in page.entries[:max_entries]:
            try:
                result = await self.index_revision(context, entry.revision.revision_id)
            except Exception:
                failed.append(str(entry.revision.revision_id))
                continue
            if result.unavailable:
                unavailable += 1
            else:
                indexed_revisions += 1
                indexed_chunks += result.indexed_chunks
        notes: tuple[str, ...] = ()
        if failed:
            notes = ("Some revisions failed indexing and can be retried individually.",)
        return NotebookBackfillResult(
            indexed_revisions=indexed_revisions,
            indexed_chunks=indexed_chunks,
            unavailable_revisions=unavailable,
            failed_revision_ids=tuple(failed),
            next_before_updated_at=page.next_before_updated_at,
            next_before_entry_id=page.next_before_entry_id,
            notes=notes,
        )


class SemanticNotebookRetrieval:
    """Adapt Stage 38's exact, scope-bound vector search to Stage 37 hit values."""

    source_system = "semantic_notebook"

    def __init__(
        self,
        repository: EmbeddingRepository,
        provider: EmbeddingProvider,
        profile: EmbeddingProfile,
    ) -> None:
        self._repository = repository
        self._provider = provider
        self._profile = profile

    async def search(self, context: SecurityContext, request: RetrievalRequest) -> RetrievalPage:
        if request.mode not in (RetrievalMode.SEMANTIC, RetrievalMode.HYBRID):
            raise ValueError("semantic retrieval requires semantic or hybrid mode")
        query_vectors = await self._provider.embed((request.query,), purpose=EmbeddingPurpose.QUERY)
        if len(query_vectors) != 1:
            raise EmbeddingContractError("provider must return exactly one query embedding")
        vector = query_vectors[0]
        if not isinstance(vector, EmbeddingVector):
            raise EmbeddingContractError("provider returned an invalid query vector")
        vector.validate_profile(self._profile)
        return await self._repository.search(
            context,
            self._profile,
            vector,
            source_systems=request.source_systems,
            limit=min(100, request.page_size),
            request=request,
        )


__all__ = [
    "EmbeddingContractError",
    "EmbeddingError",
    "EmbeddingProfile",
    "EmbeddingPurpose",
    "EmbeddingReference",
    "EmbeddingRepository",
    "EmbeddingVector",
    "IndexingResult",
    "NotebookBackfillResult",
    "NotebookEmbeddingIndexer",
    "SemanticCandidate",
    "SemanticNotebookRetrieval",
]
