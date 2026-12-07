"""Provider-neutral retrieval contracts for source-owned searchable records.

Retrieval discovers candidates; source owners remain authoritative for record
resolution, and a search match does not establish factual truth.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol

from waxprep.security import SecurityContext

DEFAULT_RETRIEVAL_PAGE_SIZE = 20
MAX_RETRIEVAL_PAGE_SIZE = 100
MAX_RETRIEVAL_QUERY_LENGTH = 2_000
MAX_RETRIEVAL_CURSOR_LENGTH = 262_144


class RetrievalError(Exception):
    """Base error for retrieval contract failures."""


class InvalidRetrievalCursorError(RetrievalError):
    """A cursor is malformed or belongs to a different search request."""


class RetrievalMatchStrategy(StrEnum):
    """The matching family that produced a candidate."""

    LEXICAL = "lexical"
    FUZZY_LEXICAL = "fuzzy_lexical"
    SEMANTIC = "semantic"
    HYBRID = "hybrid"
    EXACT = "exact"
    PREFIX = "prefix"


class RetrievalSortOrder(StrEnum):
    """Stable cross-source ordering for relevance or historical timelines."""

    RELEVANCE = "relevance"
    RECORDED_ASC = "recorded_ascending"
    RECORDED_DESC = "recorded_descending"


class RetrievalFilterOperator(StrEnum):
    """Safe comparison operators for explicitly source-qualified metadata filters."""

    EQ = "eq"
    IN = "in"
    GTE = "gte"
    LTE = "lte"
    VALID_AT = "valid_at"


@dataclass(frozen=True, slots=True)
class RetrievalFilter:
    """One validated source-qualified exact metadata constraint."""

    field: str
    operator: RetrievalFilterOperator
    value: str | tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.field, str) or self.field.count(".") != 1:
            raise ValueError("filter field must be source-qualified as source.field")
        source, field = self.field.split(".")
        if not source or not field or len(self.field) > 160:
            raise ValueError("filter field is invalid")
        if not isinstance(self.operator, RetrievalFilterOperator):
            raise TypeError("filter operator must be a RetrievalFilterOperator")
        if self.operator is RetrievalFilterOperator.EQ:
            if not isinstance(self.value, str) or not self.value or len(self.value) > 256:
                raise ValueError("eq filter values must be non-empty strings up to 256 chars")
        elif self.operator in (
            RetrievalFilterOperator.GTE,
            RetrievalFilterOperator.LTE,
            RetrievalFilterOperator.VALID_AT,
        ):
            if not isinstance(self.value, str) or not self.value or len(self.value) > 64:
                raise ValueError("temporal filters require a bounded ISO timestamp string")
            try:
                parsed_time = datetime.fromisoformat(self.value)
                if parsed_time.utcoffset() is None:
                    raise ValueError("temporal filters require a timezone-aware timestamp")
            except ValueError as error:
                raise ValueError("temporal filters require an ISO timestamp") from error
        elif (
            not isinstance(self.value, tuple)
            or not self.value
            or len(self.value) > 20
            or not all(isinstance(item, str) and item and len(item) <= 256 for item in self.value)
        ):
            raise ValueError("in filter values must be a tuple of 1..20 bounded strings")


class RetrievalMode(StrEnum):
    """Request-selectable lexical, semantic, and combined retrieval strategies."""

    LEXICAL = "lexical"
    FUZZY_LEXICAL = "fuzzy_lexical"
    SEMANTIC = "semantic"
    HYBRID = "hybrid"
    EXACT = "exact"
    PREFIX = "prefix"

    @property
    def match_strategy(self) -> RetrievalMatchStrategy:
        """Return the corresponding strategy for a single-mode source request."""
        return RetrievalMatchStrategy(self.value)


@dataclass(frozen=True, slots=True)
class RetrievalRequest:
    """A bounded source-neutral lexical objective and recorded-time filter.

    Time bounds are inclusive and apply to the source's recorded timestamp;
    they do not imply event time, observation time, or valid time.
    """

    query: str
    page_size: int = DEFAULT_RETRIEVAL_PAGE_SIZE
    recorded_after: datetime | None = None
    recorded_before: datetime | None = None
    cursor: str | None = None
    source_systems: tuple[str, ...] | None = None
    mode: RetrievalMode = RetrievalMode.LEXICAL
    filters: tuple[RetrievalFilter, ...] = ()
    sort_order: RetrievalSortOrder = RetrievalSortOrder.RELEVANCE

    def __post_init__(self) -> None:
        if not isinstance(self.query, str):
            raise TypeError("query must be text")
        if not self.query.strip():
            raise ValueError("query must contain searchable text")
        if len(self.query) > MAX_RETRIEVAL_QUERY_LENGTH:
            raise ValueError(f"query must be at most {MAX_RETRIEVAL_QUERY_LENGTH} characters")
        if isinstance(self.page_size, bool) or not isinstance(self.page_size, int):
            raise TypeError("page_size must be an integer")
        if not 1 <= self.page_size <= MAX_RETRIEVAL_PAGE_SIZE:
            raise ValueError(f"page_size must be between 1 and {MAX_RETRIEVAL_PAGE_SIZE}")
        for name, value in (
            ("recorded_after", self.recorded_after),
            ("recorded_before", self.recorded_before),
        ):
            if value is not None and (not isinstance(value, datetime) or value.utcoffset() is None):
                raise ValueError(f"{name} must be a timezone-aware datetime")
        if (
            self.recorded_after is not None
            and self.recorded_before is not None
            and self.recorded_after > self.recorded_before
        ):
            raise ValueError("recorded_after must not be later than recorded_before")
        if self.cursor is not None:
            if not isinstance(self.cursor, str):
                raise TypeError("cursor must be text or None")
            if not self.cursor or len(self.cursor) > MAX_RETRIEVAL_CURSOR_LENGTH:
                raise ValueError("cursor is empty or exceeds the supported length")
        if not isinstance(self.mode, RetrievalMode):
            raise TypeError("mode must be a RetrievalMode")
        if not isinstance(self.sort_order, RetrievalSortOrder):
            raise TypeError("sort_order must be a RetrievalSortOrder")
        if not isinstance(self.filters, tuple) or not all(
            isinstance(item, RetrievalFilter) for item in self.filters
        ):
            raise TypeError("filters must be a tuple of RetrievalFilter values")
        filter_keys = {(item.field, item.operator) for item in self.filters}
        if len(self.filters) > 20 or len(filter_keys) != len(self.filters):
            raise ValueError("filters must contain at most 20 unique field/operator pairs")
        if self.source_systems is not None:
            if not isinstance(self.source_systems, tuple) or not self.source_systems:
                raise ValueError("source_systems must be a non-empty tuple or None")
            if not all(isinstance(item, str) and item.strip() for item in self.source_systems):
                raise ValueError("source_systems must contain non-empty source names")
            if len(set(self.source_systems)) != len(self.source_systems):
                raise ValueError("source_systems must be unique")
            if any(len(item) > 128 for item in self.source_systems):
                raise ValueError("source_systems values must be at most 128 characters")

    def fingerprint(self) -> str:
        """Return a stable digest binding a continuation to its query and filters."""
        payload = {
            "query": self.query,
            "recorded_after": _canonical_time(self.recorded_after),
            "recorded_before": _canonical_time(self.recorded_before),
            "source_systems": sorted(self.source_systems) if self.source_systems else None,
            "mode": self.mode.value,
            "sort_order": self.sort_order.value,
            "filters": [
                {"field": item.field, "operator": item.operator.value, "value": item.value}
                for item in sorted(self.filters, key=lambda item: (item.field, item.operator.value))
            ],
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(encoded).hexdigest()


def _canonical_time(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat()


@dataclass(frozen=True, slots=True)
class RetrievalHit:
    """A ranked source reference; score is local to its source and strategy."""

    source_system: str
    source_id: str
    source_locator: str | None
    recorded_at: datetime | None
    strategy: RetrievalMatchStrategy
    score: float
    source_rank: int | None = None
    fusion_score: float | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.source_system, str) or not self.source_system.strip():
            raise ValueError("source_system must be non-empty text")
        if len(self.source_system) > 128:
            raise ValueError("source_system must be at most 128 characters")
        if not isinstance(self.source_id, str) or not self.source_id.strip():
            raise ValueError("source_id must be non-empty text")
        if len(self.source_id) > 256:
            raise ValueError("source_id must be at most 256 characters")
        if self.source_locator is not None and (
            not isinstance(self.source_locator, str) or len(self.source_locator) > 1_024
        ):
            raise ValueError("source_locator must be text of at most 1024 characters")
        if self.recorded_at is not None and (
            not isinstance(self.recorded_at, datetime) or self.recorded_at.utcoffset() is None
        ):
            raise ValueError("recorded_at must be a timezone-aware datetime or None")
        if not isinstance(self.strategy, RetrievalMatchStrategy):
            raise TypeError("strategy must be a RetrievalMatchStrategy")
        if isinstance(self.score, bool) or not isinstance(self.score, (float, int)):
            raise TypeError("score must be a finite non-negative number")
        if not math.isfinite(self.score) or self.score < 0:
            raise ValueError("score must be a finite non-negative number")
        if self.source_rank is not None and (
            isinstance(self.source_rank, bool)
            or not isinstance(self.source_rank, int)
            or self.source_rank < 1
        ):
            raise ValueError("source_rank must be a positive integer or None")
        if self.fusion_score is not None and (
            isinstance(self.fusion_score, bool)
            or not isinstance(self.fusion_score, (int, float))
            or not math.isfinite(self.fusion_score)
            or self.fusion_score < 0
        ):
            raise ValueError("fusion_score must be finite and non-negative or None")


@dataclass(frozen=True, slots=True)
class RetrievalPage:
    """One bounded result page with an optional source-owned continuation."""

    hits: tuple[RetrievalHit, ...]
    next_cursor: str | None = None
    notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.hits, tuple) or not all(
            isinstance(hit, RetrievalHit) for hit in self.hits
        ):
            raise TypeError("hits must be a tuple of RetrievalHit values")
        if self.next_cursor is not None:
            if not isinstance(self.next_cursor, str):
                raise TypeError("next_cursor must be text or None")
            if not self.next_cursor or len(self.next_cursor) > MAX_RETRIEVAL_CURSOR_LENGTH:
                raise ValueError("next_cursor is empty or exceeds the supported length")
            if not self.hits:
                raise ValueError("a continuation cursor requires at least one hit")
        if not isinstance(self.notes, tuple) or not all(
            isinstance(item, str) for item in self.notes
        ):
            raise TypeError("notes must be a tuple of strings")


@dataclass(frozen=True, slots=True)
class RetrievalObservation:
    """Privacy-safe measurements for one federated invocation."""

    mode: RetrievalMode
    selected_source_count: int
    returned_hit_count: int
    partial: bool
    duration_ms: float


class RetrievalSource(Protocol):
    """One explicitly composed searchable source with owner-authorized reads."""

    @property
    def source_system(self) -> str: ...

    async def search(
        self, context: SecurityContext, request: RetrievalRequest
    ) -> RetrievalPage: ...


__all__ = [
    "DEFAULT_RETRIEVAL_PAGE_SIZE",
    "InvalidRetrievalCursorError",
    "MAX_RETRIEVAL_CURSOR_LENGTH",
    "MAX_RETRIEVAL_PAGE_SIZE",
    "MAX_RETRIEVAL_QUERY_LENGTH",
    "RetrievalError",
    "RetrievalFilter",
    "RetrievalFilterOperator",
    "RetrievalHit",
    "RetrievalMatchStrategy",
    "RetrievalMode",
    "RetrievalObservation",
    "RetrievalPage",
    "RetrievalRequest",
    "RetrievalSortOrder",
    "RetrievalSource",
]
