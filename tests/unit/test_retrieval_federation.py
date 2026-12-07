"""Tests for extensible, scoped multi-source retrieval and rank fusion."""

from __future__ import annotations

import asyncio
import base64
import secrets
import zlib
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from waxprep.retrieval import (
    InvalidRetrievalCursorError,
    RetrievalFilter,
    RetrievalFilterOperator,
    RetrievalHit,
    RetrievalMatchStrategy,
    RetrievalMode,
    RetrievalPage,
    RetrievalRequest,
    RetrievalSortOrder,
)
from waxprep.retrieval.federation import RetrievalFederator, UnknownRetrievalSourceError
from waxprep.security import SecurityContext

NOW = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)


def hit(source: str, source_id: str, score: float = 0.5) -> RetrievalHit:
    return RetrievalHit(source, source_id, None, NOW, RetrievalMatchStrategy.LEXICAL, score)


class Source:
    def __init__(self, name: str, pages: dict[str | None, RetrievalPage]) -> None:
        self.source_system = name
        self.pages = pages
        self.calls: list[tuple[SecurityContext, RetrievalRequest]] = []

    async def search(self, context: SecurityContext, request: RetrievalRequest) -> RetrievalPage:
        self.calls.append((context, request))
        return self.pages[request.cursor]


class CancelledSource:
    source_system = "cancelled"

    async def search(self, context: SecurityContext, request: RetrievalRequest) -> RetrievalPage:
        raise asyncio.CancelledError


class BrokenSource:
    source_system = "broken"

    async def search(self, context: SecurityContext, request: RetrievalRequest) -> RetrievalPage:
        raise RuntimeError("private database detail")


class InvalidPageSource:
    source_system = "invalid"

    async def search(self, context: SecurityContext, request: RetrievalRequest) -> RetrievalPage:
        return object()  # type: ignore[return-value]


class OversizedSource:
    source_system = "oversized"

    async def search(self, context: SecurityContext, request: RetrievalRequest) -> RetrievalPage:
        return RetrievalPage((hit(self.source_system, "one"), hit(self.source_system, "two")))


class WrongOwnerSource:
    source_system = "expected"

    async def search(self, context: SecurityContext, request: RetrievalRequest) -> RetrievalPage:
        return RetrievalPage((hit("unexpected", "one"),))


def test_federator_emits_privacy_safe_metrics_without_query_or_scope() -> None:
    observations = []
    source = Source("source", {None: RetrievalPage((hit("source", "item"),))})
    federation = RetrievalFederator((source,), observer=observations.append)
    result = asyncio.run(
        federation.search(
            SecurityContext(uuid4(), uuid4()),
            RetrievalRequest("private learner query", mode=RetrievalMode.EXACT),
        )
    )
    assert len(result.hits) == 1
    observation = observations[0]
    assert observation.mode is RetrievalMode.EXACT
    assert observation.selected_source_count == 1
    assert observation.returned_hit_count == 1
    assert observation.partial is False
    assert observation.duration_ms >= 0
    assert "private learner query" not in repr(observation)


def test_federator_ignores_observer_failures() -> None:
    def broken_observer(_observation) -> None:
        raise RuntimeError("telemetry backend down")

    result = asyncio.run(
        RetrievalFederator(
            (Source("source", {None: RetrievalPage((hit("source", "item"),))}),),
            observer=broken_observer,
        ).search(SecurityContext(uuid4(), uuid4()), RetrievalRequest("query"))
    )
    assert len(result.hits) == 1


def test_federator_exposes_stable_coordinator_identity_and_validates_call_arguments() -> None:
    federation = RetrievalFederator((Source("one", {None: RetrievalPage(())}),))
    assert federation.source_system == "retrieval_federation"
    with pytest.raises(TypeError, match="SecurityContext"):
        asyncio.run(federation.search(object(), RetrievalRequest("query")))  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="RetrievalRequest"):
        asyncio.run(federation.search(SecurityContext(uuid4(), uuid4()), object()))  # type: ignore[arg-type]


def test_federator_propagates_cancellation_instead_of_reporting_source_failure() -> None:
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            RetrievalFederator((CancelledSource(),)).search(
                SecurityContext(uuid4(), uuid4()), RetrievalRequest("query")
            )
        )


def test_federator_applies_oldest_first_order_across_sources() -> None:
    context = SecurityContext(uuid4(), uuid4())
    old = hit("old", "one")
    recent = RetrievalHit(
        "recent", "two", None, NOW + timedelta(days=1), RetrievalMatchStrategy.LEXICAL, 0.9
    )
    federation = RetrievalFederator((
        Source("old", {None: RetrievalPage((old,))}),
        Source("recent", {None: RetrievalPage((recent,))}),
    ))
    page = asyncio.run(
        federation.search(
            context,
            RetrievalRequest("query", sort_order=RetrievalSortOrder.RECORDED_ASC),
        )
    )
    assert [item.source_id for item in page.hits] == ["one", "two"]


