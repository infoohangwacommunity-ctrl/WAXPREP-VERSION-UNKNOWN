"""Read-only adapters exposing existing conversation and Stage 33B operations to CI.

These adapters translate owner-owned source records into provenance-bearing
context evidence. They neither write source data nor establish authentication.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from waxprep.context.intelligence import (
    MAX_EVIDENCE_CONTENT_CHARACTERS,
    MAX_RESULT_BYTES,
    SOURCE_CONTENT_OMITTED_NOTE,
    CapabilityDescriptor,
    Evidence,
    EvidenceKind,
    InvestigationRequest,
    PlanRejectedError,
    ToolResult,
)
from waxprep.conversation_history import (
    CONVERSATION_HISTORY_SOURCE_SYSTEM,
    DEFAULT_HISTORY_PAGE_SIZE,
    MAX_HISTORY_PAGE_SIZE,
    ConversationHistoryRepository,
    ConversationRecord,
)
from waxprep.notebook import (
    NotebookEntry,
    NotebookRepository,
    NotebookRevision,
)
from waxprep.notebook_knowledge import (
    KnowledgeClaimStance,
    KnowledgeClaimState,
    NotebookKnowledgeClaim,
    NotebookKnowledgeRepository,
)
from waxprep.relationship_discovery import (
    DEFAULT_CROSS_SOURCE_LINKS,
    CrossSourceRelationshipLink,
    CrossSourceRelationshipLinkPage,
    RelationshipAssertion,
    RelationshipAssertionPage,
    RelationshipDiscoveryRepository,
)
from waxprep.retrieval import (
    RetrievalFilter,
    RetrievalFilterOperator,
    RetrievalMode,
    RetrievalRequest,
    RetrievalSortOrder,
    RetrievalSource,
)
from waxprep.security import SecurityContext


class _Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class StructuredFilterArguments(_Arguments):
    field: str = Field(min_length=3, max_length=160)
    operator: RetrievalFilterOperator
    value: str | tuple[str, ...]


class SearchArguments(_Arguments):
    query: str = Field(min_length=1, max_length=2_000)
    page_size: int = Field(default=20, ge=1, le=100)
    recorded_after: datetime | None = None
    recorded_before: datetime | None = None
    source_systems: tuple[str, ...] | None = Field(default=None, min_length=1, max_length=8)
    mode: RetrievalMode = RetrievalMode.LEXICAL
    sort_order: RetrievalSortOrder = RetrievalSortOrder.RELEVANCE
    filters: tuple[StructuredFilterArguments, ...] = Field(default=(), max_length=20)
    cursor: str | None = Field(default=None, max_length=262_144)


class RecentConversationArguments(_Arguments):
    conversation_id: UUID
    page_size: int = Field(default=25, ge=1, le=MAX_HISTORY_PAGE_SIZE)
    before_order: int | None = Field(default=None, ge=1)


class ConversationDiscoveryArguments(_Arguments):
    page_size: int = Field(default=DEFAULT_HISTORY_PAGE_SIZE, ge=1, le=MAX_HISTORY_PAGE_SIZE)
    before_created_at: datetime | None = None
    before_conversation_id: UUID | None = None


class ConversationRecordResolutionArguments(_Arguments):
    record_id: UUID


class NotebookEntryPageArguments(_Arguments):
    page_size: int = Field(default=20, ge=1, le=100)
    before_updated_at: datetime | None = None
    before_entry_id: UUID | None = None


class NotebookEntryReadArguments(_Arguments):
    entry_id: UUID


class NotebookKnowledgeArguments(_Arguments):
    notebook_entry_ids: tuple[UUID, ...] = Field(min_length=1, max_length=10)
    limit: int = Field(default=10, ge=1, le=20)
    before_recorded_at: datetime | None = None
    before_claim_id: UUID | None = None


class RelevantAssertionsArguments(_Arguments):
    objective: str = Field(min_length=1, max_length=12_000)
    limit: int = Field(default=10, ge=1, le=20)
    before_discovered_at: datetime | None = None
    before_assertion_id: UUID | None = None


class CrossSourceLinksArguments(_Arguments):
    assertion_ids: tuple[UUID, ...] = Field(min_length=1, max_length=50)
    limit: int = Field(default=DEFAULT_CROSS_SOURCE_LINKS, ge=1, le=100)


class RelationshipDiscoveryReader(Protocol):
    """Read-only subset of the relationship-discovery domain service."""

    async def find_relevant(
        self,
        context: SecurityContext,
        objective: str,
        *,
        limit: int = 20,
        before_discovered_at: datetime | None = None,
        before_assertion_id: UUID | None = None,
    ) -> RelationshipAssertionPage: ...

    async def find_cross_source_links(
        self,
        context: SecurityContext,
        assertion_ids: tuple[UUID, ...],
        *,
        limit: int = DEFAULT_CROSS_SOURCE_LINKS,
    ) -> CrossSourceRelationshipLinkPage: ...


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _cursor_stream_fingerprint(arguments: BaseModel) -> str:
    """Bind a page cursor to the canonical non-position arguments of its stream."""
    values = arguments.model_dump(mode="json")
    for name in tuple(values):
        if name == "cursor" or name.startswith("before_"):
            values.pop(name, None)
    encoded = json.dumps(values, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _capability_descriptor(name: str, purpose: str, model: type[BaseModel]) -> CapabilityDescriptor:
    return CapabilityDescriptor(
        name=name,
        purpose=purpose,
        input_schema=model.model_json_schema(),
        max_result_bytes=MAX_RESULT_BYTES,
        read_only=True,
    )


class LexicalSearchCapability:
    """Discover owner-scoped lexical candidates without loading original text."""

    name = "retrieval.search"
    argument_model = SearchArguments
    descriptor = _capability_descriptor(
        name,
        "Search selected or all registered, owner-authorized sources with open-vocabulary "
        "lexical, exact-phrase, fuzzy-lexical, semantic or hybrid matching when configured; "
        "inclusive recorded-time bounds; and allowlisted, source-qualified structured filters "
        "for supported modes. Results are ranked source references, never verified facts. "
        "Semantic and hybrid matching require an explicitly composed Stage 38 provider and "
        "Notebook embeddings. Rank fusion uses ordinal reciprocal ranks, never raw-score comparison, "
        "ordering, never raw-score comparison. Resolve each result "
        "through its source owner. Continue with the returned cursor; pages are bounded.",
        argument_model,
    )

    def __init__(self, source: RetrievalSource) -> None:
        self._source = source

    @staticmethod
    def _request(arguments: SearchArguments) -> RetrievalRequest:
        try:
            return RetrievalRequest(
                query=arguments.query,
                page_size=arguments.page_size,
                recorded_after=arguments.recorded_after,
                recorded_before=arguments.recorded_before,
                cursor=arguments.cursor,
                source_systems=arguments.source_systems,
                mode=arguments.mode,
                sort_order=arguments.sort_order,
                filters=tuple(
                    RetrievalFilter(item.field, item.operator, item.value)
                    for item in arguments.filters
                ),
            )
        except (TypeError, ValueError) as error:
            raise PlanRejectedError("retrieval search arguments are invalid") from error

    def validate_context(
        self,
        arguments: BaseModel,
        request: InvestigationRequest,
        evidence: tuple[Evidence, ...],
    ) -> None:
        if not isinstance(arguments, SearchArguments):
            raise PlanRejectedError("retrieval search arguments are invalid")
        search = self._request(arguments)
        fingerprint = search.fingerprint()
        cursors = [
            item.metadata
            for item in evidence
            if item.metadata.get("retrieval_query_fingerprint") == fingerprint
            and "retrieval_cursor" in item.metadata
        ]
        if search.cursor is None and cursors:
            raise PlanRejectedError("retrieval continuation cursor is required")
        if search.cursor is not None and not any(
            item.get("retrieval_cursor") == search.cursor for item in cursors
        ):
            raise PlanRejectedError("retrieval cursor was not returned by earlier evidence")
        del request

    async def execute(self, context: SecurityContext, arguments: BaseModel) -> ToolResult:
        if not isinstance(arguments, SearchArguments):
            raise TypeError("arguments must be SearchArguments")
        request = self._request(arguments)
        page = await self._source.search(context, request)
        fingerprint = request.fingerprint()
        retrieved_at = _now()
        evidence = [
            Evidence(
                evidence_id=f"retrieval-hit:{hit.source_system}:{hit.source_id}",
                source_system=hit.source_system,
                source_id=hit.source_id,
                source_locator=hit.source_locator,
                kind=EvidenceKind.SEARCH_RESULT,
                content=(
                    f"Retrieval candidate (strategy={hit.strategy.value}, "
                    f"source-local measurement={hit.score!r}, "
                    f"fusion rank score={hit.fusion_score!r}). A similarity or rank measurement "
                    "is not semantic confirmation, calibrated confidence, independent evidence, "
                    "or proof of factual truth; "
                    "resolve the original record through its source owner."
                ),
                recorded_at=hit.recorded_at.isoformat() if hit.recorded_at else None,
                retrieved_at=retrieved_at,
                metadata={
                    "retrieval_method": hit.strategy.value,
                    "retrieval_score": str(hit.score),
                    "retrieval_query_fingerprint": fingerprint,
                    **(
                        {"source_rank": str(hit.source_rank)} if hit.source_rank is not None else {}
                    ),
                    **(
                        {"fusion_score": str(hit.fusion_score)}
                        if hit.fusion_score is not None
                        else {}
                    ),
                },
            )
            for hit in page.hits
        ]
        notes: tuple[str, ...] = page.notes
        cursor_ids: tuple[str, ...] = ()
        if page.next_cursor is not None:
            cursor_digest = hashlib.sha256(page.next_cursor.encode("utf-8")).hexdigest()[:12]
            cursor_id = f"retrieval-cursor:{fingerprint[:24]}:{cursor_digest}"
            evidence.append(
                Evidence(
                    evidence_id=cursor_id,
                    source_system="retrieval",
                    source_id=self._source.source_system,
                    source_locator=None,
                    kind=EvidenceKind.METADATA,
                    content="More matching candidates may be read by continuing this search.",
                    retrieved_at=retrieved_at,
                    metadata={
                        "retrieval_query_fingerprint": fingerprint,
                        "retrieval_cursor": page.next_cursor,
                    },
                )
            )
            notes = tuple(
                dict.fromkeys((
                    *notes,
                    "This page is incomplete; continue with the returned cursor to inspect more candidates.",
                ))
            )
            cursor_ids = (cursor_id,)
        return ToolResult(
            evidence=tuple(evidence),
            notes=notes,
            continuation_evidence_ids=cursor_ids,
        )


class AssertionResolutionArguments(_Arguments):
    assertion_id: UUID


class NotebookRevisionResolutionArguments(_Arguments):
    revision_id: UUID


class KnowledgeClaimResolutionArguments(_Arguments):
    claim_id: UUID


def _validate_search_reference(
    source_system: str,
    source_id: UUID,
    request: InvestigationRequest,
    evidence: tuple[Evidence, ...],
) -> None:
    if not any(
        item.source_system == source_system
        and item.source_id == str(source_id)
        and item.kind is EvidenceKind.SEARCH_RESULT
        for item in evidence
    ):
        raise PlanRejectedError("source record must be discovered by earlier retrieval evidence")
    del request


class AssertionResolutionCapability:
    """Resolve one Stage 33B candidate through its source-owning repository."""

    name = "relationship.resolve_assertion"
    argument_model = AssertionResolutionArguments
    descriptor = _capability_descriptor(
        name,
        "Resolve a discovered Stage 33B assertion candidate. It remains an unverified "
        "candidate; discovery or retrieval does not establish truth.",
        argument_model,
    )

    def __init__(self, repository: RelationshipDiscoveryRepository) -> None:
        self._repository = repository

    def validate_context(
        self, arguments: BaseModel, request: InvestigationRequest, evidence: tuple[Evidence, ...]
    ) -> None:
        if not isinstance(arguments, AssertionResolutionArguments):
            raise PlanRejectedError("assertion-resolution arguments are invalid")
        _validate_search_reference(
            "relationship_discovery", arguments.assertion_id, request, evidence
        )

    async def execute(self, context: SecurityContext, arguments: BaseModel) -> ToolResult:
        if not isinstance(arguments, AssertionResolutionArguments):
            raise TypeError("arguments must be AssertionResolutionArguments")
        item = await self._repository.get_assertion_by_id(context, arguments.assertion_id)
        if item is None:
            return ToolResult(
                evidence=(), notes=("The assertion is no longer available in this owner scope.",)
            )
        candidate = item.candidate
        content = (
            f"Unverified relationship candidate: {candidate.subject} {candidate.predicate} "
            f"{candidate.object}. Source excerpt: {candidate.evidence}"
        )
        if candidate.temporal_context:
            content += f" Temporal context (un-normalized): {candidate.temporal_context}."
        return ToolResult(
            evidence=(
                Evidence(
                    evidence_id=f"relationship-assertion:{item.assertion_id}",
                    source_system="relationship_discovery",
                    source_id=str(item.assertion_id),
                    source_locator=f"{item.source.source_system}:{item.source.source_id}:{item.source.source_locator or ''}",
                    kind=EvidenceKind.DERIVED_CANDIDATE,
                    content=content,
                    recorded_at=item.discovered_at.isoformat(),
                    retrieved_at=_now(),
                    metadata={
                        "discovery_id": str(item.discovery_id),
                        "model_confidence_uncalibrated": str(candidate.model_confidence),
                        "candidate_not_truth": "true",
                    },
                ),
            )
        )


class NotebookRevisionResolutionCapability:
    """Resolve the exact immutable active Notebook revision returned by search."""

    name = "notebook.resolve_revision"
    argument_model = NotebookRevisionResolutionArguments
    descriptor = _capability_descriptor(
        name,
        "Resolve a discovered immutable Notebook revision, preserving its recorded, "
        "observed and valid-time fields and source references.",
        argument_model,
    )

    def __init__(self, repository: NotebookRepository) -> None:
        self._repository = repository

    def validate_context(
        self, arguments: BaseModel, request: InvestigationRequest, evidence: tuple[Evidence, ...]
    ) -> None:
        if not isinstance(arguments, NotebookRevisionResolutionArguments):
            raise PlanRejectedError("Notebook revision-resolution arguments are invalid")
        _validate_search_reference(
            "student_notebook_revision", arguments.revision_id, request, evidence
        )

    async def execute(self, context: SecurityContext, arguments: BaseModel) -> ToolResult:
        if not isinstance(arguments, NotebookRevisionResolutionArguments):
            raise TypeError("arguments must be NotebookRevisionResolutionArguments")
        revision = await self._repository.get_revision_by_id(context, arguments.revision_id)
        if revision is None:
            return ToolResult(
                evidence=(), notes=("The Notebook revision is no longer active or in scope.",)
            )
        return ToolResult(evidence=(self._revision_evidence(revision),))

    @staticmethod
    def _revision_evidence(revision: NotebookRevision) -> Evidence:
        return Evidence(
            evidence_id=f"student-notebook-revision:{revision.revision_id}",
            source_system="student_notebook_revision",
            source_id=str(revision.revision_id),
            source_locator=f"entry:{revision.entry_id}:revision:{revision.revision_number}",
            kind=EvidenceKind.NOTEBOOK_ENTRY,
            content=f"{revision.title}\n{revision.content}",
            recorded_at=revision.created_at.isoformat(),
            retrieved_at=_now(),
            metadata={
                "entry_id": str(revision.entry_id),
                "revision_number": str(revision.revision_number),
                "entry_kind": revision.kind.value,
                "observed_at": revision.observed_at.isoformat() if revision.observed_at else "",
                "valid_from": revision.valid_from.isoformat() if revision.valid_from else "",
                "valid_until": revision.valid_until.isoformat() if revision.valid_until else "",
                "source_reference_count": str(len(revision.source_references)),
            },
        )


class KnowledgeClaimResolutionCapability:
    """Resolve a Stage 36 source-specific claim without adjudicating its truth."""

    name = "notebook_knowledge.resolve_claim"
    argument_model = KnowledgeClaimResolutionArguments
    descriptor = _capability_descriptor(
        name,
        "Resolve a discovered Notebook knowledge claim, retaining its stance, curation "
        "state, evidence roles and recorded/observed/valid times. This does not judge truth.",
        argument_model,
    )

    def __init__(self, repository: NotebookKnowledgeRepository) -> None:
        self._repository = repository

    def validate_context(
        self, arguments: BaseModel, request: InvestigationRequest, evidence: tuple[Evidence, ...]
    ) -> None:
        if not isinstance(arguments, KnowledgeClaimResolutionArguments):
            raise PlanRejectedError("knowledge-claim resolution arguments are invalid")
        _validate_search_reference(
            "student_notebook_knowledge", arguments.claim_id, request, evidence
        )

    async def execute(self, context: SecurityContext, arguments: BaseModel) -> ToolResult:
        if not isinstance(arguments, KnowledgeClaimResolutionArguments):
            raise TypeError("arguments must be KnowledgeClaimResolutionArguments")
        claim = await self._repository.get_claim_by_id(context, arguments.claim_id)
        if claim is None:
            return ToolResult(
                evidence=(), notes=("The knowledge claim is unavailable in this owner scope.",)
            )
        evidence_lines = tuple(f"[{item.role.value}] {item.excerpt}" for item in claim.evidence)
        content = (
            f"Source-specific relationship candidate: {claim.subject_label} {claim.predicate} "
            f"{claim.object_label}; stance={claim.stance.value}; state={claim.state.value}. "
            "The claim's curation state and stance are not a truth adjudication. Evidence: "
            + " | ".join(evidence_lines)
        )
        return ToolResult(
            evidence=(
                Evidence(
                    evidence_id=f"notebook-knowledge-claim:{claim.claim_id}:r{claim.revision}",
                    source_system="student_notebook_knowledge",
                    source_id=str(claim.claim_id),
                    source_locator=f"claim-revision:{claim.revision}",
                    kind=EvidenceKind.DERIVED_CANDIDATE,
                    content=content,
                    recorded_at=claim.recorded_at.isoformat(),
                    retrieved_at=_now(),
                    metadata={
                        "revision": str(claim.revision),
                        "stance": claim.stance.value,
                        "state": claim.state.value,
                        "observed_at": claim.observed_at.isoformat() if claim.observed_at else "",
                        "valid_from": claim.valid_from.isoformat() if claim.valid_from else "",
                        "valid_until": claim.valid_until.isoformat() if claim.valid_until else "",
                        "candidate_not_truth": "true",
                    },
                ),
            )
        )


class ConversationDiscoveryCapability:
    """List bounded owner-private conversation metadata without message bodies."""

    name = "conversation.list_metadata"
    argument_model = ConversationDiscoveryArguments
    descriptor = _capability_descriptor(
        name,
        "List bounded conversation metadata for the current owner, newest first. "
        "This does not search or return message text.",
        argument_model,
    )

    def __init__(self, repository: ConversationHistoryRepository) -> None:
        self._repository = repository

    def validate_context(
        self,
        arguments: BaseModel,
        request: InvestigationRequest,
        evidence: tuple[Evidence, ...],
    ) -> None:
        if not isinstance(arguments, ConversationDiscoveryArguments):
            raise PlanRejectedError("conversation-discovery arguments are invalid")
        if (arguments.before_created_at is None) != (arguments.before_conversation_id is None):
            raise PlanRejectedError("conversation cursor is incomplete")
        if arguments.before_conversation_id is None:
            if any("next_before_created_at" in item.metadata for item in evidence):
                raise PlanRejectedError("conversation continuation cursor is required")
            del request
            return
        before_created_at = arguments.before_created_at
        assert before_created_at is not None
        valid_cursor = any(
            item.metadata.get("next_before_created_at") == before_created_at.isoformat()
            and item.metadata.get("next_before_conversation_id")
            == str(arguments.before_conversation_id)
            for item in evidence
            if "next_before_created_at" in item.metadata
        )
        if not valid_cursor:
            raise PlanRejectedError("conversation cursor was not returned by earlier evidence")
        del request

    async def execute(self, context: SecurityContext, arguments: BaseModel) -> ToolResult:
        if not isinstance(arguments, ConversationDiscoveryArguments):
            raise TypeError("arguments must be ConversationDiscoveryArguments")
        page = await self._repository.list_conversations(
            context,
            page_size=arguments.page_size,
            before_created_at=arguments.before_created_at,
            before_conversation_id=arguments.before_conversation_id,
        )
        retrieved_at = _now()
        evidence_list = [
            Evidence(
                evidence_id=f"conversation:{conversation.conversation_id}",
                source_system="conversation_history",
                source_id=str(conversation.conversation_id),
                source_locator=None,
                kind=EvidenceKind.METADATA,
                content="Authorized conversation metadata; original message content not loaded.",
                recorded_at=conversation.created_at.isoformat(),
                retrieved_at=retrieved_at,
                metadata={
                    "conversation_id": str(conversation.conversation_id),
                    "created_at": conversation.created_at.isoformat(),
                },
            )
            for conversation in page.conversations
        ]
        notes: tuple[str, ...] = ()
        if page.next_before_created_at is not None and page.next_before_conversation_id is not None:
            cursor_created_at = page.next_before_created_at
            cursor_conversation_id = page.next_before_conversation_id
            evidence_list.append(
                Evidence(
                    evidence_id=f"conversation-cursor:{cursor_conversation_id}",
                    source_system="conversation_history",
                    source_id=str(cursor_conversation_id),
                    kind=EvidenceKind.METADATA,
                    content="Opaque keyset position for continuing this authorized metadata listing.",
                    retrieved_at=retrieved_at,
                    metadata={
                        "next_before_created_at": cursor_created_at.isoformat(),
                        "next_before_conversation_id": str(cursor_conversation_id),
                    },
                )
            )
            notes = ("Older conversation metadata is available through the returned cursor.",)
        cursor_ids = tuple(
            item.evidence_id
            for item in evidence_list
            if item.evidence_id.startswith("conversation-cursor:")
        )
        return ToolResult(
            evidence=tuple(evidence_list), notes=notes, continuation_evidence_ids=cursor_ids
        )


# Reserve room below both the executor byte limit and the planner input character
# limit. Decide whole-record inclusion after building every bounded placeholder, so
# no page member or cursor is sacrificed to make a large record fit.
_CONVERSATION_RESULT_BUDGET = 110_000
_CONVERSATION_OMITTED_PLACEHOLDER = (
    "Original conversation-record content omitted due to context source limits."
)
_CONVERSATION_EMPTY_PLACEHOLDER = "Original conversation record is empty."


def _conversation_record_evidence(
    record: ConversationRecord, retrieved_at: str, *, omit: bool
) -> Evidence:
    return Evidence(
        evidence_id=f"conversation-record:{record.record_id}",
        source_system=CONVERSATION_HISTORY_SOURCE_SYSTEM,
        source_id=str(record.record_id),
        source_locator=f"conversation:{record.conversation_id}:order:{record.order_number}",
        kind=EvidenceKind.METADATA if omit or not record.content else EvidenceKind.ORIGINAL,
        content=(
            _CONVERSATION_OMITTED_PLACEHOLDER
            if omit
            else record.content or _CONVERSATION_EMPTY_PLACEHOLDER
        ),
        content_omitted=omit,
        recorded_at=record.recorded_at.isoformat(),
        retrieved_at=retrieved_at,
        metadata={
            "conversation_id": str(record.conversation_id),
            "order_number": str(record.order_number),
            "speaker": record.speaker.value,
            "completion": record.completion.value if record.completion is not None else "unknown",
        },
    )


def _conversation_result(
    records: tuple[ConversationRecord, ...],
    retrieved_at: str,
    cursor: Evidence | None = None,
) -> ToolResult:
    items = [_conversation_record_evidence(record, retrieved_at, omit=True) for record in records]
    cursor_ids = (cursor.evidence_id,) if cursor is not None else ()
    # Account for notes, cursor, UTF-8 and JSON escaping, not just Python length.
    notes: tuple[str, ...] = (SOURCE_CONTENT_OMITTED_NOTE,)
    if cursor is not None:
        notes += ("Older conversation records are available through the returned cursor.",)
    cursor_items = (cursor,) if cursor is not None else ()
    for index, record in enumerate(records):
        if len(record.content) > MAX_EVIDENCE_CONTENT_CHARACTERS:
            continue
        full = _conversation_record_evidence(record, retrieved_at, omit=False)
        candidate = (*items[:index], full, *items[index + 1 :], *cursor_items)
        size = len(
            ToolResult(evidence=candidate, notes=notes, continuation_evidence_ids=cursor_ids)
            .model_dump_json()
            .encode("utf-8")
        )
        if size <= _CONVERSATION_RESULT_BUDGET:
            items[index] = full
    if not any(item.content_omitted for item in items):
        notes = tuple(note for note in notes if note != SOURCE_CONTENT_OMITTED_NOTE)
    return ToolResult(
        evidence=(*items, *cursor_items), notes=notes, continuation_evidence_ids=cursor_ids
    )


class ConversationRecordResolutionCapability:
    """Resolve a known original conversation record within the trusted owner scope."""

    name = "conversation.resolve_record"
    argument_model = ConversationRecordResolutionArguments
    descriptor = _capability_descriptor(
        name,
        "Resolve one known conversation record ID; original text may be omitted at limits, subject to "
        "owner authorization. Unknown or inaccessible IDs return no evidence.",
        argument_model,
    )

    def __init__(self, repository: ConversationHistoryRepository) -> None:
        self._repository = repository

    def validate_context(
        self,
        arguments: BaseModel,
        request: InvestigationRequest,
        evidence: tuple[Evidence, ...],
    ) -> None:
        if not isinstance(arguments, ConversationRecordResolutionArguments):
            raise PlanRejectedError("source resolution arguments are invalid")
        known_record_ids = {
            item.source_id
            for item in evidence
            if item.source_system == CONVERSATION_HISTORY_SOURCE_SYSTEM
            and item.kind
            in {
                EvidenceKind.ORIGINAL,
                EvidenceKind.DERIVED_CANDIDATE,
                EvidenceKind.SEARCH_RESULT,
            }
        }
        for item in evidence:
            if item.kind is EvidenceKind.RELATIONSHIP_CANDIDATE:
                if item.metadata.get("left_source_system") == CONVERSATION_HISTORY_SOURCE_SYSTEM:
                    known_record_ids.add(item.metadata["left_source_id"])
                if item.metadata.get("right_source_system") == CONVERSATION_HISTORY_SOURCE_SYSTEM:
                    known_record_ids.add(item.metadata["right_source_id"])
        if str(arguments.record_id) not in known_record_ids:
            raise PlanRejectedError("record ID was not referenced by current evidence")
        del request

    async def execute(self, context: SecurityContext, arguments: BaseModel) -> ToolResult:
        if not isinstance(arguments, ConversationRecordResolutionArguments):
            raise TypeError("arguments must be ConversationRecordResolutionArguments")
        record = await self._repository.get_record_by_id(context, arguments.record_id)
        if record is None:
            return ToolResult(evidence=(), notes=("The source record was not available in scope.",))
        return _conversation_result((record,), _now())


class NotebookEntriesCapability:
    """Read dynamic Notebook notes through a paged, owner-authorized domain port."""

    name = "student_notebook.list_entries"
    argument_model = NotebookEntryPageArguments
    descriptor = _capability_descriptor(
        name,
        "Read one page of active open-vocabulary Notebook entries, including their "
        "kind and source provenance. Page continuation is available until exhausted.",
        argument_model,
    )

    def __init__(self, repository: NotebookRepository) -> None:
        self._repository = repository

    def validate_context(
        self,
        arguments: BaseModel,
        request: InvestigationRequest,
        evidence: tuple[Evidence, ...],
    ) -> None:
        if not isinstance(arguments, NotebookEntryPageArguments):
            raise PlanRejectedError("Notebook page arguments are invalid")
        if (arguments.before_updated_at is None) != (arguments.before_entry_id is None):
            raise PlanRejectedError("Notebook page cursor is incomplete")
        if arguments.before_updated_at is None:
            if any("next_before_updated_at" in item.metadata for item in evidence):
                raise PlanRejectedError("Notebook continuation cursor is required")
            return
        valid = any(
            item.metadata.get("next_before_updated_at") == arguments.before_updated_at.isoformat()
            and item.metadata.get("next_before_entry_id") == str(arguments.before_entry_id)
            for item in evidence
            if "next_before_updated_at" in item.metadata
        )
        if not valid:
            raise PlanRejectedError("Notebook page cursor was not returned by earlier evidence")
        del request

    async def execute(self, context: SecurityContext, arguments: BaseModel) -> ToolResult:
        if not isinstance(arguments, NotebookEntryPageArguments):
            raise TypeError("arguments must be NotebookEntryPageArguments")
        page = await self._repository.list_active_entries(
            context,
            page_size=arguments.page_size,
            before_updated_at=arguments.before_updated_at,
            before_entry_id=arguments.before_entry_id,
        )
        evidence = [self._entry_evidence(item) for item in page.entries]
        notes: tuple[str, ...] = ()
        if page.next_before_entry_id is not None and page.next_before_updated_at is not None:
            evidence.append(
                Evidence(
                    evidence_id=f"student-notebook-cursor:{page.next_before_entry_id}",
                    source_system="student_notebook",
                    source_id=str(page.next_before_entry_id),
                    source_locator="entries:older-page",
                    kind=EvidenceKind.METADATA,
                    content="Continuation cursor; older active Notebook entries remain unexamined.",
                    retrieved_at=_now(),
                    metadata={
                        "next_before_updated_at": page.next_before_updated_at.isoformat(),
                        "next_before_entry_id": str(page.next_before_entry_id),
                    },
                )
            )
            notes = ("Older active Notebook entries remain available through this cursor.",)
        cursor_ids = tuple(
            item.evidence_id
            for item in evidence
            if item.evidence_id.startswith("student-notebook-cursor:")
        )
        return ToolResult(
            evidence=tuple(evidence), notes=notes, continuation_evidence_ids=cursor_ids
        )

    @staticmethod
    def _entry_evidence(entry: NotebookEntry) -> Evidence:
        revision = entry.revision
        references = [
            {
                "source_system": item.source_system,
                "source_id": item.source_id,
                "locator": item.locator,
                "source_recorded_at": item.source_recorded_at.isoformat()
                if item.source_recorded_at
                else None,
            }
            for item in revision.source_references
        ]
        return Evidence(
            evidence_id=f"student-notebook-entry:{entry.entry_id}:v{revision.revision_number}",
            source_system="student_notebook",
            source_id=str(entry.entry_id),
            source_locator=f"revision:{revision.revision_number}",
            kind=EvidenceKind.NOTEBOOK_ENTRY,
            content=revision.content,
            recorded_at=revision.created_at.isoformat(),
            retrieved_at=_now(),
            metadata={
                "entry_id": str(entry.entry_id),
                "title": revision.title,
                "entry_kind": revision.kind.value,
                "entry_status": entry.status.value,
                "entry_version": str(entry.version),
                "source_references": json.dumps(
                    references, ensure_ascii=False, separators=(",", ":")
                ),
            },
        )


class NotebookEntryReadCapability:
    """Resolve a stable entry ID only after the first Notebook overview/evidence."""

    name = "student_notebook.read_entry"
    argument_model = NotebookEntryReadArguments
    descriptor = _capability_descriptor(
        name,
        "Read one active Notebook entry by an ID already referenced in the current "
        "Notebook overview or earlier authorized Notebook evidence.",
        argument_model,
    )

    def __init__(self, repository: NotebookRepository) -> None:
        self._repository = repository

    def validate_context(
        self,
        arguments: BaseModel,
        request: InvestigationRequest,
        evidence: tuple[Evidence, ...],
    ) -> None:
        if not isinstance(arguments, NotebookEntryReadArguments):
            raise PlanRejectedError("Notebook entry arguments are invalid")
        target = str(arguments.entry_id)
        referenced = any(
            target in item.metadata.get("entry_ids", "").split(",")
            for item in evidence
            if item.kind is EvidenceKind.NOTEBOOK_OVERVIEW
        ) or any(
            item.source_system == "student_notebook"
            and item.source_id == target
            and item.kind is EvidenceKind.NOTEBOOK_ENTRY
            for item in evidence
        )
        if not referenced:
            raise PlanRejectedError("Notebook entry ID was not referenced by current evidence")
        del request

    async def execute(self, context: SecurityContext, arguments: BaseModel) -> ToolResult:
        if not isinstance(arguments, NotebookEntryReadArguments):
            raise TypeError("arguments must be NotebookEntryReadArguments")
        entry = await self._repository.get_entry(context, arguments.entry_id)
        if entry is None:
            return ToolResult(
                evidence=(), notes=("Notebook entry is no longer active or available in scope.",)
            )
        return ToolResult(evidence=(NotebookEntriesCapability._entry_evidence(entry),))


class NotebookKnowledgeCapability:
    """Read one bounded, owner-scoped relationship neighborhood from known entries."""

    name = "student_notebook.find_knowledge_neighborhood"
    argument_model = NotebookKnowledgeArguments
    descriptor = _capability_descriptor(
        name,
        "Read one bounded page of evidence-linked Notebook relationship claims adjacent "
        "to Notebook entries already present in this investigation. Claims can be disputed "
        "or uncertain and are not canonical truth; this is a one-hop read, not graph search.",
        argument_model,
    )

    def __init__(self, repository: NotebookKnowledgeRepository) -> None:
        if not callable(getattr(repository, "find_neighborhood", None)):
            raise TypeError("repository must provide Notebook knowledge neighborhood reads")
        self._repository = repository

    def validate_context(
        self,
        arguments: BaseModel,
        request: InvestigationRequest,
        evidence: tuple[Evidence, ...],
    ) -> None:
        if not isinstance(arguments, NotebookKnowledgeArguments):
            raise PlanRejectedError("Notebook knowledge arguments are invalid")
        known_entries: set[UUID] = set()
        for item in evidence:
            for value in item.metadata.get("entry_ids", "").split(","):
                if value:
                    try:
                        known_entries.add(UUID(value))
                    except ValueError:
                        continue
            for key in (
                "entry_id",
                "subject_notebook_entry_id",
                "object_notebook_entry_id",
            ):
                anchor_id = item.metadata.get(key)
                if anchor_id:
                    try:
                        known_entries.add(UUID(anchor_id))
                    except ValueError:
                        continue
        if any(item not in known_entries for item in arguments.notebook_entry_ids):
            raise PlanRejectedError(
                "Notebook knowledge anchors must come from earlier Notebook evidence"
            )
        if (arguments.before_recorded_at is None) != (arguments.before_claim_id is None):
            raise PlanRejectedError("Notebook knowledge cursor is incomplete")
        cursor_stream = _cursor_stream_fingerprint(arguments)
        cursor_values = [
            item.metadata
            for item in evidence
            if "next_before_recorded_at" in item.metadata
            and item.metadata.get("cursor_stream") == cursor_stream
        ]
        if arguments.before_recorded_at is None:
            if cursor_values:
                raise PlanRejectedError("Notebook knowledge continuation cursor is required")
            return
        valid_cursor = any(
            value.get("next_before_recorded_at") == arguments.before_recorded_at.isoformat()
            and value.get("next_before_claim_id") == str(arguments.before_claim_id)
            for value in cursor_values
        )
        if not valid_cursor:
            raise PlanRejectedError(
                "Notebook knowledge cursor was not returned by earlier evidence"
            )
        del request

    async def execute(self, context: SecurityContext, arguments: BaseModel) -> ToolResult:
        if not isinstance(arguments, NotebookKnowledgeArguments):
            raise TypeError("arguments must be NotebookKnowledgeArguments")
        if arguments.before_recorded_at is None:
            page = await self._repository.find_neighborhood(
                context, arguments.notebook_entry_ids, limit=arguments.limit
            )
        else:
            page = await self._repository.find_neighborhood(
                context,
                arguments.notebook_entry_ids,
                limit=arguments.limit,
                before_recorded_at=arguments.before_recorded_at,
                before_claim_id=arguments.before_claim_id,
            )
        evidence = [self._claim_evidence(claim) for claim in page.claims]
        notes: tuple[str, ...] = ()
        if page.next_before_recorded_at is not None and page.next_before_claim_id is not None:
            evidence.append(
                Evidence(
                    evidence_id=(
                        f"student-notebook-knowledge-cursor:{_cursor_stream_fingerprint(arguments)}:"
                        f"{page.next_before_claim_id}"
                    ),
                    source_system="student_notebook",
                    source_id=str(page.next_before_claim_id),
                    source_locator="knowledge-claims:older-page",
                    kind=EvidenceKind.METADATA,
                    content="Continuation cursor; older related Notebook claims remain unexamined.",
                    retrieved_at=_now(),
                    metadata={
                        "cursor_stream": _cursor_stream_fingerprint(arguments),
                        "next_before_recorded_at": page.next_before_recorded_at.isoformat(),
                        "next_before_claim_id": str(page.next_before_claim_id),
                    },
                )
            )
            notes = ("Older related Notebook claims remain available through this cursor.",)
        cursor_ids = tuple(
            item.evidence_id
            for item in evidence
            if item.evidence_id.startswith("student-notebook-knowledge-cursor:")
        )
        return ToolResult(
            evidence=tuple(evidence), notes=notes, continuation_evidence_ids=cursor_ids
        )

    @staticmethod
    def _claim_evidence(claim: NotebookKnowledgeClaim) -> Evidence:
        if not isinstance(claim, NotebookKnowledgeClaim):
            raise TypeError("claim must be a NotebookKnowledgeClaim")
        source_references = [
            {
                "source_system": item.source_reference.source_system,
                "source_id": item.source_reference.source_id,
                "locator": item.source_reference.locator,
                "source_recorded_at": (
                    item.source_reference.source_recorded_at.isoformat()
                    if item.source_reference.source_recorded_at is not None
                    else None
                ),
                "role": item.role.value,
                "excerpt": item.excerpt,
            }
            for item in claim.evidence
        ]
        evidence_text = " ".join(
            f"[{item.role.value}; {item.source_reference.source_system}:"
            f"{item.source_reference.source_id}; locator={item.source_reference.locator or 'unspecified'}] "
            f'"{item.excerpt}"'
            for item in claim.evidence
        )
        content = (
            f"Notebook relationship claim ({claim.state.value}; stance={claim.stance.value}): "
            f"{claim.subject_label or claim.subject_item_id} — {claim.predicate} — "
            f"{claim.object_label or claim.object_item_id}. This is not verified truth. "
            "The attached excerpts are evidence about the relationship claim, not proof "
            f"that either endpoint is true. Relationship evidence: {evidence_text}"
        )
        if claim.state is KnowledgeClaimState.DISPUTED:
            content += " The relationship is disputed; preserve competing interpretations."
        if claim.stance is KnowledgeClaimStance.UNCERTAIN:
            content += " The source or curator records uncertainty."
        return Evidence(
            evidence_id=f"student-notebook-knowledge-claim:{claim.claim_id}:r{claim.revision}",
            source_system="student_notebook",
            source_id=str(claim.claim_id),
            source_locator=f"knowledge-claim:revision:{claim.revision}",
            kind=EvidenceKind.NOTEBOOK_KNOWLEDGE,
            content=content,
            recorded_at=claim.recorded_at.isoformat(),
            retrieved_at=_now(),
            metadata={
                "knowledge_claim_id": str(claim.claim_id),
                "subject_item_id": str(claim.subject_item_id),
                "object_item_id": str(claim.object_item_id),
                "subject_notebook_entry_id": (
                    str(claim.subject_notebook_entry_id)
                    if claim.subject_notebook_entry_id is not None
                    else ""
                ),
                "object_notebook_entry_id": (
                    str(claim.object_notebook_entry_id)
                    if claim.object_notebook_entry_id is not None
                    else ""
                ),
                "stance": claim.stance.value,
                "curation_state": claim.state.value,
                "confidence_uncalibrated": (
                    str(claim.confidence_uncalibrated)
                    if claim.confidence_uncalibrated is not None
                    else ""
                ),
                "observed_at": claim.observed_at.isoformat() if claim.observed_at else "",
                "valid_from": claim.valid_from.isoformat() if claim.valid_from else "",
                "valid_until": claim.valid_until.isoformat() if claim.valid_until else "",
                "source_references": json.dumps(
                    source_references, ensure_ascii=False, separators=(",", ":")
                ),
            },
        )


class RecentConversationCapability:
    """Read a bounded chronological page from an explicitly known conversation."""

    name = "conversation.read_recent"
    argument_model = RecentConversationArguments
    descriptor = _capability_descriptor(
        name,
        "Read a bounded chronological page from a known authorized conversation; "
        "record content can be omitted at limits. "
        "Requires its conversation_id; does not search other conversations.",
        argument_model,
    )

    def __init__(self, repository: ConversationHistoryRepository) -> None:
        self._repository = repository

    def validate_context(
        self,
        arguments: BaseModel,
        request: InvestigationRequest,
        evidence: tuple[Evidence, ...],
    ) -> None:
        if not isinstance(arguments, RecentConversationArguments):
            raise PlanRejectedError("conversation-read arguments are invalid")
        known_conversation_ids = set()
        if request.conversation_id is not None:
            known_conversation_ids.add(request.conversation_id)
        known_conversation_ids.update(
            item.metadata["conversation_id"]
            for item in evidence
            if "conversation_id" in item.metadata
        )
        if str(arguments.conversation_id) not in known_conversation_ids:
            raise PlanRejectedError(
                "conversation ID was not supplied or discovered in this request"
            )
        if arguments.before_order is None:
            if any(
                item.metadata.get("conversation_id") == str(arguments.conversation_id)
                and "next_before_order" in item.metadata
                for item in evidence
            ):
                raise PlanRejectedError("conversation history continuation cursor is required")
        else:
            if not any(
                item.metadata.get("next_before_order") == str(arguments.before_order)
                and item.metadata.get("conversation_id") == str(arguments.conversation_id)
                for item in evidence
                if "next_before_order" in item.metadata
            ):
                raise PlanRejectedError("history cursor was not returned by earlier evidence")

    async def execute(self, context: SecurityContext, arguments: BaseModel) -> ToolResult:
        if not isinstance(arguments, RecentConversationArguments):
            raise TypeError("arguments must be RecentConversationArguments")
        page = await self._repository.get_recent_records(
            context,
            arguments.conversation_id,
            page_size=arguments.page_size,
            before_order=arguments.before_order,
        )
        retrieved_at = _now()
        cursor = None
        if page.next_before_order is not None:
            cursor = Evidence(
                evidence_id=f"conversation-history-cursor:{arguments.conversation_id}:{page.next_before_order}",
                source_system=CONVERSATION_HISTORY_SOURCE_SYSTEM,
                source_id=str(arguments.conversation_id),
                kind=EvidenceKind.METADATA,
                content="Keyset position for reading older records in this authorized conversation.",
                retrieved_at=retrieved_at,
                metadata={
                    "conversation_id": str(arguments.conversation_id),
                    "next_before_order": str(page.next_before_order),
                },
            )
        return _conversation_result(page.records, retrieved_at, cursor)


class RelevantAssertionsCapability:
    """Select relevant Stage 33B candidates by bounded model-mediated meaning."""

    name = "relationship_discovery.find_relevant"
    argument_model = RelevantAssertionsArguments
    descriptor = _capability_descriptor(
        name,
        "Select relevant Stage 33B assertions from one owner-scoped keyset page using "
        "model-mediated meaning; return a validated cursor when older pages remain. "
        "No keyword matching, embeddings, or truth adjudication is performed.",
        argument_model,
    )

    def __init__(self, reader: RelationshipDiscoveryReader) -> None:
        self._reader = reader

    def validate_context(
        self,
        arguments: BaseModel,
        request: InvestigationRequest,
        evidence: tuple[Evidence, ...],
    ) -> None:
        if not isinstance(arguments, RelevantAssertionsArguments):
            raise PlanRejectedError("relevance arguments are invalid")
        cursor_stream = _cursor_stream_fingerprint(arguments)
        if arguments.before_discovered_at is None:
            if arguments.before_assertion_id is not None:
                raise PlanRejectedError("relevance cursor is incomplete")
            if any(
                item.metadata.get("cursor_stream") == cursor_stream
                and "next_before_discovered_at" in item.metadata
                for item in evidence
            ):
                raise PlanRejectedError("relevance continuation cursor is required")
            return
        if arguments.before_assertion_id is None:
            raise PlanRejectedError("relevance cursor is incomplete")
        valid = any(
            item.metadata.get("cursor_stream") == cursor_stream
            and item.metadata.get("next_before_discovered_at")
            == arguments.before_discovered_at.isoformat()
            and item.metadata.get("next_before_assertion_id") == str(arguments.before_assertion_id)
            for item in evidence
            if "next_before_discovered_at" in item.metadata
        )
        if not valid:
            raise PlanRejectedError("relevance cursor was not returned by earlier evidence")
        del request

    async def execute(self, context: SecurityContext, arguments: BaseModel) -> ToolResult:
        if not isinstance(arguments, RelevantAssertionsArguments):
            raise TypeError("arguments must be RelevantAssertionsArguments")
        if arguments.before_discovered_at is None:
            page = await self._reader.find_relevant(
                context, arguments.objective, limit=arguments.limit
            )
        else:
            page = await self._reader.find_relevant(
                context,
                arguments.objective,
                limit=arguments.limit,
                before_discovered_at=arguments.before_discovered_at,
                before_assertion_id=arguments.before_assertion_id,
            )
        evidence = [self._assertion_evidence(item) for item in page.assertions]
        notes: tuple[str, ...] = ()
        if page.next_before_discovered_at is not None and page.next_before_assertion_id is not None:
            evidence.append(
                Evidence(
                    evidence_id=(
                        f"relationship-relevance-cursor:{_cursor_stream_fingerprint(arguments)}:"
                        f"{page.next_before_assertion_id}"
                    ),
                    source_system="relationship_discovery",
                    source_id=str(page.next_before_assertion_id),
                    source_locator="assertions:older-page",
                    kind=EvidenceKind.METADATA,
                    content="Continuation cursor; older assertions remain unexamined.",
                    retrieved_at=_now(),
                    metadata={
                        "cursor_stream": _cursor_stream_fingerprint(arguments),
                        "next_before_discovered_at": page.next_before_discovered_at.isoformat(),
                        "next_before_assertion_id": str(page.next_before_assertion_id),
                    },
                )
            )
            notes = (
                "Older Stage 33B assertion pages remain available; this relevance result is incomplete until continuation is exhausted.",
            )
        cursor_ids = tuple(
            item.evidence_id
            for item in evidence
            if item.evidence_id.startswith("relationship-relevance-cursor:")
        )
        return ToolResult(
            evidence=tuple(evidence), notes=notes, continuation_evidence_ids=cursor_ids
        )

    @staticmethod
    def _assertion_evidence(assertion: RelationshipAssertion) -> Evidence:
        candidate = assertion.candidate
        text = (
            f"Candidate assertion: {candidate.subject} — {candidate.predicate} — "
            f"{candidate.object}. Source excerpt: {candidate.evidence}"
        )
        if candidate.temporal_context:
            text += f" Temporal context (un-normalized): {candidate.temporal_context}."
        return Evidence(
            evidence_id=f"relationship-assertion:{assertion.assertion_id}",
            source_system=assertion.source.source_system,
            source_id=str(assertion.source.source_id),
            source_locator=assertion.source.source_locator,
            kind=EvidenceKind.DERIVED_CANDIDATE,
            content=text,
            recorded_at=assertion.discovered_at.isoformat(),
            retrieved_at=_now(),
            metadata={
                "assertion_id": str(assertion.assertion_id),
                "discovery_id": str(assertion.discovery_id),
                "model_confidence_uncalibrated": str(candidate.model_confidence),
                "evidence_excerpt": candidate.evidence,
            },
        )


class CrossSourceLinksCapability:
    """Read bounded one-hop Stage 33B candidate links for known assertion IDs."""

    name = "relationship_discovery.find_cross_source_links"
    argument_model = CrossSourceLinksArguments
    descriptor = _capability_descriptor(
        name,
        "Read bounded one-hop Stage 33B candidate links adjacent to assertion IDs "
        "already obtained in this authorized investigation. Links are unverified.",
        argument_model,
    )

    def __init__(self, reader: RelationshipDiscoveryReader) -> None:
        self._reader = reader

    def validate_context(
        self,
        arguments: BaseModel,
        request: InvestigationRequest,
        evidence: tuple[Evidence, ...],
    ) -> None:
        if not isinstance(arguments, CrossSourceLinksArguments):
            raise PlanRejectedError("relationship-link arguments are invalid")
        assertion_ids = {
            item.metadata["assertion_id"] for item in evidence if "assertion_id" in item.metadata
        }
        for item in evidence:
            for key in ("left_assertion_id", "right_assertion_id"):
                if key in item.metadata:
                    assertion_ids.add(item.metadata[key])
        if any(str(item) not in assertion_ids for item in arguments.assertion_ids):
            raise PlanRejectedError("relationship-link IDs must come from earlier evidence")
        del request

    async def execute(self, context: SecurityContext, arguments: BaseModel) -> ToolResult:
        if not isinstance(arguments, CrossSourceLinksArguments):
            raise TypeError("arguments must be CrossSourceLinksArguments")
        page = await self._reader.find_cross_source_links(
            context,
            arguments.assertion_ids,
            limit=arguments.limit,
        )
        return ToolResult(
            evidence=tuple(self._link_evidence(link) for link in page.links),
        )

    @staticmethod
    def _link_evidence(link: CrossSourceRelationshipLink) -> Evidence:
        left = link.left
        right = link.right
        content = (
            f"Unverified relationship candidate: {link.relationship}. Left assertion "
            f"{left.candidate.subject} — {left.candidate.predicate} — "
            f"{left.candidate.object} (source {left.source.source_system}:{left.source.source_id}; "
            f"excerpt: {left.candidate.evidence}). Right assertion "
            f"{right.candidate.subject} — {right.candidate.predicate} — "
            f"{right.candidate.object} (source {right.source.source_system}:{right.source.source_id}; "
            f"excerpt: {right.candidate.evidence})."
        )
        return Evidence(
            evidence_id=f"relationship-link:{link.link_id}",
            source_system="relationship_discovery",
            source_id=str(link.link_id),
            source_locator=None,
            kind=EvidenceKind.RELATIONSHIP_CANDIDATE,
            content=content,
            recorded_at=link.discovered_at.isoformat(),
            retrieved_at=_now(),
            metadata={
                "left_assertion_id": str(left.assertion_id),
                "right_assertion_id": str(right.assertion_id),
                "left_source_system": left.source.source_system,
                "left_source_id": str(left.source.source_id),
                "right_source_system": right.source.source_system,
                "right_source_id": str(right.source.source_id),
                "model_confidence_uncalibrated": str(link.model_confidence),
            },
        )


__all__ = [
    "SearchArguments",
    "LexicalSearchCapability",
    "ConversationDiscoveryArguments",
    "ConversationDiscoveryCapability",
    "ConversationRecordResolutionArguments",
    "ConversationRecordResolutionCapability",
    "NotebookEntriesCapability",
    "NotebookEntryPageArguments",
    "NotebookEntryReadArguments",
    "NotebookEntryReadCapability",
    "NotebookKnowledgeArguments",
    "NotebookKnowledgeCapability",
    "CrossSourceLinksArguments",
    "CrossSourceLinksCapability",
    "RecentConversationArguments",
    "RecentConversationCapability",
    "RelevantAssertionsArguments",
    "RelevantAssertionsCapability",
    "RelationshipDiscoveryReader",
]
