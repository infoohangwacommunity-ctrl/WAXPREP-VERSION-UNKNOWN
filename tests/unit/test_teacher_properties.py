"""Bounded generative checks of Stage 39's actual Teacher handoff boundaries."""

import asyncio
import json
from uuid import uuid4

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from tests.unit.test_stage39_teacher import RecordingHistory, RecordingModel, outcome
from tests.unit.test_teacher_incomplete_signals import clean_outcome
from waxprep.context.intelligence import InvestigationStatus
from waxprep.security import SecurityContext
from waxprep.teacher import TeacherEngine, TeacherRequestLimitError, TutoringTurnCoordinator
from waxprep.teacher.engine import MAX_TEACHER_INPUT_CHARACTERS

pytestmark = pytest.mark.unit

# Text values may include nulls, controls, combining marks, quotes, and non-BMP
# characters, but not lone surrogates: valid Unicode is the success contract.
valid_text = st.text(alphabet=st.characters(exclude_categories=("Cs",)), max_size=30)


@given(
    message=valid_text.filter(bool),
    content=valid_text,
    metadata=st.dictionaries(valid_text, valid_text, max_size=5),
)
@example(
    message='é😀\n"\\', content="\x00😀", metadata={"retrieval_cursor": "opaque", "other": "keep"}
)
def test_teacher_round_trips_untrusted_data_without_cursor_or_source_mutation(
    message, content, metadata
):
    investigation = clean_outcome()
    evidence = investigation.packet.evidence[0].model_copy(
        update={"content": content, "metadata": metadata}
    )
    investigation = investigation.model_copy(
        update={"packet": investigation.packet.model_copy(update={"evidence": (evidence,)})}
    )
    original_metadata = dict(evidence.metadata)
    model = RecordingModel()
    asyncio.run(TeacherEngine(model).teach(message, investigation))
    request = model.requests[0]
    projected = json.loads(request.ci_context)["evidence"][0]
    assert request.student_message == message
    assert projected["content"] == content
    assert projected["metadata"] == {k: v for k, v in metadata.items() if k != "retrieval_cursor"}
    assert evidence.metadata == original_metadata


@given(
    status=st.sampled_from(list(InvestigationStatus)),
    continuation=st.booleans(),
    omitted=st.booleans(),
    unavailable=st.booleans(),
    source_incomplete=st.booleans(),
    failure=st.booleans(),
)
def test_incompleteness_is_disjunction_of_all_independent_signals(
    status, continuation, omitted, unavailable, source_incomplete, failure
):
    investigation = clean_outcome()
    packet = investigation.packet.model_copy(
        update={
            "omitted_evidence_ids": ("omitted",) if omitted else (),
            "unavailable_capabilities": ("history",) if unavailable else (),
            "source_content_incomplete": source_incomplete,
        }
    )
    investigation = investigation.model_copy(
        update={
            "status": status,
            "packet": packet,
            "continuation": outcome().continuation if continuation else None,
            "failures": ("failure",) if failure else (),
        }
    )
    result = asyncio.run(TeacherEngine(RecordingModel()).teach("question", investigation))
    expected = (
        status in (InvestigationStatus.PARTIAL, InvestigationStatus.LIMIT_REACHED)
        or continuation
        or omitted
        or unavailable
        or source_incomplete
        or failure
    )
    assert result.context_incomplete is expected


@given(prefix=valid_text, suffix=valid_text)
def test_invalid_unicode_is_rejected_before_coordinator_side_effects(prefix, suffix):
    bad = prefix + "\ud800" + suffix
    history = RecordingHistory()
    model = RecordingModel()

    class Investigator:
        async def investigate(self, request, context):
            raise AssertionError("invalid message reached investigation")

    coordinator = TutoringTurnCoordinator(Investigator(), TeacherEngine(model), history)
    with pytest.raises(TeacherRequestLimitError) as exc:
        asyncio.run(
            coordinator.respond(bad, SecurityContext(uuid4(), uuid4()), conversation_id=uuid4())
        )
    assert bad not in str(exc.value)
    assert not history.records and not model.requests


@pytest.mark.parametrize("size", [MAX_TEACHER_INPUT_CHARACTERS, MAX_TEACHER_INPUT_CHARACTERS + 1])
def test_student_character_limit_is_inclusive(size):
    model = RecordingModel()
    if size == MAX_TEACHER_INPUT_CHARACTERS:
        asyncio.run(TeacherEngine(model).teach("😀" * size, clean_outcome()))
        assert model.requests[0].student_message == "😀" * size
    else:
        with pytest.raises(TeacherRequestLimitError):
            asyncio.run(TeacherEngine(model).teach("😀" * size, clean_outcome()))
        assert not model.requests
