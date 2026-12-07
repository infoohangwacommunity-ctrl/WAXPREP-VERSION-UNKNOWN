"""Stage 38 semantic and hybrid extension over the existing Stage 37 federation."""

from __future__ import annotations

from dataclasses import replace
from typing import Protocol

from waxprep.embeddings import SemanticNotebookRetrieval
from waxprep.retrieval import (
    RetrievalHit,
    RetrievalMatchStrategy,
    RetrievalMode,
    RetrievalPage,
    RetrievalRequest,
    RetrievalSortOrder,
)
from waxprep.security import SecurityContext

_RRF_CONSTANT = 60


class SearchPort(Protocol):
    """Existing Stage 37 federator search contract."""

    async def search(
        self, context: SecurityContext, request: RetrievalRequest
    ) -> RetrievalPage: ...


class Stage38SearchCoordinator:
    """Select semantic search or rank-fuse it with the existing lexical federation.

    Stage 37 remains the lexical source federation. Stage 38 contributes only
    Notebook semantic references in this initial registered integration. Raw
    vector distances and lexical scores are never compared; fusion uses ordinal
    ranks, and repeated discovery of one source revision is one result.
    """

    def __init__(
        self,
        lexical: SearchPort,
        semantic: SemanticNotebookRetrieval,
    ) -> None:
        self._lexical = lexical
        self._semantic = semantic

    async def search(self, context: SecurityContext, request: RetrievalRequest) -> RetrievalPage:
        if request.mode not in (RetrievalMode.SEMANTIC, RetrievalMode.HYBRID):
            return await self._lexical.search(context, request)
        unsupported = self._semantic_fallback_reason(request)
        if unsupported is not None:
            page = await self._lexical.search(context, replace(request, mode=RetrievalMode.LEXICAL))
            return self._with_note(
                page,
                f"Stage 38 does not support this request ({unsupported}); returned Stage 37 lexical results.",
            )

        if request.mode is RetrievalMode.SEMANTIC:
            try:
                semantic_only_page = await self._semantic.search(context, request)
            except Exception:
                page = await self._lexical.search(
                    context, replace(request, mode=RetrievalMode.LEXICAL)
                )
                return self._with_note(
                    page,
                    "Semantic retrieval was unavailable; returned Stage 37 lexical results.",
                )
            hits = tuple(
                replace(
                    hit,
                    source_rank=index,
                    fusion_score=1.0 / (_RRF_CONSTANT + index),
                )
                for index, hit in enumerate(semantic_only_page.hits, start=1)
            )
            notes = tuple(
                dict.fromkeys((
                    *semantic_only_page.notes,
                    "Semantic retrieval is bounded and has no continuation cursor.",
                ))
            )
            return RetrievalPage(hits, notes=notes)

        semantic_page: RetrievalPage | None = None
        lexical_page: RetrievalPage | None = None
        semantic_error: Exception | None = None
        lexical_error: Exception | None = None
        try:
            semantic_page = await self._semantic.search(context, request)
        except Exception as error:
            semantic_error = error
        try:
            lexical_page = await self._lexical.search(
                context, replace(request, mode=RetrievalMode.LEXICAL, cursor=None)
            )
        except Exception as error:
            lexical_error = error

        if lexical_page is None and semantic_page is None:
            assert lexical_error is not None
            if semantic_error is not None:
                raise lexical_error from semantic_error
            raise lexical_error
        if semantic_page is None:
            assert lexical_page is not None
            return self._with_note(
                lexical_page,
                "Semantic retrieval was unavailable; hybrid results contain Stage 37 lexical matches only.",
            )
        if lexical_page is None:
            return self._with_note(
                semantic_page,
                "Stage 37 lexical retrieval was unavailable; hybrid results contain semantic matches only.",
            )

        fused: dict[tuple[str, str], tuple[float, RetrievalHit]] = {}
        for page in (lexical_page, semantic_page):
            ranks: dict[tuple[str, str], int] = {}
            page_seen: set[tuple[str, str]] = set()
            for hit in page.hits:
                key = (hit.source_system, hit.source_id)
                if key in page_seen:
                    continue
                page_seen.add(key)
                # Multiple chunks of one exact source revision are one candidate;
                # retain its highest-ranked chunk reference.
                ranks.setdefault(key, len(ranks) + 1)
                contribution = 1.0 / (_RRF_CONSTANT + ranks[key])
                old_score, old_hit = fused.get(key, (0.0, hit))
                fused[key] = (old_score + contribution, old_hit)
        ordered = sorted(
            fused.items(),
            key=lambda item: (
                -item[1][0],
                item[0][0],
                item[0][1],
                item[1][1].source_locator or "",
            ),
        )[: request.page_size]
        hits = tuple(
            replace(
                hit,
                strategy=RetrievalMatchStrategy.HYBRID,
                score=hit.score,
                source_rank=rank,
                fusion_score=score,
            )
            for rank, (_key, (score, hit)) in enumerate(ordered, start=1)
        )
        notes = tuple(
            note
            for note in (*lexical_page.notes, *semantic_page.notes)
            if "continue with the returned source-bound cursor" not in note
        )
        if lexical_page.next_cursor is not None:
            notes += ("Hybrid retrieval is a bounded page without cursor continuation.",)
        notes = tuple(dict.fromkeys((*notes, "Hybrid retrieval is bounded and not exhaustive.")))
        return RetrievalPage(hits, notes=notes)

    @staticmethod
    def _semantic_fallback_reason(request: RetrievalRequest) -> str | None:
        if request.cursor is not None:
            return "continuation cursors"
        if request.filters:
            return "structured filters"
        if request.recorded_after is not None or request.recorded_before is not None:
            return "recorded-time filters"
        if request.sort_order is not RetrievalSortOrder.RELEVANCE:
            return "non-relevance sorting"
        return None

    @staticmethod
    def _with_note(page: RetrievalPage, note: str) -> RetrievalPage:
        return replace(page, notes=tuple(dict.fromkeys((*page.notes, note))))


__all__ = ["Stage38SearchCoordinator"]
