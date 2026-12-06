"""PostgreSQL full-text retrieval over source-owned conversation records."""

from __future__ import annotations

import base64
import binascii
import json
import math
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import and_, func, literal, or_, select

from waxprep.conversation_history import CONVERSATION_HISTORY_SOURCE_SYSTEM
from waxprep.database.conversation_schema import conversation_records
from waxprep.database.notebook_knowledge_schema import knowledge_claims, knowledge_items
from waxprep.database.notebook_schema import notebook_entries, notebook_revisions
from waxprep.database.postgres import PostgresDatabase
from waxprep.database.relationship_discovery_schema import (
    relationship_assertions,
    relationship_discoveries,
)
from waxprep.retrieval import (
    InvalidRetrievalCursorError,
    RetrievalFilter,
    RetrievalFilterOperator,
    RetrievalHit,
    RetrievalMode,
    RetrievalPage,
    RetrievalRequest,
    RetrievalSortOrder,
)
from waxprep.security import SecurityContext

_TEXT_SEARCH_CONFIGURATION = "simple"
_CURSOR_VERSION = 1


def _tsquery(request: RetrievalRequest) -> Any:
    if request.mode is RetrievalMode.EXACT:
        return func.phraseto_tsquery(_TEXT_SEARCH_CONFIGURATION, request.query)
    if request.mode is RetrievalMode.PREFIX:
        tokens = re.findall(r"[^\W_]+", request.query, flags=re.UNICODE)
        prefix_query = " & ".join(f"{token}:*" for token in tokens)
        return func.to_tsquery(_TEXT_SEARCH_CONFIGURATION, prefix_query)
    return func.websearch_to_tsquery(_TEXT_SEARCH_CONFIGURATION, request.query)


