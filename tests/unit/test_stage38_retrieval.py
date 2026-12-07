from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from waxprep.retrieval import (
    RetrievalFilter,
    RetrievalFilterOperator,
    RetrievalHit,
    RetrievalMatchStrategy,
    RetrievalMode,
    RetrievalPage,
    RetrievalRequest,
)
from waxprep.retrieval.federation import UnknownRetrievalSourceError
from waxprep.retrieval.stage38 import Stage38SearchCoordinator
from waxprep.security import SecurityContext


class _Search:
    def __init__(self, page: RetrievalPage, error: Exception | None = None) -> None:
        self.page = page
        self.error = error
        self.requests: list[RetrievalRequest] = []
        self.registered_source_systems = (
            "conversation_history",
            "student_notebook_revision",
        )

    async def search(self, context: SecurityContext, request: RetrievalRequest) -> RetrievalPage:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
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
@pytest.mark.parametrize("mode", (RetrievalMode.SEMANTIC, RetrievalMode.HYBRID))
async def test_unknown_source_selection_rejected_before_semantic_or_fallback(
    mode: RetrievalMode,
) -> None:
    lexical = _Search(RetrievalPage(()))
    semantic = _Search(RetrievalPage(()))
    coordinator = Stage38SearchCoordinator(lexical, semantic)

    with pytest.raises(UnknownRetrievalSourceError, match="unregistered retrieval sources"):
        await coordinator.search(
            SecurityContext(uuid4(), uuid4()),
            RetrievalRequest("question", mode=mode, source_systems=("not-registered",)),
        )

    assert lexical.requests == semantic.requests == []

    with pytest.raises(UnknownRetrievalSourceError, match="filters name unregistered sources"):
        await coordinator.search(
            SecurityContext(uuid4(), uuid4()),
            RetrievalRequest(
                "question",
                mode=mode,
                filters=(
                    RetrievalFilter("not-registered.kind", RetrievalFilterOperator.EQ, "note"),
                ),
            ),
        )
    assert lexical.requests == semantic.requests == []


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", (RetrievalMode.SEMANTIC, RetrievalMode.HYBRID))
async def test_source_selection_without_notebook_degrades_to_lexical(mode: RetrievalMode) -> None:
    lexical = _Search(RetrievalPage((hit("conversation_history", "conversation-1", 0.8),)))
    semantic = _Search(RetrievalPage(()))
    coordinator = Stage38SearchCoordinator(lexical, semantic)
    request = RetrievalRequest("question", mode=mode, source_systems=("conversation_history",))

    page = await coordinator.search(SecurityContext(uuid4(), uuid4()), request)

    assert [item.source_id for item in page.hits] == ["conversation-1"]
    assert page.hits[0].strategy is RetrievalMatchStrategy.LEXICAL
    assert lexical.requests[0].mode is RetrievalMode.LEXICAL
    assert lexical.requests[0].source_systems == ("conversation_history",)
    assert semantic.requests == []
    assert any("currently indexes only Notebook revisions" in note for note in page.notes)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", (RetrievalMode.SEMANTIC, RetrievalMode.HYBRID))
async def test_semantic_modes_degrade_when_embedding_provider_is_not_configured(
    mode: RetrievalMode,
) -> None:
    lexical = _Search(RetrievalPage((hit("conversation_history", "conversation-1", 0.8),)))
    coordinator = Stage38SearchCoordinator(lexical)

    page = await coordinator.search(
        SecurityContext(uuid4(), uuid4()),
        RetrievalRequest("question", mode=mode),
    )

    assert [item.source_id for item in page.hits] == ["conversation-1"]
    assert page.hits[0].strategy is RetrievalMatchStrategy.LEXICAL
    assert lexical.requests[0].mode is RetrievalMode.LEXICAL
    assert any("No Stage 38 embedding provider is configured" in note for note in page.notes)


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
    assert any("active Notebook revisions only" in note for note in page.notes)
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
            RetrievalHit(
                source_system="student_notebook_revision",
                source_id="revision-1",
                source_locator="entry:entry-1:revision:2:chars:40-80",
                recorded_at=datetime(2026, 1, 1, tzinfo=UTC),
                strategy=RetrievalMatchStrategy.SEMANTIC,
                score=0.1,
            ),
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
    assert first.source_locator == "entry:entry-1:revision:2:chars:40-80"
    assert lexical.requests[0].mode is RetrievalMode.LEXICAL
    assert semantic.requests[0].mode is RetrievalMode.HYBRID
    assert any("bounded and not exhaustive" in note for note in page.notes)
    assert any(
        "semantic leg currently covers active Notebook revisions only" in note
        for note in page.notes
    )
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
async def test_unsupported_semantic_options_degrade_to_lexical_with_clear_note() -> None:
    lexical = _Search(RetrievalPage((hit("conversation_history", "fallback", 0.8),)))
    semantic = _Search(RetrievalPage(()))
    coordinator = Stage38SearchCoordinator(lexical, semantic)
    context = SecurityContext(uuid4(), uuid4())
    requests = (
        RetrievalRequest("question", mode=RetrievalMode.SEMANTIC, cursor="cursor"),
        RetrievalRequest("question", mode=RetrievalMode.HYBRID, recorded_after=datetime.now(UTC)),
    )
    for request in requests:
        page = await coordinator.search(context, request)
        assert [item.source_id for item in page.hits] == ["fallback"]
        assert any("returned Stage 37 lexical results" in note for note in page.notes)
    assert [request.mode for request in lexical.requests] == [
        RetrievalMode.LEXICAL,
        RetrievalMode.LEXICAL,
    ]
    assert not semantic.requests


