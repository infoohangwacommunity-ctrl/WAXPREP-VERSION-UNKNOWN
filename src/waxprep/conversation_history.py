"""Provider-neutral conversation-history values and persistence contract.

The history boundary preserves text records in a private conversation. It does
not authenticate callers, interpret content, route messages, or store media.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from waxprep.security import SecurityContext

CONVERSATION_HISTORY_SOURCE_SYSTEM = "conversation_history"
DEFAULT_HISTORY_PAGE_SIZE = 50
MAX_HISTORY_PAGE_SIZE = 100


class ConversationHistoryError(Exception):
    """Base error for conversation-history operations."""


class ConversationNotFoundError(ConversationHistoryError):
    """The conversation does not exist or is not visible to this actor."""


class ConversationCompletion(StrEnum):
    """Explicit assistant output state; None means historical or not applicable."""

    COMPLETED = "completed"
    INCOMPLETE = "incomplete"


class ConversationSpeaker(StrEnum):
    """The two participants represented by the initial private text history."""

    PARTICIPANT = "participant"
    ASSISTANT = "assistant"


@dataclass(frozen=True, slots=True)
class Conversation:
    """A private conversation owned by one principal within one tenant."""

    conversation_id: UUID
    tenant_id: UUID
    owner_principal_id: UUID
    created_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.conversation_id, UUID):
            raise TypeError("conversation_id must be a UUID")
        if not isinstance(self.tenant_id, UUID):
            raise TypeError("tenant_id must be a UUID")
        if not isinstance(self.owner_principal_id, UUID):
            raise TypeError("owner_principal_id must be a UUID")
        if not isinstance(self.created_at, datetime) or self.created_at.utcoffset() is None:
            raise ValueError("created_at must be a timezone-aware datetime")


@dataclass(frozen=True, slots=True)
class ConversationListPage:
    """Bounded owner-private conversation metadata page with a keyset cursor."""

    conversations: tuple[Conversation, ...]
    next_before_created_at: datetime | None
    next_before_conversation_id: UUID | None

    def __post_init__(self) -> None:
        if not isinstance(self.conversations, tuple) or not all(
            isinstance(item, Conversation) for item in self.conversations
        ):
            raise TypeError("conversations must be a tuple of Conversation values")
        if (self.next_before_created_at is None) != (self.next_before_conversation_id is None):
            raise ValueError("conversation cursor fields must be both set or both absent")
        if (
            self.next_before_created_at is not None
            and self.next_before_created_at.utcoffset() is None
        ):
            raise ValueError("next_before_created_at must be timezone-aware")
        if self.next_before_conversation_id is not None and not isinstance(
            self.next_before_conversation_id, UUID
        ):
            raise TypeError("next_before_conversation_id must be a UUID")


@dataclass(frozen=True, slots=True)
class ConversationRecord:
    """An original text contribution in its stable per-conversation order."""

    record_id: UUID
    conversation_id: UUID
    order_number: int
    speaker: ConversationSpeaker
    content: str
    recorded_at: datetime
    completion: ConversationCompletion | None = None

    def __post_init__(self) -> None:
        if self.completion is not None and not isinstance(self.completion, ConversationCompletion):
            raise TypeError("completion must be a ConversationCompletion or None")
        if self.completion is not None and self.speaker is not ConversationSpeaker.ASSISTANT:
            raise ValueError("completion applies only to assistant records")
        if not isinstance(self.record_id, UUID):
            raise TypeError("record_id must be a UUID")
        if not isinstance(self.conversation_id, UUID):
            raise TypeError("conversation_id must be a UUID")
        if isinstance(self.order_number, bool) or not isinstance(self.order_number, int):
            raise TypeError("order_number must be an integer")
        if self.order_number < 1:
            raise ValueError("order_number must be positive")
        if not isinstance(self.speaker, ConversationSpeaker):
            raise TypeError("speaker must be a ConversationSpeaker")
        if not isinstance(self.content, str):
            raise TypeError("content must be text")
        if not isinstance(self.recorded_at, datetime) or self.recorded_at.utcoffset() is None:
            raise ValueError("recorded_at must be a timezone-aware datetime")


@dataclass(frozen=True, slots=True)
class ConversationRecordPage:
    """A bounded page in chronological order, with an optional older-page key."""

    records: tuple[ConversationRecord, ...]
    next_before_order: int | None

    def __post_init__(self) -> None:
        if not isinstance(self.records, tuple) or not all(
            isinstance(record, ConversationRecord) for record in self.records
        ):
            raise TypeError("records must be a tuple of ConversationRecord values")
        if self.next_before_order is not None:
            if isinstance(self.next_before_order, bool) or not isinstance(
                self.next_before_order, int
            ):
                raise TypeError("next_before_order must be an integer or None")
            if self.next_before_order < 1:
                raise ValueError("next_before_order must be positive")


class ConversationHistoryRepository(Protocol):
    """Persistence operations for one-owner exact conversation history."""

    async def create_conversation(self, context: SecurityContext) -> Conversation: ...

    async def list_conversations(
        self,
        context: SecurityContext,
        *,
        page_size: int = DEFAULT_HISTORY_PAGE_SIZE,
        before_created_at: datetime | None = None,
        before_conversation_id: UUID | None = None,
    ) -> ConversationListPage: ...

    async def get_record_by_id(
        self, context: SecurityContext, record_id: UUID
    ) -> ConversationRecord | None: ...

    async def append_record(
        self,
        context: SecurityContext,
        conversation_id: UUID,
        speaker: ConversationSpeaker,
        content: str,
        *,
        completion: ConversationCompletion | None = None,
    ) -> ConversationRecord: ...

    async def get_recent_records(
        self,
        context: SecurityContext,
        conversation_id: UUID,
        *,
        page_size: int = DEFAULT_HISTORY_PAGE_SIZE,
        before_order: int | None = None,
    ) -> ConversationRecordPage: ...