class _CursorPayload(BaseModel):
    """Strict, versioned cursor serialization envelope."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    version: int
    source_system: str
    fingerprint: str
    score: float
    recorded_at: str
    record_id: str


@dataclass(frozen=True, slots=True)
class _CursorPosition:
    """Stable rank/time/ID keyset position bound to one request."""

    score: float
    recorded_at: datetime
    record_id: UUID


def _structured_filter_expression(
    item: RetrievalFilter, source_system: str, columns: dict[str, Any]
) -> Any | None:
    namespace, field = item.field.split(".")
    if namespace != source_system:
        return None
    column = columns.get(field)
    if column is None:
        raise ValueError(f"unsupported structured filter: {item.field}")
    value: Any = item.value
    if item.operator is RetrievalFilterOperator.VALID_AT:
        if not isinstance(column, tuple) or len(column) != 2:
            raise ValueError(f"valid_at is not supported for {item.field}")
        point = datetime.fromisoformat(value)
        valid_from, valid_until = column
        return and_(
            or_(valid_from.is_(None), valid_from <= point),
            or_(valid_until.is_(None), valid_until >= point),
        )
    if isinstance(column, tuple):
        raise ValueError(f"range comparisons are not supported for {item.field}")
    if column.type.python_type is datetime:
        value = (
            tuple(datetime.fromisoformat(part) for part in value)
            if isinstance(value, tuple)
            else datetime.fromisoformat(value)
        )
    elif column.type.python_type is UUID:
        value = tuple(UUID(part) for part in value) if isinstance(value, tuple) else UUID(value)
    elif item.operator in (RetrievalFilterOperator.GTE, RetrievalFilterOperator.LTE):
        raise ValueError(f"temporal comparisons require a timestamp field: {item.field}")
    if item.operator is RetrievalFilterOperator.IN:
        return column.in_(value)
    if item.operator is RetrievalFilterOperator.GTE:
        return column >= value
    if item.operator is RetrievalFilterOperator.LTE:
        return column <= value
    return column == value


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
        text_column = conversation_records.c.search_text
        fuzzy = request.mode is RetrievalMode.FUZZY_LEXICAL
        query = _tsquery(request)
        score = (
            func.word_similarity(request.query, text_column)
            if fuzzy
            else func.ts_rank_cd(vector, query, 32)
        )
        match_clause = (
            literal(request.query).op("<%")(text_column) if fuzzy else vector.op("@@")(query)
        )
        statement = select(
            conversation_records.c.id,
            conversation_records.c.conversation_id,
            conversation_records.c.order_number,
            conversation_records.c.speaker,
            conversation_records.c.recorded_at,
            score.label("retrieval_score"),
        ).where(
            match_clause,
            (score > 0) if fuzzy else (func.numnode(query) > 0),
            conversation_records.c.tenant_id == context.tenant_id,
            conversation_records.c.owner_principal_id == context.principal_id,
        )
        for item in request.filters:
            columns = {
                "speaker": conversation_records.c.speaker,
                "conversation_id": conversation_records.c.conversation_id,
                "recorded_at": conversation_records.c.recorded_at,
            }
            criterion = _structured_filter_expression(item, self.source_system, columns)
            if criterion is not None:
                statement = statement.where(criterion)
        if request.recorded_after is not None:
            statement = statement.where(
                conversation_records.c.recorded_at >= request.recorded_after
            )
        if request.recorded_before is not None:
            statement = statement.where(
                conversation_records.c.recorded_at <= request.recorded_before
            )
        recorded = conversation_records.c.recorded_at
        identifier = conversation_records.c.id
        if cursor is not None:
            if request.sort_order is RetrievalSortOrder.RELEVANCE:
                continuation = or_(
                    score < cursor.score,
                    and_(score == cursor.score, recorded < cursor.recorded_at),
                    and_(
                        score == cursor.score,
                        recorded == cursor.recorded_at,
                        identifier < cursor.record_id,
                    ),
                )
            elif request.sort_order is RetrievalSortOrder.RECORDED_ASC:
                continuation = or_(
                    recorded > cursor.recorded_at,
                    and_(recorded == cursor.recorded_at, identifier > cursor.record_id),
                )
            else:
                continuation = or_(
                    recorded < cursor.recorded_at,
                    and_(recorded == cursor.recorded_at, identifier < cursor.record_id),
                )
            statement = statement.where(continuation)
        if request.sort_order is RetrievalSortOrder.RELEVANCE:
            ordering: tuple[Any, ...] = (score.desc(), recorded.desc(), identifier.desc())
        elif request.sort_order is RetrievalSortOrder.RECORDED_ASC:
            ordering = (recorded.asc(), identifier.asc())
        else:
            ordering = (recorded.desc(), identifier.desc())
        statement = statement.order_by(*ordering).limit(request.page_size + 1)

        async with self._database.authorized_transaction(context) as session:
            if fuzzy:
                await session.execute(
                    select(func.set_config("pg_trgm.word_similarity_threshold", "0.3", True))
                )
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
                strategy=request.mode.match_strategy,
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
            payload = _CursorPayload.model_validate_json(raw)
            if (
                payload.version != _CURSOR_VERSION
                or payload.source_system != self.source_system
                or payload.fingerprint != request.fingerprint()
            ):
                raise ValueError("cursor does not match this search")
            score = payload.score
            if not math.isfinite(score) or score < 0:
                raise ValueError("invalid rank")
            recorded_at = datetime.fromisoformat(payload.recorded_at)
            if recorded_at.utcoffset() is None:
                raise ValueError("recorded time is not timezone-aware")
            record_id = UUID(payload.record_id)
        except (
            ValueError,
            TypeError,
            UnicodeDecodeError,
            binascii.Error,
            ValidationError,
        ) as error:
            raise InvalidRetrievalCursorError("retrieval cursor is invalid") from error
        return _CursorPosition(score, recorded_at, record_id)


class PostgresLexicalTableSource(PostgresConversationRetrievalSource):
    """Lexical adapter over one source-owned table or scoped join."""

    def __init__(
        self,
        database: PostgresDatabase,
        *,
        source_system: str,
        from_clause: Any,
        id_column: Any,
        recorded_at_column: Any,
        search_vector_column: Any,
        search_text_column: Any,
        tenant_column: Any,
        owner_column: Any,
        locator_expression: Any,
        source_predicates: tuple[Any, ...] = (),
        additional_search_vector_columns: tuple[Any, ...] = (),
        additional_search_text_columns: tuple[Any, ...] = (),
        filter_columns: dict[str, Any] | None = None,
    ) -> None:
        if not source_system.strip() or len(source_system) > 128:
            raise ValueError("source_system must be non-empty and at most 128 characters")
        super().__init__(database)
        self.source_system = source_system
        self._from_clause = from_clause
        self._id_column = id_column
        self._recorded_at_column = recorded_at_column
        self._search_vector_column = search_vector_column
        self._search_text_column = search_text_column
        self._tenant_column = tenant_column
        self._owner_column = owner_column
        self._locator_expression = locator_expression
        self._source_predicates = source_predicates
        self._additional_search_vector_columns = additional_search_vector_columns
        self._additional_search_text_columns = additional_search_text_columns
        self._filter_columns = filter_columns or {}

    async def search(self, context: SecurityContext, request: RetrievalRequest) -> RetrievalPage:
        if not isinstance(context, SecurityContext) or not isinstance(request, RetrievalRequest):
            raise TypeError("trusted context and RetrievalRequest are required")
        cursor = self._decode_cursor(request.cursor, request) if request.cursor else None
        fuzzy = request.mode is RetrievalMode.FUZZY_LEXICAL
        query = _tsquery(request)
        text_columns = (self._search_text_column, *self._additional_search_text_columns)
        vector_columns = (self._search_vector_column, *self._additional_search_vector_columns)
        score_components = (
            tuple(func.word_similarity(request.query, column) for column in text_columns)
            if fuzzy
            else tuple(func.ts_rank_cd(column, query, 32) for column in vector_columns)
        )
        score = (
            score_components[0] if len(score_components) == 1 else func.greatest(*score_components)
        )
        match_components = (
            tuple(literal(request.query).op("<%")(column) for column in text_columns)
            if fuzzy
            else tuple(column.op("@@")(query) for column in vector_columns)
        )
        match_clause = match_components[0] if len(match_components) == 1 else or_(*match_components)
        statement = (
            select(
                self._id_column.label("source_id"),
                self._recorded_at_column.label("recorded_at"),
                self._locator_expression.label("source_locator"),
                score.label("retrieval_score"),
            )
            .select_from(self._from_clause)
            .where(
                match_clause,
                (score > 0) if fuzzy else (func.numnode(query) > 0),
                self._tenant_column == context.tenant_id,
                self._owner_column == context.principal_id,
                *self._source_predicates,
            )
        )
        for item in request.filters:
            criterion = _structured_filter_expression(
                item, self.source_system, self._filter_columns
            )
            if criterion is not None:
                statement = statement.where(criterion)
        if request.recorded_after is not None:
            statement = statement.where(self._recorded_at_column >= request.recorded_after)
        if request.recorded_before is not None:
            statement = statement.where(self._recorded_at_column <= request.recorded_before)
        if cursor is not None:
            if request.sort_order is RetrievalSortOrder.RELEVANCE:
                continuation = or_(
                    score < cursor.score,
                    and_(score == cursor.score, self._recorded_at_column < cursor.recorded_at),
                    and_(
                        score == cursor.score,
                        self._recorded_at_column == cursor.recorded_at,
                        self._id_column < cursor.record_id,
                    ),
                )
            elif request.sort_order is RetrievalSortOrder.RECORDED_ASC:
                continuation = or_(
                    self._recorded_at_column > cursor.recorded_at,
                    and_(
                        self._recorded_at_column == cursor.recorded_at,
                        self._id_column > cursor.record_id,
                    ),
                )
            else:
                continuation = or_(
                    self._recorded_at_column < cursor.recorded_at,
                    and_(
                        self._recorded_at_column == cursor.recorded_at,
                        self._id_column < cursor.record_id,
                    ),
                )
            statement = statement.where(continuation)
        if request.sort_order is RetrievalSortOrder.RELEVANCE:
            ordering: tuple[Any, ...] = (
                score.desc(),
                self._recorded_at_column.desc(),
                self._id_column.desc(),
            )
        elif request.sort_order is RetrievalSortOrder.RECORDED_ASC:
            ordering = (self._recorded_at_column.asc(), self._id_column.asc())
        else:
            ordering = (self._recorded_at_column.desc(), self._id_column.desc())
        statement = statement.order_by(*ordering).limit(request.page_size + 1)
        async with self._database.authorized_transaction(context) as session:
            if fuzzy:
                await session.execute(
                    select(func.set_config("pg_trgm.word_similarity_threshold", "0.3", True))
                )
            rows = (await session.execute(statement)).mappings().all()
        has_more = len(rows) > request.page_size
        visible = rows[: request.page_size]
        hits = tuple(
            RetrievalHit(
                source_system=self.source_system,
                source_id=str(row["source_id"]),
                source_locator=row["source_locator"],
                recorded_at=row["recorded_at"],
                strategy=request.mode.match_strategy,
                score=float(row["retrieval_score"]),
            )
            for row in visible
        )
        next_cursor = None
        if has_more and visible:
            last = visible[-1]
            next_cursor = self._encode_cursor(
                _CursorPosition(
                    float(last["retrieval_score"]),
                    last["recorded_at"],
                    UUID(str(last["source_id"])),
                ),
                request,
            )
        return RetrievalPage(hits, next_cursor)


def postgres_relationship_assertion_source(
    database: PostgresDatabase,
) -> PostgresLexicalTableSource:
    """Search sourced Stage 33B assertion candidates without promoting them to facts."""
    join = relationship_assertions.join(
        relationship_discoveries,
        and_(
            relationship_discoveries.c.id == relationship_assertions.c.discovery_id,
            relationship_discoveries.c.tenant_id == relationship_assertions.c.tenant_id,
            relationship_discoveries.c.owner_principal_id
            == relationship_assertions.c.owner_principal_id,
        ),
    )
    locator = func.concat(
        "source:",
        relationship_discoveries.c.source_system,
        ":",
        relationship_discoveries.c.source_id,
        ":",
        func.coalesce(relationship_discoveries.c.source_locator, ""),
    )
    return PostgresLexicalTableSource(
        database,
        source_system="relationship_discovery",
        from_clause=join,
        id_column=relationship_assertions.c.id,
        recorded_at_column=relationship_assertions.c.discovered_at,
        search_vector_column=relationship_assertions.c.search_vector,
        search_text_column=relationship_assertions.c.search_text,
        tenant_column=relationship_assertions.c.tenant_id,
        owner_column=relationship_assertions.c.owner_principal_id,
        locator_expression=locator,
        filter_columns={
            "source_system": relationship_discoveries.c.source_system,
            "source_id": relationship_discoveries.c.source_id,
        },
    )


def postgres_notebook_revision_source(database: PostgresDatabase) -> PostgresLexicalTableSource:
    """Search active Notebook revisions and preserve each immutable revision address."""
    join = notebook_revisions.join(
        notebook_entries,
        and_(
            notebook_entries.c.id == notebook_revisions.c.entry_id,
            notebook_entries.c.notebook_id == notebook_revisions.c.notebook_id,
            notebook_entries.c.tenant_id == notebook_revisions.c.tenant_id,
            notebook_entries.c.owner_principal_id == notebook_revisions.c.owner_principal_id,
        ),
    )
    locator = func.concat(
        "entry:",
        notebook_revisions.c.entry_id,
        ":revision:",
        notebook_revisions.c.revision_number,
    )
    return PostgresLexicalTableSource(
        database,
        source_system="student_notebook_revision",
        from_clause=join,
        id_column=notebook_revisions.c.id,
        recorded_at_column=notebook_revisions.c.created_at,
        search_vector_column=notebook_revisions.c.search_vector,
        search_text_column=notebook_revisions.c.search_text,
        tenant_column=notebook_revisions.c.tenant_id,
        owner_column=notebook_revisions.c.owner_principal_id,
        locator_expression=locator,
        source_predicates=(notebook_entries.c.status == "active",),
        filter_columns={
            "kind": notebook_revisions.c.kind,
            "observed_at": notebook_revisions.c.observed_at,
            "valid_at": (notebook_revisions.c.valid_from, notebook_revisions.c.valid_until),
        },
    )


def postgres_notebook_knowledge_source(database: PostgresDatabase) -> PostgresLexicalTableSource:
    """Search claim predicates and open-vocabulary endpoint labels without merging them."""
    subject_item = knowledge_items.alias("retrieval_subject_knowledge_item")
    object_item = knowledge_items.alias("retrieval_object_knowledge_item")
    join = knowledge_claims.join(
        subject_item,
        and_(
            subject_item.c.id == knowledge_claims.c.subject_item_id,
            subject_item.c.notebook_id == knowledge_claims.c.notebook_id,
            subject_item.c.tenant_id == knowledge_claims.c.tenant_id,
            subject_item.c.owner_principal_id == knowledge_claims.c.owner_principal_id,
        ),
    ).join(
        object_item,
        and_(
            object_item.c.id == knowledge_claims.c.object_item_id,
            object_item.c.notebook_id == knowledge_claims.c.notebook_id,
            object_item.c.tenant_id == knowledge_claims.c.tenant_id,
            object_item.c.owner_principal_id == knowledge_claims.c.owner_principal_id,
        ),
    )
    return PostgresLexicalTableSource(
        database,
        source_system="student_notebook_knowledge",
        from_clause=join,
        id_column=knowledge_claims.c.id,
        recorded_at_column=knowledge_claims.c.recorded_at,
        search_vector_column=knowledge_claims.c.search_vector,
        search_text_column=knowledge_claims.c.search_text,
        additional_search_vector_columns=(
            subject_item.c.search_vector,
            object_item.c.search_vector,
        ),
        additional_search_text_columns=(
            subject_item.c.search_text,
            object_item.c.search_text,
        ),
        filter_columns={
            "state": knowledge_claims.c.state,
            "stance": knowledge_claims.c.stance,
            "observed_at": knowledge_claims.c.observed_at,
            "valid_from": knowledge_claims.c.valid_from,
            "valid_until": knowledge_claims.c.valid_until,
            "valid_at": (knowledge_claims.c.valid_from, knowledge_claims.c.valid_until),
        },
        tenant_column=knowledge_claims.c.tenant_id,
        owner_column=knowledge_claims.c.owner_principal_id,
        locator_expression=func.concat("claim-revision:", knowledge_claims.c.revision),
    )