@pytest.mark.asyncio
async def test_hybrid_keeps_lexical_results_when_semantic_provider_fails() -> None:
    lexical = _Search(RetrievalPage((hit("conversation_history", "lexical", 1.0),)))
    semantic = _Search(RetrievalPage(()), error=RuntimeError("provider is offline"))
    page = await Stage38SearchCoordinator(lexical, semantic).search(
        SecurityContext(uuid4(), uuid4()),
        RetrievalRequest("question", mode=RetrievalMode.HYBRID),
    )
    assert [item.source_id for item in page.hits] == ["lexical"]
    assert any("semantic retrieval was unavailable" in note.lower() for note in page.notes)
    assert len(lexical.requests) == len(semantic.requests) == 1


@pytest.mark.asyncio
async def test_hybrid_keeps_semantic_results_when_lexical_search_fails() -> None:
    lexical = _Search(RetrievalPage(()), error=RuntimeError("lexical index is offline"))
    semantic = _Search(
        RetrievalPage((
            hit("student_notebook_revision", "semantic", 0.3, RetrievalMatchStrategy.SEMANTIC),
        ))
    )
    page = await Stage38SearchCoordinator(lexical, semantic).search(
        SecurityContext(uuid4(), uuid4()),
        RetrievalRequest("question", mode=RetrievalMode.HYBRID),
    )
    assert [item.source_id for item in page.hits] == ["semantic"]
    assert any("lexical retrieval was unavailable" in note.lower() for note in page.notes)


@pytest.mark.asyncio
async def test_hybrid_raises_when_both_retrieval_strategies_fail() -> None:
    lexical_error = RuntimeError("lexical offline")
    semantic_error = RuntimeError("semantic offline")
    coordinator = Stage38SearchCoordinator(
        _Search(RetrievalPage(()), error=lexical_error),
        _Search(RetrievalPage(()), error=semantic_error),
    )
    with pytest.raises(RuntimeError, match="lexical offline") as caught:
        await coordinator.search(
            SecurityContext(uuid4(), uuid4()),
            RetrievalRequest("question", mode=RetrievalMode.HYBRID),
        )
    assert caught.value.__cause__ is semantic_error


@pytest.mark.asyncio
async def test_semantic_provider_failure_falls_back_to_lexical() -> None:
    lexical = _Search(RetrievalPage((hit("conversation_history", "lexical", 1.0),)))
    semantic = _Search(RetrievalPage(()), error=RuntimeError("provider offline"))
    page = await Stage38SearchCoordinator(lexical, semantic).search(
        SecurityContext(uuid4(), uuid4()),
        RetrievalRequest("question", mode=RetrievalMode.SEMANTIC),
    )
    assert [item.source_id for item in page.hits] == ["lexical"]
    assert any("semantic retrieval was unavailable" in note.lower() for note in page.notes)


def test_validation_with_no_registry_and_unselected_filter() -> None:
    class UnregisteredSearch:
        pass

    request = RetrievalRequest("question", mode=RetrievalMode.SEMANTIC)
    Stage38SearchCoordinator(UnregisteredSearch())._validate_registered_sources(request)
    coordinator = Stage38SearchCoordinator(_Search(RetrievalPage(())))
    with pytest.raises(ValueError, match="filter sources are not selected"):
        coordinator._validate_registered_sources(
            RetrievalRequest(
                "question",
                mode=RetrievalMode.HYBRID,
                source_systems=("conversation_history",),
                filters=(
                    RetrievalFilter(
                        "student_notebook_revision.kind", RetrievalFilterOperator.EQ, "note"
                    ),
                ),
            )
        )