def test_federator_applies_newest_first_order_across_sources() -> None:
    context = SecurityContext(uuid4(), uuid4())
    old = hit("old", "one")
    recent = RetrievalHit(
        "recent", "two", None, NOW + timedelta(days=1), RetrievalMatchStrategy.LEXICAL, 0.1
    )
    federation = RetrievalFederator((
        Source("old", {None: RetrievalPage((old,))}),
        Source("recent", {None: RetrievalPage((recent,))}),
    ))
    page = asyncio.run(
        federation.search(
            context,
            RetrievalRequest("query", sort_order=RetrievalSortOrder.RECORDED_DESC),
        )
    )
    assert [item.source_id for item in page.hits] == ["two", "one"]


def test_relevance_rank_fusion_interleaves_sources_and_ties_ignore_raw_scores() -> None:
    context = SecurityContext(uuid4(), uuid4())
    source_a = Source(
        "alpha",
        {None: RetrievalPage((hit("alpha", "z-high-score", 0.01), hit("alpha", "a-second", 0.99)))},
    )
    source_b = Source(
        "beta",
        {None: RetrievalPage((hit("beta", "a-low-score", 0.99), hit("beta", "z-second", 0.01)))},
    )
    page = asyncio.run(
        RetrievalFederator((source_b, source_a)).search(
            context, RetrievalRequest("query", page_size=4)
        )
    )
    assert [(item.source_system, item.source_id) for item in page.hits] == [
        ("alpha", "z-high-score"),
        ("beta", "a-low-score"),
        ("alpha", "a-second"),
        ("beta", "z-second"),
    ]
    assert [item.fusion_score for item in page.hits] == [1 / 61, 1 / 61, 1 / 62, 1 / 62]


def test_federator_merges_registered_sources_with_rank_fusion_and_continuation() -> None:
    context = SecurityContext(uuid4(), uuid4())
    conversation = Source(
        "conversation_history",
        {
            None: RetrievalPage(
                (hit("conversation_history", "first", 0.001),), "conversation-next"
            ),
            "conversation-next": RetrievalPage((hit("conversation_history", "second", 0.9),)),
        },
    )
    notebook = Source(
        "student_notebook", {None: RetrievalPage((hit("student_notebook", "note", 0.8),))}
    )
    federation = RetrievalFederator((notebook, conversation))

    first = asyncio.run(
        federation.search(context, RetrievalRequest("open vocabulary", page_size=1))
    )
    assert first.hits == (
        RetrievalHit(
            "conversation_history",
            "first",
            None,
            NOW,
            RetrievalMatchStrategy.LEXICAL,
            0.001,
            source_rank=1,
            fusion_score=1 / 61,
        ),
    )
    assert first.next_cursor is not None
    assert first.notes
    assert [call[1].page_size for call in conversation.calls] == [1]
    assert notebook.calls[0][1].query == "open vocabulary"

    second = asyncio.run(
        federation.search(
            context, RetrievalRequest("open vocabulary", page_size=1, cursor=first.next_cursor)
        )
    )
    assert second.hits[0].source_system == "student_notebook"
    assert second.hits[0].source_rank == 1
    assert second.next_cursor is not None

    third = asyncio.run(
        federation.search(
            context, RetrievalRequest("open vocabulary", page_size=1, cursor=second.next_cursor)
        )
    )
    assert third.hits[0].source_id == "second"
    assert third.hits[0].source_rank == 2
    assert third.hits[0].fusion_score == 1 / 62
    assert third.next_cursor is None
    assert conversation.calls[-1][1].cursor == "conversation-next"


def test_federator_applies_explicit_source_selection_and_validates_registry() -> None:
    context = SecurityContext(uuid4(), uuid4())
    chosen = Source("chosen", {None: RetrievalPage((hit("chosen", "one"),))})
    omitted = Source("omitted", {None: RetrievalPage(())})
    federation = RetrievalFederator((chosen, omitted))
    page = asyncio.run(
        federation.search(
            context,
            RetrievalRequest(
                "query",
                source_systems=("chosen",),
                mode=RetrievalMode.EXACT,
                filters=(RetrievalFilter("chosen.kind", RetrievalFilterOperator.EQ, "note"),),
            ),
        )
    )
    assert [result.source_system for result in page.hits] == ["chosen"]
    assert len(chosen.calls) == 1
    assert omitted.calls == []
    assert chosen.calls[0][1].mode is RetrievalMode.EXACT
    assert chosen.calls[0][1].filters[0].field == "chosen.kind"
    with pytest.raises(UnknownRetrievalSourceError, match="unregistered"):
        asyncio.run(
            federation.search(context, RetrievalRequest("query", source_systems=("missing",)))
        )


