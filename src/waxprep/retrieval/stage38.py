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
from waxprep.retrieval.federation import UnknownRetrievalSourceError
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

    source_system = "retrieval_federation"

    def __init__(
        self,
        lexical: SearchPort,
        semantic: SemanticNotebookRetrieval | None = None,
    ) -> None:
        self._lexical = lexical
        self._semantic = semantic

    async def search(self, context: SecurityContext, request: RetrievalRequest) -> RetrievalPage:
        if request.mode not in (RetrievalMode.SEMANTIC, RetrievalMode.HYBRID):
            return await self._lexical.search(context, request)
        self._validate_registered_sources(request)
        if self._semantic is None:
            page = await self._lexical.search(context, replace(request, mode=RetrievalMode.LEXICAL))
            return self._with_note(
                page,
                "No Stage 38 embedding provider is configured; returned Stage 37 lexical results.",
            )
        if (
            request.source_systems is not None
            and "student_notebook_revision" not in request.source_systems
        ):
            page = await self._lexical.search(context, replace(request, mode=RetrievalMode.LEXICAL))
            return self._with_note(
                page,
                "Stage 38 currently indexes only Notebook revisions; returned Stage 37 lexical "
                "results for the selected sources.",
            )
        if not self._semantic_request_supported(request):
            page = await self._lexical.search(context, replace(request, mode=RetrievalMode.LEXICAL))
            return self._with_note(
                page,
                "Stage 38 cannot honor all request options; returned Stage 37 lexical results.",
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
                    "Stage 38 semantic matching is currently indexed for active Notebook revisions only.",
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
            assert lexical_error is not None and semantic_error is not None
            raise lexical_error from semantic_error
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
        for page_index, page in enumerate((lexical_page, semantic_page)):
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
                # For a Notebook revision found by both legs, keep the semantic
                # best-chunk locator while retaining reciprocal-rank fusion.
                if page_index == 1 and hit.source_system == "student_notebook_revision":
                    old_hit = hit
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
        notes = tuple(
            dict.fromkeys((
                *notes,
                "Hybrid retrieval is bounded and not exhaustive.",
                "The Stage 38 semantic leg currently covers active Notebook revisions only; "
                "other selected sources contribute lexical candidates.",
            ))
        )
        return RetrievalPage(hits, notes=notes)

    def _validate_registered_sources(self, request: RetrievalRequest) -> None:
        registered_value = getattr(self._lexical, "registered_source_systems", None)
        if registered_value is None:
            return
        registered = set(registered_value)
        selected = set(request.source_systems or registered)
        unknown = tuple(sorted(selected - registered))
        if unknown:
            raise UnknownRetrievalSourceError(f"unregistered retrieval sources: {unknown}")
        filter_sources = {item.field.split(".", 1)[0] for item in request.filters}
        unknown_filters = tuple(sorted(filter_sources - registered))
        if unknown_filters:
            raise UnknownRetrievalSourceError(
                f"structured filters name unregistered sources: {unknown_filters}"
            )
        unselected_filters = tuple(sorted(filter_sources - selected))
        if unselected_filters:
            raise ValueError(f"structured filter sources are not selected: {unselected_filters}")

    @staticmethod
    def _semantic_request_supported(request: RetrievalRequest) -> bool:
        return (
            request.cursor is None
            and not request.filters
            and request.recorded_after is None
            and request.recorded_before is None
            and request.sort_order is RetrievalSortOrder.RELEVANCE
        )

    @staticmethod
    def _with_note(page: RetrievalPage, note: str) -> RetrievalPage:
        return replace(page, notes=tuple(dict.fromkeys((*page.notes, note))))


__all__ = ["Stage38SearchCoordinator"]
