"""PostgreSQL adapter for owner-private original conversation text history."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, insert, or_, select, update
from sqlalchemy.engine import RowMapping

from waxprep.conversation_history import (
    MAX_HISTORY_PAGE_SIZE,
    Conversation,
    ConversationCompletion,
    ConversationListPage,
    ConversationNotFoundError,
    ConversationRecord,
    ConversationRecordPage,
    ConversationSpeaker,
)
from waxprep.database.conversation_schema import conversation_records, conversations
from waxprep.database.postgres import PostgresDatabase
from waxprep.id import generate_id
from waxprep.security import SecurityContext


class PostgresConversationHistoryRepository:
    """Persist one-owner conversation records using scoped database transactions.

    The repository exposes append and read operations only. It does not add
    source-event deduplication, delivery retries, edits, or lifecycle policy.
    """

    def __init__(self, database: PostgresDatabase) -> None:
        self._database = database

    async def create_conversation(self, context: SecurityContext) -> Conversation:
        """Create a private conversation in the already-authorized tenant."""
        conversation_id = UUID(generate_id())
        async with self._database.authorized_transaction(context) as session:
            result = await session.execute(
                insert(conversations)
                .values(
                    id=conversation_id,
                    tenant_id=context.tenant_id,
                    owner_principal_id=context.principal_id,
                    last_record_order=0,
                )
                .returning(
                    conversations.c.id,
                    conversations.c.tenant_id,
                    conversations.c.owner_principal_id,
                    conversations.c.created_at,
                )
            )
            row = result.mappings().one()
            conversation = self._to_conversation(row)
        return conversation

    async def list_conversations(
        self,
        context: SecurityContext,
        *,
        page_size: int = 50,
        before_created_at: datetime | None = None,
        before_conversation_id: UUID | None = None,
    ) -> ConversationListPage:
        """List bounded owner-private metadata newest first; never returns message text."""
        if isinstance(page_size, bool) or not isinstance(page_size, int):
            raise TypeError("page_size must be an integer")
        if not 1 <= page_size <= MAX_HISTORY_PAGE_SIZE:
            raise ValueError(f"page_size must be between 1 and {MAX_HISTORY_PAGE_SIZE}")
        if (before_created_at is None) != (before_conversation_id is None):
            raise ValueError("conversation cursor fields must be both set or both absent")
        if before_created_at is not None:
            if not isinstance(before_created_at, datetime) or before_created_at.utcoffset() is None:
                raise ValueError("before_created_at must be timezone-aware")
            if not isinstance(before_conversation_id, UUID):
                raise TypeError("before_conversation_id must be a UUID")
        statement = select(
            conversations.c.id,
            conversations.c.tenant_id,
            conversations.c.owner_principal_id,
            conversations.c.created_at,
        ).where(
            conversations.c.tenant_id == context.tenant_id,
            conversations.c.owner_principal_id == context.principal_id,
        )
        if before_created_at is not None and before_conversation_id is not None:
            statement = statement.where(
                or_(
                    conversations.c.created_at < before_created_at,
                    and_(
                        conversations.c.created_at == before_created_at,
                        conversations.c.id < before_conversation_id,
                    ),
                )
            )
        async with self._database.authorized_transaction(context) as session:
            result = await session.execute(
                statement.order_by(
                    conversations.c.created_at.desc(), conversations.c.id.desc()
                ).limit(page_size + 1)
            )
            rows = result.mappings().all()
        has_older = len(rows) > page_size
        selected = rows[:page_size]
        values = tuple(self._to_conversation(row) for row in selected)
        cursor_time: datetime | None = None
        cursor_id: UUID | None = None
        if has_older and values:
            cursor_time = values[-1].created_at
            cursor_id = values[-1].conversation_id
        return ConversationListPage(values, cursor_time, cursor_id)

    async def get_record_by_id(
        self, context: SecurityContext, record_id: UUID
    ) -> ConversationRecord | None:
        """Resolve one original record only within its trusted owner/tenant scope."""
        if not isinstance(record_id, UUID):
            raise TypeError("record_id must be a UUID")
        statement = select(
            conversation_records.c.id,
            conversation_records.c.conversation_id,
            conversation_records.c.order_number,
            conversation_records.c.speaker,
            conversation_records.c.content,
            conversation_records.c.completion,
            conversation_records.c.recorded_at,
        ).where(
            conversation_records.c.id == record_id,
            conversation_records.c.tenant_id == context.tenant_id,
            conversation_records.c.owner_principal_id == context.principal_id,
        )
        async with self._database.authorized_transaction(context) as session:
            result = await session.execute(statement.limit(1))
            rows = result.mappings().all()
        return None if not rows else self._to_record(rows[0])

    async def append_record(
        self,
        context: SecurityContext,
        conversation_id: UUID,
        speaker: ConversationSpeaker,
        content: str,
        *,
        completion: ConversationCompletion | None = None,
    ) -> ConversationRecord:
        """Append one original text record and commit its order atomically."""
        if not isinstance(conversation_id, UUID):
            raise TypeError("conversation_id must be a UUID")
        if not isinstance(speaker, ConversationSpeaker):
            raise TypeError("speaker must be a ConversationSpeaker")
        if not isinstance(content, str):
            raise TypeError("content must be text")

        if completion is not None and not isinstance(completion, ConversationCompletion):
            raise TypeError("completion must be a ConversationCompletion or None")
        if completion is not None and speaker is not ConversationSpeaker.ASSISTANT:
            raise ValueError("completion applies only to assistant records")

        async with self._database.authorized_transaction(context) as session:
            order_number = await session.scalar(
                update(conversations)
                .where(
                    conversations.c.id == conversation_id,
                    conversations.c.tenant_id == context.tenant_id,
                    conversations.c.owner_principal_id == context.principal_id,
                )
                .values(last_record_order=conversations.c.last_record_order + 1)
                .returning(conversations.c.last_record_order)
            )
            if order_number is None:
                raise ConversationNotFoundError("conversation is unavailable")
            result = await session.execute(
                insert(conversation_records)
                .values(
                    id=UUID(generate_id()),
                    conversation_id=conversation_id,
                    tenant_id=context.tenant_id,
                    owner_principal_id=context.principal_id,
                    order_number=order_number,
                    speaker=speaker,
                    content=content,
                    completion=completion.value if completion is not None else None,
                )
                .returning(
                    conversation_records.c.id,
                    conversation_records.c.conversation_id,
                    conversation_records.c.order_number,
                    conversation_records.c.speaker,
                    conversation_records.c.content,
                    conversation_records.c.completion,
                    conversation_records.c.recorded_at,
                )
            )
            record = self._to_record(result.mappings().one())
        return record

    async def get_recent_records(
        self,
        context: SecurityContext,
        conversation_id: UUID,
        *,
        page_size: int = 50,
        before_order: int | None = None,
    ) -> ConversationRecordPage:
        """Return the latest bounded page, in chronological order.

        Supplying ``before_order`` continues toward older records. The order key
        is conversation-scoped and is not an authentication credential; each
        call still re-authorizes the supplied security context.
        """
        if not isinstance(conversation_id, UUID):
            raise TypeError("conversation_id must be a UUID")
        if isinstance(page_size, bool) or not isinstance(page_size, int):
            raise TypeError("page_size must be an integer")
        if not 1 <= page_size <= MAX_HISTORY_PAGE_SIZE:
            raise ValueError(f"page_size must be between 1 and {MAX_HISTORY_PAGE_SIZE}")
        if before_order is not None:
            if isinstance(before_order, bool) or not isinstance(before_order, int):
                raise TypeError("before_order must be an integer or None")
            if before_order < 1:
                raise ValueError("before_order must be positive")

        async with self._database.authorized_transaction(context) as session:
            statement = select(
                conversation_records.c.id,
                conversation_records.c.conversation_id,
                conversation_records.c.order_number,
                conversation_records.c.speaker,
                conversation_records.c.content,
                conversation_records.c.completion,
                conversation_records.c.recorded_at,
            ).where(
                conversation_records.c.conversation_id == conversation_id,
                conversation_records.c.tenant_id == context.tenant_id,
                conversation_records.c.owner_principal_id == context.principal_id,
            )
            if before_order is not None:
                statement = statement.where(conversation_records.c.order_number < before_order)
            result = await session.execute(
                statement.order_by(conversation_records.c.order_number.desc()).limit(page_size + 1)
            )
            rows = result.mappings().all()

        has_older_records = len(rows) > page_size
        selected_rows = rows[:page_size]
        records = tuple(self._to_record(row) for row in reversed(selected_rows))
        next_before_order = records[0].order_number if has_older_records else None
        return ConversationRecordPage(records, next_before_order)

    @staticmethod
    def _to_conversation(row: RowMapping) -> Conversation:
        return Conversation(
            conversation_id=row["id"],
            tenant_id=row["tenant_id"],
            owner_principal_id=row["owner_principal_id"],
            created_at=row["created_at"],
        )

    @staticmethod
    def _to_record(row: RowMapping) -> ConversationRecord:
        return ConversationRecord(
            record_id=row["id"],
            conversation_id=row["conversation_id"],
            order_number=row["order_number"],
            speaker=ConversationSpeaker(row["speaker"]),
            content=row["content"],
            recorded_at=row["recorded_at"],
            completion=(
                ConversationCompletion(row["completion"]) if row["completion"] is not None else None
            ),
        )
