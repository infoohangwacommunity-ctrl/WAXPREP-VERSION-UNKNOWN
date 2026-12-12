"""Independent investigation-quality signals and Teacher handoff regression tests."""

import json

import pytest

from tests.unit.test_stage39_teacher import RecordingModel, outcome
from waxprep.context.intelligence import InvestigationStatus
from waxprep.teacher import TeacherEngine

pytestmark = pytest.mark.unit


def clean_outcome():
    """Build a baseline without overlapping reasons for incompleteness."""
    original = outcome()
    return original.model_copy(
        update={
            "status": InvestigationStatus.COMPLETED,
            "packet": original.packet.model_copy(
                update={"omitted_evidence_ids": (), "unavailable_capabilities": ()}
            ),
            "continuation": None,
            "continuation_evidence_ids": (),
            "failures": (),
        }
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("signal", "expected"),
    [
        ("none", False),
        ("partial", True),
        ("limit", True),
        ("continuation", True),
        ("omitted", True),
        ("source-content-incomplete", True),
        ("unavailable", True),
        ("failure", True),
    ],
)
async def test_incomplete_signals_are_independent(signal, expected):
    investigation = clean_outcome()
    if signal == "partial":
        investigation = investigation.model_copy(update={"status": InvestigationStatus.PARTIAL})
    elif signal == "limit":
        investigation = investigation.model_copy(
            update={"status": InvestigationStatus.LIMIT_REACHED}
        )
    elif signal == "continuation":
        investigation = investigation.model_copy(update={"continuation": outcome().continuation})
    elif signal == "omitted":
        investigation = investigation.model_copy(
            update={
                "packet": investigation.packet.model_copy(update={"omitted_evidence_ids": ("e2",)})
            }
        )
    elif signal == "source-content-incomplete":
        investigation = investigation.model_copy(
            update={
                "packet": investigation.packet.model_copy(
                    update={"source_content_incomplete": True}
                )
            }
        )
    elif signal == "unavailable":
        investigation = investigation.model_copy(
            update={
                "packet": investigation.packet.model_copy(
                    update={"unavailable_capabilities": ("history",)}
                )
            }
        )
    elif signal == "failure":
        investigation = investigation.model_copy(update={"failures": ("source_failed",)})
    result = await TeacherEngine(RecordingModel()).teach("Explain", investigation)
    assert result.context_incomplete is expected


@pytest.mark.asyncio
async def test_handoff_retains_distinct_source_and_continuation_signals():
    model = RecordingModel()
    investigation = outcome().model_copy(update={"continuation_evidence_ids": ("e1",)})
    await TeacherEngine(model).teach("Explain", investigation)
    context = json.loads(model.requests[0].ci_context)
    assert context["searched_capabilities"] == ["notebook"]
    assert context["unavailable_capabilities"] == ["history"]
    assert context["continuation_evidence_ids"] == ["e1"]
    assert context["failures"] == ["capability_unavailable"]


@pytest.mark.asyncio
async def test_cursor_is_removed_without_losing_other_metadata_or_modifying_evidence():
    investigation = clean_outcome()
    evidence = investigation.packet.evidence[0].model_copy(
        update={"metadata": {"retrieval_cursor": "opaque-secret", "label": "kept"}}
    )
    investigation = investigation.model_copy(
        update={"packet": investigation.packet.model_copy(update={"evidence": (evidence,)})}
    )
    model = RecordingModel()
    await TeacherEngine(model).teach("Explain", investigation)
    context = json.loads(model.requests[0].ci_context)
    assert context["evidence"][0]["metadata"] == {"label": "kept"}
    assert "opaque-secret" not in model.requests[0].ci_context
    assert investigation.packet.evidence[0].metadata["retrieval_cursor"] == "opaque-secret"


@pytest.mark.asyncio
@pytest.mark.parametrize("incomplete", [False, True])
async def test_handoff_serializes_source_content_incompleteness(incomplete):
    investigation = clean_outcome()
    investigation = investigation.model_copy(
        update={
            "packet": investigation.packet.model_copy(
                update={"source_content_incomplete": incomplete}
            )
        }
    )
    model = RecordingModel()
    await TeacherEngine(model).teach("Explain", investigation)
    assert json.loads(model.requests[0].ci_context)["source_content_incomplete"] is incomplete
