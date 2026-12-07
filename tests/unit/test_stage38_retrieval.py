from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from waxprep.retrieval import (
    RetrievalHit,
    RetrievalMatchStrategy,
    RetrievalMode,
    RetrievalPage,
    RetrievalRequest,
)
from waxprep.retrieval.stage38 import Stage38SearchCoordinator
from waxprep.security import SecurityContext


class _Search:
    def __init__(self, page: RetrievalPage) -> None:
        self.page = page
        self.requests: list[RetrievalRequest] = []

    async def search(self, context: SecurityContext, request: RetrievalRequest) -> RetrievalPage:
        self.requests.append(request)
        return self.page


def hit(
    source: str, identifier: str, score: float, strategy=RetrievalMatchStrategy.LEXICAL
) -> RetrievalHit:
    return RetrievalHit(
        source_system=source,
        source_id=identifier,
        source_locator=f"loc:{identifier}",
        recorded_at=datetime(2026, 1, 1, tzinfo=UTC),
        strategy=strategy,
        score=score,
    )


@pytest.mark.asyncio
async def test_lexical_requests_use_existing_federator_without_semantic_call() -> None:
    lexical = _Search(RetrievalPage((hit("conversation_history", "a", 0.7),)))
    semantic = _Search(RetrievalPage(()))
    coordinator = Stage38SearchCoordinator(lexical, semantic)
    request = RetrievalRequest("exact phrase", mode=RetrievalMode.LEXICAL)
    result = await coordinator.search(SecurityContext(uuid4(), uuid4()), request)
    assert result == lexical.page
    assert lexical.requests == [request]
    assert semantic.requests == []


@pytest.mark.asyncio
async def test_semantic_mode_preserves_local_distance_and_adds_rank_only() -> None:
    lexical = _Search(RetrievalPage(()))
    semantic = _Search(
        RetrievalPage((
            hit("student_notebook_revision", "revision-1", 0.23, RetrievalMatchStrategy.SEMANTIC),
            hit("student_notebook_revision", "revision-2", 0.41, RetrievalMatchStrategy.SEMANTIC),
        ))
    )
    coordinator = Stage38SearchCoordinator(lexical, semantic)
    request = RetrievalRequest("different words", mode=RetrievalMode.SEMANTIC, page_size=2)
    page = await coordinator.search(SecurityContext(uuid4(), uuid4()), request)
    assert [value.source_id for value in page.hits] == ["revision-1", "revision-2"]
    assert page.hits[0].score == 0.23
    assert page.hits[0].fusion_score == pytest.approx(1 / 61)
    assert any("no continuation cursor" in note for note in page.notes)
    assert lexical.requests == []


@pytest.mark.asyncio
async def test_hybrid_uses_reciprocal_ranks_not_raw_scores_and_deduplicates_sources() -> None:
    lexical = _Search(
        RetrievalPage(
            (
                hit("student_notebook_revision", "revision-1", 5000),
                hit("conversation_history", "conversation-1", 0.001),
            ),
            next_cursor="lexical-next",
            notes=(
                "Federated results are partial; continue with the returned source-bound cursor.",
            ),
        )
    )
    semantic = _Search(
        RetrievalPage((
            hit("student_notebook_revision", "revision-1", 0.1, RetrievalMatchStrategy.SEMANTIC),
            hit("student_notebook_revision", "revision-1", 0.05, RetrievalMatchStrategy.SEMANTIC),
            hit("student_notebook_revision", "revision-2", 0.9, RetrievalMatchStrategy.SEMANTIC),
        ))
    )
    request = RetrievalRequest("same meaning", mode=RetrievalMode.HYBRID, page_size=10)
    page = await Stage38SearchCoordinator(lexical, semantic).search(
        SecurityContext(uuid4(), uuid4()), request
    )
    ids = {(value.source_system, value.source_id) for value in page.hits}
    assert len(ids) == 3
    first = next(value for value in page.hits if value.source_id == "revision-1")
    assert first.fusion_score == pytest.approx((1 / 61) + (1 / 61))
    assert first.strategy is RetrievalMatchStrategy.HYBRID
    assert lexical.requests[0].mode is RetrievalMode.LEXICAL
    assert semantic.requests[0].mode is RetrievalMode.HYBRID
    assert any("bounded and not exhaustive" in note for note in page.notes)
    assert any("without cursor continuation" in note for note in page.notes)
    assert all("continue with the returned source-bound cursor" not in note for note in page.notes)
    assert page.next_cursor is None

    no_cursor = await Stage38SearchCoordinator(
        _Search(RetrievalPage((hit("conversation_history", "short", 1.0),))),
        _Search(RetrievalPage(())),
    ).search(
        SecurityContext(uuid4(), uuid4()),
        RetrievalRequest("short query", mode=RetrievalMode.HYBRID),
    )
    assert any("bounded and not exhaustive" in note for note in no_cursor.notes)
    assert all("without cursor continuation" not in note for note in no_cursor.notes)


@pytest.mark.asyncio
async def test_semantic_hybrid_refuse_cursor_and_unimplemented_filter_modes() -> None:
    lexical = _Search(RetrievalPage(()))
    semantic = _Search(RetrievalPage(()))
    coordinator = Stage38SearchCoordinator(lexical, semantic)
    context = SecurityContext(uuid4(), uuid4())
    with pytest.raises(ValueError, match="cursor"):
        await coordinator.search(
            context,
            RetrievalRequest("question", mode=RetrievalMode.SEMANTIC, cursor="cursor"),
        )
    with pytest.raises(ValueError, match="filters"):
        await coordinator.search(
            context,
            RetrievalRequest(
                "question", mode=RetrievalMode.HYBRID, recorded_after=datetime.now(UTC)
            ),
        )
    assert not semantic.requests
