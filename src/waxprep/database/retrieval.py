"""PostgreSQL full-text retrieval over source-owned conversation records."""

from __future__ import annotations

import base64
import binascii
import json
import math
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, func, or_, select

from waxprep.conversation_history import CONVERSATION_HISTORY_SOURCE_SYSTEM
from waxprep.database.conversation_schema import conversation_records
from waxprep.database.postgres import PostgresDatabase
from waxprep.retrieval import (
    InvalidRetrievalCursorError,
    RetrievalHit,
    RetrievalMatchStrategy,
    RetrievalPage,
    RetrievalRequest,
)
from waxprep.security import SecurityContext

_TEXT_SEARCH_CONFIGURATION = "simple"
_CURSOR_VERSION = 1


@dataclass(frozen=True, slots=True)
class _CursorPosition:
    """Stable rank/time/ID keyset position bound to one request."""

    score: float
    recorded_at: datetime
    record_id: UUID


class PostgresConversationRetrievalSource:
    """Search original records in place; never copies content into a search store.

    Authorization is repeated in a fresh source-owned transaction for every
    page. Ranking scores are only comparable within this source and query.
    """

    source_system = CONVERSATION_HISTORY_SOURCE_SYSTEM

    def __init__(self, database: PostgresDatabase) -> None:
        self._database = database

    async def search(self, context: SecurityContext, request: RetrievalRequest) -> RetrievalPage:
        """Find lexical candidates across all records in the trusted owner scope."""
        if not isinstance(request, RetrievalRequest):
            raise TypeError("request must be a RetrievalRequest")
        cursor = self._decode_cursor(request.cursor, request) if request.cursor else None
        vector = conversation_records.c.search_vector
        query = func.websearch_to_tsquery(_TEXT_SEARCH_CONFIGURATION, request.query)
        score = func.ts_rank_cd(vector, query, 32)
        statement = select(
            conversation_records.c.id,
            conversation_records.c.conversation_id,
            conversation_records.c.order_number,
            conversation_records.c.speaker,
            conversation_records.c.recorded_at,
            score.label("retrieval_score"),
        ).where(
            vector.op("@@")(query),
            func.numnode(query) > 0,
            conversation_records.c.tenant_id == context.tenant_id,
            conversation_records.c.owner_principal_id == context.principal_id,
        )
        if request.recorded_after is not None:
            statement = statement.where(
                conversation_records.c.recorded_at >= request.recorded_after
            )
        if request.recorded_before is not None:
            statement = statement.where(
                conversation_records.c.recorded_at <= request.recorded_before
            )
        if cursor is not None:
            statement = statement.where(
                or_(
                    score < cursor.score,
                    and_(
                        score == cursor.score,
                        conversation_records.c.recorded_at < cursor.recorded_at,
                    ),
                    and_(
                        score == cursor.score,
                        conversation_records.c.recorded_at == cursor.recorded_at,
                        conversation_records.c.id < cursor.record_id,
                    ),
                )
            )
        statement = statement.order_by(
            score.desc(),
            conversation_records.c.recorded_at.desc(),
            conversation_records.c.id.desc(),
        ).limit(request.page_size + 1)

        async with self._database.authorized_transaction(context) as session:
            result = await session.execute(statement)
            rows = result.mappings().all()

        has_more = len(rows) > request.page_size
        visible = rows[: request.page_size]
        hits = tuple(
            RetrievalHit(
                source_system=self.source_system,
                source_id=str(row["id"]),
                source_locator=(
                    f"conversation:{row['conversation_id']}:order:{row['order_number']}"
                ),
                recorded_at=row["recorded_at"],
                strategy=RetrievalMatchStrategy.LEXICAL,
                score=float(row["retrieval_score"]),
            )
            for row in visible
        )
        next_cursor = None
        if has_more and visible:
            last = visible[-1]
            next_cursor = self._encode_cursor(
                _CursorPosition(
                    score=float(last["retrieval_score"]),
                    recorded_at=last["recorded_at"],
                    record_id=last["id"],
                ),
                request,
            )
        return RetrievalPage(hits=hits, next_cursor=next_cursor)

    def _encode_cursor(self, position: _CursorPosition, request: RetrievalRequest) -> str:
        payload = {
            "version": _CURSOR_VERSION,
            "source_system": self.source_system,
            "fingerprint": request.fingerprint(),
            "score": position.score,
            "recorded_at": position.recorded_at.isoformat(),
            "record_id": str(position.record_id),
        }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    def _decode_cursor(self, value: str | None, request: RetrievalRequest) -> _CursorPosition:
        if value is None:
            raise InvalidRetrievalCursorError("retrieval cursor is missing")
        try:
            padded = value + "=" * (-len(value) % 4)
            raw = base64.b64decode(padded, altchars=b"-_", validate=True)
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict) or set(payload) != {
                "version",
                "source_system",
                "fingerprint",
                "score",
                "recorded_at",
                "record_id",
            }:
                raise ValueError("unexpected cursor fields")
            if (
                isinstance(payload["version"], bool)
                or not isinstance(payload["version"], int)
                or payload["version"] != _CURSOR_VERSION
                or payload["source_system"] != self.source_system
                or payload["fingerprint"] != request.fingerprint()
            ):
                raise ValueError("cursor does not match this search")
            score_value = payload["score"]
            if isinstance(score_value, bool) or not isinstance(score_value, (int, float)):
                raise ValueError("invalid rank")
            score = float(score_value)
            if not math.isfinite(score) or score < 0:
                raise ValueError("invalid rank")
            recorded_at = datetime.fromisoformat(payload["recorded_at"])
            if recorded_at.utcoffset() is None:
                raise ValueError("recorded time is not timezone-aware")
            record_id = UUID(payload["record_id"])
        except (ValueError, TypeError, KeyError, UnicodeDecodeError, binascii.Error) as error:
            raise InvalidRetrievalCursorError("retrieval cursor is invalid") from error
        return _CursorPosition(score, recorded_at, record_id)
