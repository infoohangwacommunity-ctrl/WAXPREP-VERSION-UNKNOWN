"""Bounded federation and rank fusion across independently owned sources."""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import json
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from time import perf_counter
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from waxprep.retrieval import (
    MAX_RETRIEVAL_PAGE_SIZE,
    InvalidRetrievalCursorError,
    RetrievalHit,
    RetrievalObservation,
    RetrievalPage,
    RetrievalRequest,
    RetrievalSortOrder,
    RetrievalSource,
)
from waxprep.security import SecurityContext

_MAX_SOURCES = 8
_MAX_FEDERATED_CURSOR = 262_144
_MAX_FEDERATED_CURSOR_JSON = 2_000_000
_RRF_CONSTANT = 60
_CURSOR_VERSION = 1


class UnknownRetrievalSourceError(ValueError):
    """The request selected a source that was not registered in this process."""


class _CursorHit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    source_system: str = Field(min_length=1, max_length=128)
    source_id: str = Field(min_length=1, max_length=256)
    source_locator: str | None = Field(default=None, max_length=1_024)
    recorded_at: str | None = Field(default=None, max_length=128)
    strategy: str = Field(min_length=1, max_length=32)
    score: float = Field(ge=0, allow_inf_nan=False)
    source_rank: int = Field(ge=1)
    fusion_score: float = Field(ge=0, allow_inf_nan=False)