def test_federator_rejects_unknown_or_unselected_structured_filter_sources() -> None:
    context = SecurityContext(uuid4(), uuid4())
    federation = RetrievalFederator((
        Source("one", {None: RetrievalPage(())}),
        Source("two", {None: RetrievalPage(())}),
    ))
    unknown = RetrievalRequest(
        "query",
        filters=(RetrievalFilter("missing.state", RetrievalFilterOperator.EQ, "candidate"),),
    )
    with pytest.raises(UnknownRetrievalSourceError, match="structured filters"):
        asyncio.run(federation.search(context, unknown))
    unselected = RetrievalRequest(
        "query",
        source_systems=("one",),
        filters=(RetrievalFilter("two.state", RetrievalFilterOperator.EQ, "candidate"),),
    )
    with pytest.raises(ValueError, match="not selected"):
        asyncio.run(federation.search(context, unselected))


def test_federator_rejects_invalid_registry_and_cursor_state() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        RetrievalFederator(())
    with pytest.raises(ValueError, match="at most"):
        RetrievalFederator(
            tuple(Source(f"source-{index}", {None: RetrievalPage(())}) for index in range(9))
        )
    duplicate = Source("same", {None: RetrievalPage(())})
    with pytest.raises(ValueError, match="unique"):
        RetrievalFederator((duplicate, Source("same", {None: RetrievalPage(())})))
    with pytest.raises(ValueError, match="non-empty"):
        RetrievalFederator((Source(" ", {None: RetrievalPage(())}),))

    context = SecurityContext(uuid4(), uuid4())
    source = Source(
        "only", {None: RetrievalPage((hit("only", "one"),), "next"), "next": RetrievalPage(())}
    )
    federation = RetrievalFederator((source,))
    page = asyncio.run(federation.search(context, RetrievalRequest("query")))
    assert page.next_cursor is not None
    with pytest.raises(InvalidRetrievalCursorError, match="invalid"):
        asyncio.run(federation.search(context, RetrievalRequest("query", cursor="%%%")))
    with pytest.raises(InvalidRetrievalCursorError, match="scope"):
        asyncio.run(
            federation.search(
                SecurityContext(uuid4(), context.tenant_id),
                RetrievalRequest("query", cursor=page.next_cursor),
            )
        )
    with pytest.raises(InvalidRetrievalCursorError, match="scope"):
        asyncio.run(
            federation.search(context, RetrievalRequest("other query", cursor=page.next_cursor))
        )
    with pytest.raises(UnknownRetrievalSourceError, match="unregistered"):
        asyncio.run(
            federation.search(
                context,
                RetrievalRequest("query", cursor=page.next_cursor, source_systems=("other",)),
            )
        )
    alternate = Source("alternate", {None: RetrievalPage(())})
    selected_federation = RetrievalFederator((source, alternate))
    selected_page = asyncio.run(
        selected_federation.search(context, RetrievalRequest("query", source_systems=("only",)))
    )
    with pytest.raises(InvalidRetrievalCursorError, match="scope"):
        asyncio.run(
            selected_federation.search(
                context,
                RetrievalRequest(
                    "query", cursor=selected_page.next_cursor, source_systems=("alternate",)
                ),
            )
        )


def test_federator_reports_failed_invalid_and_overflowing_sources_as_partial() -> None:
    context = SecurityContext(uuid4(), uuid4())
    for source in (BrokenSource(), InvalidPageSource(), OversizedSource(), WrongOwnerSource()):
        page = asyncio.run(
            RetrievalFederator((source,)).search(context, RetrievalRequest("query", page_size=1))
        )
        assert page.hits == ()
        assert page.next_cursor is None
        assert len(page.notes) == 1
        assert "source" in page.notes[0].lower()
        assert "private database detail" not in page.notes[0]


