"""Source-reference verification adapters used by the Stage 35 curation boundary."""

from __future__ import annotations

from uuid import UUID

from waxprep.conversation_history import (
    CONVERSATION_HISTORY_SOURCE_SYSTEM,
    ConversationHistoryRepository,
    ConversationRecord,
    ConversationSpeaker,
)
from waxprep.notebook import NotebookSourceReference
from waxprep.security import SecurityContext


class ConversationHistoryNotebookVerifier:
    """Verify original conversation references using the source-owning repository."""

    def __init__(self, history: ConversationHistoryRepository) -> None:
        if not callable(getattr(history, "get_record_by_id", None)):
            raise TypeError("history repository must resolve source record IDs")
        self._history = history

    async def verify(self, context: SecurityContext, reference: NotebookSourceReference) -> bool:
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(reference, NotebookSourceReference):
            raise TypeError("reference must be a NotebookSourceReference")
        return await self._resolve(context, reference) is not None

    async def verify_student_statement(
        self, context: SecurityContext, reference: NotebookSourceReference, statement: str
    ) -> bool:
        if not isinstance(statement, str) or not statement.strip():
            return False
        record = await self._resolve(context, reference)
        return (
            record is not None
            and record.speaker is ConversationSpeaker.PARTICIPANT
            and statement in record.content
        )

    async def _resolve(
        self, context: SecurityContext, reference: NotebookSourceReference
    ) -> ConversationRecord | None:
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(reference, NotebookSourceReference):
            raise TypeError("reference must be a NotebookSourceReference")
        if reference.source_system != CONVERSATION_HISTORY_SOURCE_SYSTEM:
            return None
        try:
            record_id = UUID(reference.source_id)
        except ValueError:
            return None
        record = await self._history.get_record_by_id(context, record_id)
        if record is None:
            return None
        expected_locator = f"conversation:{record.conversation_id}:order:{record.order_number}"
        if reference.locator is not None and reference.locator != expected_locator:
            return None
        if (
            reference.source_recorded_at is not None
            and reference.source_recorded_at != record.recorded_at
        ):
            return None
        return record
