"""Tests for the grounded, read-only Context Intelligence search adapter."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from waxprep.context.intelligence import (
    Evidence,
    EvidenceKind,
    InvestigationRequest,
    PlanRejectedError,
)
from waxprep.context.source_capabilities import (
    LexicalSearchCapability,
    SearchArguments,
    StructuredFilterArguments,
)
from waxprep.retrieval import (
    RetrievalFilter,
    RetrievalFilterOperator,
    RetrievalHit,
    RetrievalMatchStrategy,
    RetrievalMode,
    RetrievalPage,
    RetrievalRequest,
    RetrievalSortOrder,
)
from waxprep.security import SecurityContext

NOW = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)


class SearchReader:
    source_system = "conversation_history"

    def __init__(self) -> None:
        self.calls = []
        self.page = RetrievalPage(())

    async def search(self, context, request):
        self.calls.append((context, request))
        return self.page


def cursor_evidence(request: RetrievalRequest, cursor: str) -> Evidence:
    return Evidence(
        evidence_id="retrieval-cursor",
        source_system="retrieval",
        source_id="conversation_history",
        kind=EvidenceKind.METADATA,
        content="cursor",
        retrieved_at=NOW.isoformat(),
        metadata={
            "retrieval_query_fingerprint": request.fingerprint(),
            "retrieval_cursor": cursor,
        },
    )


@pytest.mark.asyncio
async def test_search_capability_returns_ranked_source_references_and_cursor() -> None:
    context = SecurityContext(uuid4(), uuid4())
    reader = SearchReader()
    record_id, conversation_id = uuid4(), uuid4()
    reader.page = RetrievalPage(
        (
            RetrievalHit(
                "conversation_history",
                str(record_id),
                f"conversation:{conversation_id}:order:8",
                NOW,
                RetrievalMatchStrategy.LEXICAL,
                0.72,
            ),
        ),
        "opaque-next",
    )
    capability = LexicalSearchCapability(reader)
    args = SearchArguments(
        query="new vocabulary",
        page_size=7,
        recorded_after=NOW - timedelta(days=30),
        recorded_before=NOW,
        mode=RetrievalMode.PREFIX,
        sort_order=RetrievalSortOrder.RECORDED_ASC,
        filters=(
            StructuredFilterArguments(
                field="conversation_history.speaker",
                operator=RetrievalFilterOperator.EQ,
                value="student",
            ),
            StructuredFilterArguments(
                field="conversation_history.recorded_at",
                operator=RetrievalFilterOperator.GTE,
                value=NOW.isoformat(),
            ),
        ),
    )

    result = await capability.execute(context, args)

    assert reader.calls == [
        (
            context,
            RetrievalRequest(
                "new vocabulary",
                7,
                NOW - timedelta(days=30),
                NOW,
                mode=RetrievalMode.PREFIX,
                filters=(
                    RetrievalFilter(
                        "conversation_history.speaker", RetrievalFilterOperator.EQ, "student"
                    ),
                    RetrievalFilter(
                        "conversation_history.recorded_at",
                        RetrievalFilterOperator.GTE,
                        NOW.isoformat(),
                    ),
                ),
                sort_order=RetrievalSortOrder.RECORDED_ASC,
            ),
        )
    ]
    hit = result.evidence[0]
    assert hit.kind is EvidenceKind.SEARCH_RESULT
    assert hit.source_system == "conversation_history"
    assert hit.source_id == str(record_id)
    assert hit.source_locator == f"conversation:{conversation_id}:order:8"
    assert hit.recorded_at == NOW.isoformat()
    assert hit.metadata["retrieval_method"] == "lexical"
    assert hit.metadata["retrieval_score"] == "0.72"
    assert "not semantic confirmation" in hit.content
    cursor = result.evidence[1]
    assert cursor.metadata["retrieval_cursor"] == "opaque-next"
    assert cursor.metadata["retrieval_query_fingerprint"] == reader.calls[0][1].fingerprint()
    assert result.continuation_evidence_ids == (cursor.evidence_id,)
    assert result.notes
    assert capability.descriptor.read_only is True
    assert "open-vocabulary lexical" in capability.descriptor.purpose


@pytest.mark.asyncio
async def test_search_capability_empty_page_has_no_false_continuation() -> None:
    reader = SearchReader()
    result = await LexicalSearchCapability(reader).execute(
        SecurityContext(uuid4(), uuid4()), SearchArguments(query="never-seen vocabulary")
    )
    assert result.evidence == ()
    assert result.notes == ()
    assert result.continuation_evidence_ids == ()
    assert reader.calls[0][1].query == "never-seen vocabulary"


def test_search_capability_requires_earlier_cursor_and_matching_query() -> None:
    request = InvestigationRequest(task="find an earlier message")
    capability = LexicalSearchCapability(SearchReader())
    args = SearchArguments(query="cellular respiration")
    retrieval_request = RetrievalRequest(args.query)
    returned = cursor_evidence(retrieval_request, "cursor-one")

    capability.validate_context(args, request, ())
    with pytest.raises(PlanRejectedError, match="cursor is required"):
        capability.validate_context(args, request, (returned,))
    with pytest.raises(PlanRejectedError, match="not returned"):
        capability.validate_context(
            SearchArguments(query=args.query, cursor="invented"), request, (returned,)
        )
    capability.validate_context(
        SearchArguments(query=args.query, cursor="cursor-one"), request, (returned,)
    )
    with pytest.raises(PlanRejectedError, match="not returned"):
        capability.validate_context(
            SearchArguments(query="different objective", cursor="cursor-one"), request, (returned,)
        )


def test_search_capability_rejects_invalid_arguments_and_search_ranges() -> None:
    capability = LexicalSearchCapability(SearchReader())
    request = InvestigationRequest(task="search")
    with pytest.raises(PlanRejectedError, match="arguments are invalid"):
        capability.validate_context(object(), request, ())  # type: ignore[arg-type]
    with pytest.raises(PlanRejectedError, match="arguments are invalid"):
        capability.validate_context(SearchArguments(query="   "), request, ())
    with pytest.raises(PlanRejectedError, match="arguments are invalid"):
        capability.validate_context(
            SearchArguments(query="query", recorded_after=datetime(2026, 12, 6)), request, ()
        )
    with pytest.raises(PlanRejectedError, match="arguments are invalid"):
        capability.validate_context(
            SearchArguments(
                query="query", recorded_after=NOW + timedelta(days=1), recorded_before=NOW
            ),
            request,
            (),
        )
    with pytest.raises(ValidationError):
        SearchArguments.model_validate_json(
            '{"query":"valid","arbitrary_sql":"select * from users"}'
        )
    with pytest.raises(ValidationError):
        SearchArguments.model_validate_json('{"query":""}')


@pytest.mark.asyncio
async def test_search_capability_rejects_untyped_execution_arguments() -> None:
    with pytest.raises(TypeError, match="SearchArguments"):
        await LexicalSearchCapability(SearchReader()).execute(
            SecurityContext(uuid4(), uuid4()),
            object(),  # type: ignore[arg-type]
        )


@pytest.mark.asyncio
async def test_paginated_result_preserves_degradation_notes() -> None:
    reader = SearchReader()
    reader.page = RetrievalPage(
        (
            RetrievalHit(
                "conversation_history", "item", None, NOW, RetrievalMatchStrategy.LEXICAL, 0.7
            ),
        ),
        next_cursor="opaque-next",
        notes=("Semantic unavailable; lexical fallback.",),
    )
    result = await LexicalSearchCapability(reader).execute(
        SecurityContext(uuid4(), uuid4()), SearchArguments(query="query")
    )
    assert "Semantic unavailable; lexical fallback." in result.notes
    assert any("incomplete" in note for note in result.notes)