class _SourceState(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    source_system: str = Field(min_length=1, max_length=128)
    cursor: str | None = Field(default=None, max_length=65_536)
    done: bool
    offset: int = Field(ge=0)
    failure: str | None = Field(default=None, max_length=32)


class _FederatedCursor(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    version: int
    fingerprint: str
    principal_id: str
    tenant_id: str
    source_systems: tuple[str, ...]
    sources: tuple[_SourceState, ...]
    buffer: tuple[_CursorHit, ...]


@dataclass(frozen=True, slots=True)
class RetrievalFederator:
    """Execute owner-authorized source queries and fuse by reciprocal rank.

    Source-local relevance scores are never compared. Reciprocal Rank Fusion
    operates on each source's ordinal ranks, with deterministic source/ID tie
    breaks. Cursor state is bounded and scope-bound; sources still reauthorize
    every page through their own repositories.
    """

    sources: tuple[RetrievalSource, ...]
    source_system: ClassVar[str] = "retrieval_federation"
    observer: Callable[[RetrievalObservation], None] | None = None

    @property
    def registered_source_systems(self) -> tuple[str, ...]:
        """Names recognized by this exact source federation."""
        return tuple(source.source_system for source in self.sources)

    def __post_init__(self) -> None:
        if not isinstance(self.sources, tuple) or not self.sources:
            raise ValueError("sources must be a non-empty tuple")
        if len(self.sources) > _MAX_SOURCES:
            raise ValueError(f"at most {_MAX_SOURCES} retrieval sources may be federated")
        names = tuple(source.source_system for source in self.sources)
        if len(set(names)) != len(names) or any(not name.strip() for name in names):
            raise ValueError("retrieval source names must be non-empty and unique")

    async def search(self, context: SecurityContext, request: RetrievalRequest) -> RetrievalPage:
        started_at = perf_counter()
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(request, RetrievalRequest):
            raise TypeError("request must be a RetrievalRequest")
        registered = {source.source_system: source for source in self.sources}
        selected = (
            tuple(sorted(registered))
            if request.source_systems is None
            else tuple(sorted(request.source_systems))
        )
        unknown = tuple(name for name in selected if name not in registered)
        if unknown:
            raise UnknownRetrievalSourceError(f"unregistered retrieval sources: {unknown}")
        filter_sources = tuple(sorted({item.field.split(".")[0] for item in request.filters}))
        unknown_filter_sources = tuple(name for name in filter_sources if name not in registered)
        if unknown_filter_sources:
            raise UnknownRetrievalSourceError(
                f"structured filters name unregistered sources: {unknown_filter_sources}"
            )
        unselected_filter_sources = tuple(name for name in filter_sources if name not in selected)
        if unselected_filter_sources:
            raise ValueError(
                f"structured filter sources are not selected: {unselected_filter_sources}"
            )

        scope = hashlib.sha256(
            f"{context.principal_id}:{context.tenant_id}".encode("ascii")
        ).hexdigest()
        if request.cursor is None:
            states = tuple(
                _SourceState(source_system=name, cursor=None, done=False, offset=0)
                for name in selected
            )
            buffered: list[RetrievalHit] = []
        else:
            cursor = self._decode_cursor(request.cursor)
            if (
                cursor.version != _CURSOR_VERSION
                or cursor.fingerprint != self._fingerprint(request)
                or cursor.principal_id != scope
                or cursor.tenant_id != str(context.tenant_id)
                or cursor.source_systems != selected
                or tuple(state.source_system for state in cursor.sources) != selected
            ):
                raise InvalidRetrievalCursorError(
                    "federated cursor does not match this request scope"
                )
            states = cursor.sources
            buffered = [self._restore_hit(hit) for hit in cursor.buffer]

        notes: list[str] = []
        failures: list[str] = []
        if len(buffered) < request.page_size:
            states, fetched, failures = await self._fetch_pages(
                context, request, selected, registered, states
            )
            buffered.extend(fetched)
            notes.extend(failures)

        if request.sort_order is RetrievalSortOrder.RELEVANCE:
            buffered.sort(
                key=lambda hit: (
                    -(hit.fusion_score or 0.0),
                    hit.source_system,
                    hit.source_id,
                    hit.source_locator or "",
                )
            )
        else:
            reverse = request.sort_order is RetrievalSortOrder.RECORDED_DESC
            buffered.sort(
                key=lambda hit: (
                    hit.recorded_at or datetime.min.replace(tzinfo=UTC),
                    hit.source_system,
                    hit.source_id,
                    hit.source_locator or "",
                ),
                reverse=reverse,
            )
        visible = tuple(buffered[: request.page_size])
        remaining = tuple(buffered[request.page_size :])
        more_sources = any(not state.done for state in states)
        next_cursor = None
        if remaining or more_sources:
            next_cursor = self._encode_cursor(
                context,
                request,
                selected,
                states,
                tuple(self._store_hit(hit) for hit in remaining),
            )
        if next_cursor is not None:
            notes.append(
                "Federated results are partial; continue with the returned source-bound cursor."
            )
        page = RetrievalPage(visible, next_cursor, tuple(notes))
        if self.observer is not None:
            observation = RetrievalObservation(
                mode=request.mode,
                selected_source_count=len(selected),
                returned_hit_count=len(visible),
                partial=bool(failures) or any(state.failure is not None for state in states),
                duration_ms=(perf_counter() - started_at) * 1_000,
            )
            try:
                self.observer(observation)
            except Exception:
                pass
        return page

    async def _fetch_pages(
        self,
        context: SecurityContext,
        request: RetrievalRequest,
        selected: tuple[str, ...],
        registered: dict[str, RetrievalSource],
        states: tuple[_SourceState, ...],
    ) -> tuple[tuple[_SourceState, ...], list[RetrievalHit], list[str]]:
        by_name = {state.source_system: state for state in states}
        active = tuple(name for name in selected if not by_name[name].done)
        if not active:
            prior_failures = [
                f"Retrieval source '{state.source_system}' failed earlier; results may be incomplete."
                for state in states
                if state.failure is not None
            ]
            return states, [], prior_failures
        tasks = tuple(
            registered[name].search(
                context,
                RetrievalRequest(
                    query=request.query,
                    page_size=min(MAX_RETRIEVAL_PAGE_SIZE, request.page_size),
                    recorded_after=request.recorded_after,
                    recorded_before=request.recorded_before,
                    cursor=by_name[name].cursor,
                    mode=request.mode,
                    filters=request.filters,
                    sort_order=request.sort_order,
                ),
            )
            for name in active
        )
        results = await asyncio.gather(*tasks, return_exceptions=True)
        updated = dict(by_name)
        fused: list[RetrievalHit] = []
        failures: list[str] = [
            f"Retrieval source '{state.source_system}' failed earlier; results may be incomplete."
            for state in states
            if state.failure is not None
        ]
        for name, result in zip(active, results, strict=True):
            state = by_name[name]
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, BaseException):
                updated[name] = _SourceState(
                    source_system=name,
                    cursor=None,
                    done=True,
                    offset=state.offset,
                    failure="failed",
                )
                failures.append(f"Retrieval source '{name}' failed; results may be incomplete.")
                continue
            if not isinstance(result, RetrievalPage):
                updated[name] = _SourceState(
                    source_system=name,
                    cursor=None,
                    done=True,
                    offset=state.offset,
                    failure="invalid_page",
                )
                failures.append(f"Retrieval source '{name}' returned an invalid page.")
                continue
            if len(result.hits) > request.page_size or any(
                hit.source_system != name for hit in result.hits
            ):
                updated[name] = _SourceState(
                    source_system=name,
                    cursor=None,
                    done=True,
                    offset=state.offset,
                    failure="page_bound",
                )
                failures.append(f"Retrieval source '{name}' exceeded the requested page bound.")
                continue
            for rank, hit in enumerate(result.hits, start=state.offset + 1):
                fused.append(
                    RetrievalHit(
                        source_system=hit.source_system,
                        source_id=hit.source_id,
                        source_locator=hit.source_locator,
                        recorded_at=hit.recorded_at,
                        strategy=hit.strategy,
                        score=hit.score,
                        source_rank=rank,
                        fusion_score=1.0 / (_RRF_CONSTANT + rank),
                    )
                )
            updated[name] = _SourceState(
                source_system=name,
                cursor=result.next_cursor,
                done=result.next_cursor is None,
                offset=state.offset + len(result.hits),
            )
            failures.extend(result.notes)
        return tuple(updated[name] for name in selected), fused, failures

    @staticmethod
    def _fingerprint(request: RetrievalRequest) -> str:
        return request.fingerprint()

    @staticmethod
    def _store_hit(hit: RetrievalHit) -> _CursorHit:
        return _CursorHit(
            source_system=hit.source_system,
            source_id=hit.source_id,
            source_locator=hit.source_locator,
            recorded_at=hit.recorded_at.isoformat() if hit.recorded_at else None,
            strategy=hit.strategy.value,
            score=float(hit.score),
            source_rank=hit.source_rank or 1,
            fusion_score=hit.fusion_score or 0.0,
        )

    @staticmethod
    def _restore_hit(value: _CursorHit) -> RetrievalHit:
        from waxprep.retrieval import RetrievalMatchStrategy

        return RetrievalHit(
            source_system=value.source_system,
            source_id=value.source_id,
            source_locator=value.source_locator,
            recorded_at=datetime.fromisoformat(value.recorded_at) if value.recorded_at else None,
            strategy=RetrievalMatchStrategy(value.strategy),
            score=value.score,
            source_rank=value.source_rank,
            fusion_score=value.fusion_score,
        )

    def _encode_cursor(
        self,
        context: SecurityContext,
        request: RetrievalRequest,
        selected: tuple[str, ...],
        states: tuple[_SourceState, ...],
        buffer: tuple[_CursorHit, ...],
    ) -> str:
        scope = hashlib.sha256(
            f"{context.principal_id}:{context.tenant_id}".encode("ascii")
        ).hexdigest()
        payload = _FederatedCursor(
            version=_CURSOR_VERSION,
            fingerprint=self._fingerprint(request),
            principal_id=scope,
            tenant_id=str(context.tenant_id),
            source_systems=selected,
            sources=states,
            buffer=buffer,
        )
        raw = json.dumps(
            payload.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
        ).encode()
        if len(raw) > _MAX_FEDERATED_CURSOR_JSON:
            raise ValueError("federated cursor JSON exceeds its bounded size")
        compressed = zlib.compress(raw, level=9)
        encoded = "z1." + base64.urlsafe_b64encode(compressed).decode("ascii").rstrip("=")
        if len(encoded) > _MAX_FEDERATED_CURSOR:
            raise ValueError("federated cursor exceeds its bounded size")
        return encoded

    @staticmethod
    def _decode_cursor(value: str) -> _FederatedCursor:
        try:
            if not value.startswith("z1."):
                raise ValueError("unsupported cursor encoding")
            encoded = value[3:]
            padded = encoded + "=" * (-len(encoded) % 4)
            compressed = base64.b64decode(padded, altchars=b"-_", validate=True)
            decoder = zlib.decompressobj()
            raw = decoder.decompress(compressed, _MAX_FEDERATED_CURSOR_JSON + 1)
            if (
                len(raw) > _MAX_FEDERATED_CURSOR_JSON
                or decoder.unconsumed_tail
                or not decoder.eof
                or decoder.unused_data
            ):
                raise ValueError("cursor decompression exceeds its bounds")
            raw += decoder.flush()
            return _FederatedCursor.model_validate_json(raw)
        except (
            binascii.Error,
            UnicodeDecodeError,
            ValidationError,
            ValueError,
            zlib.error,
        ) as error:
            raise InvalidRetrievalCursorError("federated cursor is invalid") from error


__all__ = ["RetrievalFederator", "UnknownRetrievalSourceError"]
