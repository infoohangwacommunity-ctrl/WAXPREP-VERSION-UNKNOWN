"""Read-only adapters exposing existing conversation and Stage 33B operations to CI.

These adapters translate owner-owned source records into provenance-bearing
context evidence. They neither write source data nor establish authentication.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from waxprep.context.intelligence import (
    MAX_RESULT_BYTES,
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
)
from waxprep.relationship_discovery import (
    DEFAULT_CROSS_SOURCE_LINKS,
    CrossSourceRelationshipLink,
    CrossSourceRelationshipLinkPage,
    RelationshipAssertion,
    RelationshipAssertionPage,
)
from waxprep.security import SecurityContext


class _Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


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


class RelevantAssertionsArguments(_Arguments):
    objective: str = Field(min_length=1, max_length=12_000)
    limit: int = Field(default=10, ge=1, le=20)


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
        limit: int = 10,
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


def _capability_descriptor(name: str, purpose: str, model: type[BaseModel]) -> CapabilityDescriptor:
    return CapabilityDescriptor(
        name=name,
        purpose=purpose,
        input_schema=model.model_json_schema(),
        max_result_bytes=MAX_RESULT_BYTES,
        read_only=True,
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
        if arguments.before_conversation_id is not None:
            if arguments.before_created_at is None:
                raise PlanRejectedError("conversation cursor is incomplete")
            valid_cursor = any(
                item.metadata.get("next_before_created_at")
                == arguments.before_created_at.isoformat()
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
        return ToolResult(evidence=tuple(evidence_list), notes=notes)


class ConversationRecordResolutionCapability:
    """Resolve a known original conversation record within the trusted owner scope."""

    name = "conversation.resolve_record"
    argument_model = ConversationRecordResolutionArguments
    descriptor = _capability_descriptor(
        name,
        "Resolve one known conversation record ID to its original text, subject to "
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
            and item.kind in {EvidenceKind.ORIGINAL, EvidenceKind.DERIVED_CANDIDATE}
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
        return ToolResult(
            evidence=(
                Evidence(
                    evidence_id=f"conversation-record:{record.record_id}",
                    source_system="conversation_history",
                    source_id=str(record.record_id),
                    source_locator=f"conversation:{record.conversation_id}:order:{record.order_number}",
                    kind=EvidenceKind.ORIGINAL,
                    content=record.content,
                    recorded_at=record.recorded_at.isoformat(),
                    retrieved_at=_now(),
                    metadata={
                        "conversation_id": str(record.conversation_id),
                        "order_number": str(record.order_number),
                        "speaker": record.speaker.value,
                    },
                ),
            ),
        )


class RecentConversationCapability:
    """Read a bounded chronological page from an explicitly known conversation."""

    name = "conversation.read_recent"
    argument_model = RecentConversationArguments
    descriptor = _capability_descriptor(
        name,
        "Read a bounded chronological page from a known authorized conversation. "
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
        if arguments.before_order is not None:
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
        evidence = [
            Evidence(
                evidence_id=f"conversation-record:{record.record_id}",
                source_system="conversation_history",
                source_id=str(record.record_id),
                source_locator=f"conversation:{record.conversation_id}:order:{record.order_number}",
                kind=EvidenceKind.ORIGINAL,
                content=record.content,
                recorded_at=record.recorded_at.isoformat(),
                retrieved_at=retrieved_at,
                metadata={
                    "conversation_id": str(record.conversation_id),
                    "order_number": str(record.order_number),
                    "speaker": record.speaker.value,
                },
            )
            for record in page.records
        ]
        notes: tuple[str, ...] = ()
        if page.next_before_order is not None:
            evidence.append(
                Evidence(
                    evidence_id=f"conversation-history-cursor:{arguments.conversation_id}:{page.next_before_order}",
                    source_system="conversation_history",
                    source_id=str(arguments.conversation_id),
                    kind=EvidenceKind.METADATA,
                    content="Keyset position for reading older records in this authorized conversation.",
                    retrieved_at=retrieved_at,
                    metadata={
                        "conversation_id": str(arguments.conversation_id),
                        "next_before_order": str(page.next_before_order),
                    },
                )
            )
            notes = ("Older conversation records are available through the returned cursor.",)
        return ToolResult(evidence=tuple(evidence), notes=notes)


class RelevantAssertionsCapability:
    """Select relevant Stage 33B candidates by bounded model-mediated meaning."""

    name = "relationship_discovery.find_relevant"
    argument_model = RelevantAssertionsArguments
    descriptor = _capability_descriptor(
        name,
        "Select relevant Stage 33B candidate assertions by comparing the current "
        "objective with a bounded recent candidate window using model-mediated meaning. "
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
        del arguments, request, evidence

    async def execute(self, context: SecurityContext, arguments: BaseModel) -> ToolResult:
        if not isinstance(arguments, RelevantAssertionsArguments):
            raise TypeError("arguments must be RelevantAssertionsArguments")
        page = await self._reader.find_relevant(
            context,
            arguments.objective,
            limit=arguments.limit,
        )
        return ToolResult(
            evidence=tuple(self._assertion_evidence(item) for item in page.assertions),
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
    "ConversationDiscoveryArguments",
    "ConversationDiscoveryCapability",
    "ConversationRecordResolutionArguments",
    "ConversationRecordResolutionCapability",
    "CrossSourceLinksArguments",
    "CrossSourceLinksCapability",
    "RecentConversationArguments",
    "RecentConversationCapability",
    "RelevantAssertionsArguments",
    "RelevantAssertionsCapability",
    "RelationshipDiscoveryReader",
]