def test_federator_preserves_failure_note_on_later_buffered_page() -> None:
    context = SecurityContext(uuid4(), uuid4())
    healthy = Source(
        "healthy",
        {
            None: RetrievalPage((hit("healthy", "one"),), "healthy-next"),
            "healthy-next": RetrievalPage((hit("healthy", "two"),)),
        },
    )
    first = asyncio.run(
        RetrievalFederator((healthy, BrokenSource())).search(
            context, RetrievalRequest("query", page_size=1)
        )
    )
    assert first.next_cursor is not None
    assert any("broken" in note for note in first.notes)
    second = asyncio.run(
        RetrievalFederator((healthy, BrokenSource())).search(
            context, RetrievalRequest("query", page_size=1, cursor=first.next_cursor)
        )
    )
    assert second.hits[0].source_id == "two"
    assert any("broken" in note for note in second.notes)


def test_federator_preserves_source_failure_note_with_partial_success() -> None:
    context = SecurityContext(uuid4(), uuid4())
    healthy = Source("healthy", {None: RetrievalPage((hit("healthy", "one"),))})
    page = asyncio.run(
        RetrievalFederator((healthy, BrokenSource())).search(context, RetrievalRequest("query"))
    )
    assert [result.source_id for result in page.hits] == ["one"]
    assert any("broken" in note for note in page.notes)


def test_federator_handles_a_continuation_with_only_buffered_hits_left() -> None:
    context = SecurityContext(uuid4(), uuid4())
    source = Source("only", {None: RetrievalPage((hit("only", "first"),))})
    other = Source("other", {None: RetrievalPage((hit("other", "second"),))})
    federation = RetrievalFederator((source, other))
    first = asyncio.run(federation.search(context, RetrievalRequest("query", page_size=1)))
    assert first.next_cursor is not None
    second = asyncio.run(
        federation.search(context, RetrievalRequest("query", page_size=5, cursor=first.next_cursor))
    )
    assert [item.source_id for item in second.hits] == ["second"]
    assert second.next_cursor is None


def test_federator_rejects_cursor_json_state_over_raw_size_bound() -> None:
    from waxprep.retrieval.federation import _CursorHit

    context = SecurityContext(uuid4(), uuid4())
    federation = RetrievalFederator((Source("only", {None: RetrievalPage(())}),))
    buffer = tuple(
        _CursorHit(
            source_system="only",
            source_id=secrets.token_urlsafe(192),
            source_locator=secrets.token_urlsafe(768),
            recorded_at=NOW.isoformat(),
            strategy="lexical",
            score=0.5,
            source_rank=index + 1,
            fusion_score=1 / (61 + index),
        )
        for index in range(2_000)
    )
    with pytest.raises(ValueError, match="JSON"):
        federation._encode_cursor(context, RetrievalRequest("query"), ("only",), (), buffer)


def test_federator_rejects_decompression_bomb_and_truncated_state() -> None:
    from waxprep.retrieval.federation import _MAX_FEDERATED_CURSOR_JSON

    bomb = "z1." + base64.urlsafe_b64encode(
        zlib.compress(b"x" * (_MAX_FEDERATED_CURSOR_JSON + 100))
    ).decode().rstrip("=")
    with pytest.raises(InvalidRetrievalCursorError, match="invalid"):
        RetrievalFederator._decode_cursor(bomb)
    truncated = "z1." + base64.urlsafe_b64encode(zlib.compress(b"{}")).decode().rstrip("=")[:-2]
    with pytest.raises(InvalidRetrievalCursorError, match="invalid"):
        RetrievalFederator._decode_cursor(truncated)
    invalid_zlib = "z1." + base64.urlsafe_b64encode(b"not a zlib stream").decode().rstrip("=")
    with pytest.raises(InvalidRetrievalCursorError, match="invalid"):
        RetrievalFederator._decode_cursor(invalid_zlib)


def test_federator_rejects_cursor_over_its_size_bound() -> None:
    context = SecurityContext(uuid4(), uuid4())
    federation = RetrievalFederator((Source("only", {None: RetrievalPage(())}),))
    states = ()
    from waxprep.retrieval.federation import _CursorHit

    buffer = tuple(
        _CursorHit(
            source_system="only",
            source_id=secrets.token_urlsafe(192),
            source_locator=secrets.token_urlsafe(768),
            recorded_at=NOW.isoformat(),
            strategy="lexical",
            score=0.5,
            source_rank=index + 1,
            fusion_score=1 / (61 + index),
        )
        for index in range(800)
    )
    with pytest.raises(ValueError, match="bounded size"):
        federation._encode_cursor(context, RetrievalRequest("query"), ("only",), states, buffer)


def test_registered_source_systems_reflects_the_composed_sources() -> None:
    federation = RetrievalFederator((
        Source("conversation_history", {None: RetrievalPage(())}),
        Source("student_notebook_revision", {None: RetrievalPage(())}),
    ))
    assert federation.registered_source_systems == (
        "conversation_history",
        "student_notebook_revision",
    )
