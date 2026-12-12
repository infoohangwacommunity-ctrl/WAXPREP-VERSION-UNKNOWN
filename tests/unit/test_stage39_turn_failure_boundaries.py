"""Failure and real task cancellation at every Stage 39 turn await boundary.

The fake's durable ledger represents one possible external outcome, not a claim
about what an actual database, CI implementation, or model provider commits.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from waxprep.context.intelligence import ContextPacket, InvestigationOutcome, InvestigationStatus
from waxprep.contracts.models.model_interaction import ModelCompletion, ModelInteractionResponse
from waxprep.conversation_history import ConversationRecord, ConversationSpeaker
from waxprep.security import SecurityContext
from waxprep.teacher import TeacherEngine, TutoringTurnCoordinator

pytestmark = pytest.mark.unit
PHASES = ("participant", "investigate", "model", "assistant")


class BoundaryHarness:
    """Optionally perform an external effect before blocking or raising."""

    def __init__(self, boundary, effect_first, *, cancel):
        self.boundary = boundary
        self.effect_first = effect_first
        self.cancel = cancel
        self.entered = asyncio.Event()
        self.never_released = asyncio.Event()
        self.calls = []
        self.effects = []
        self.records = []
        self.error = RuntimeError("boundary failure")
        self.scope = SecurityContext(uuid4(), uuid4())
        self.conversation_id = uuid4()

    async def at(self, phase, effect):
        self.calls.append(phase)
        if phase != self.boundary:
            effect()
            return
        if self.effect_first:
            effect()
        self.entered.set()
        if self.cancel:
            await self.never_released.wait()
            raise AssertionError("test gate unexpectedly opened")
        raise self.error

    async def append_record(self, context, conversation_id, speaker, content, *, completion=None):
        assert context == self.scope
        assert conversation_id == self.conversation_id
        record = ConversationRecord(
            record_id=uuid4(),
            conversation_id=conversation_id,
            order_number=len(self.records) + 1,
            speaker=speaker,
            content=content,
            recorded_at=datetime.now(UTC),
            completion=completion,
        )

        def persist():
            self.effects.append(speaker.value)
            self.records.append(record)

        await self.at(speaker.value, persist)
        return record

    async def investigate(self, request, context):
        assert context == self.scope
        assert request.task == "question"
        assert request.conversation_id == str(self.conversation_id)
        await self.at("investigate", lambda: self.effects.append("investigate"))
        return InvestigationOutcome(
            status=InvestigationStatus.NO_RETRIEVAL,
            packet=ContextPacket(objective="question", evidence=(), rendered=""),
            operations_executed=0,
            rounds=0,
        )

    async def generate(self, request):
        assert request.student_message == "question"
        await self.at("model", lambda: self.effects.append("model"))
        return ModelInteractionResponse(text="answer", completion=ModelCompletion.COMPLETED)

    def respond(self):
        return TutoringTurnCoordinator(self, TeacherEngine(self), self).respond(
            "question", self.scope, conversation_id=self.conversation_id
        )

    def assert_stopped_at_boundary(self):
        index = PHASES.index(self.boundary)
        assert self.calls == list(PHASES[: index + 1])  # no later calls or retries
        assert self.effects == list(PHASES[: index + int(self.effect_first)])
        expected = []
        if "participant" in self.effects:
            expected.append((ConversationSpeaker.PARTICIPANT, "question"))
        if "assistant" in self.effects:
            expected.append((ConversationSpeaker.ASSISTANT, "answer"))
        assert [(record.speaker, record.content) for record in self.records] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("boundary", PHASES)
@pytest.mark.parametrize("effect_first", [False, True], ids=["before-effect", "after-effect"])
async def test_failures_stop_downstream_without_retry_or_assuming_rollback(boundary, effect_first):
    harness = BoundaryHarness(boundary, effect_first, cancel=False)
    with pytest.raises(RuntimeError) as caught:
        await harness.respond()
    assert caught.value is harness.error  # no wrapping or replacement
    harness.assert_stopped_at_boundary()


@pytest.mark.asyncio
@pytest.mark.parametrize("boundary", PHASES)
@pytest.mark.parametrize("effect_first", [False, True], ids=["before-effect", "after-effect"])
async def test_task_cancellation_stops_downstream_without_assuming_rollback(boundary, effect_first):
    harness = BoundaryHarness(boundary, effect_first, cancel=True)
    task = asyncio.create_task(harness.respond())
    try:
        # Wait deterministically until the selected dependency is actually suspended.
        await asyncio.wait_for(harness.entered.wait(), timeout=3)
        assert task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=3)
        assert task.cancelled()
        harness.assert_stopped_at_boundary()
    finally:
        if not task.done():
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        elif not task.cancelled():
            task.exception()  # retrieve any early failure from the harness
