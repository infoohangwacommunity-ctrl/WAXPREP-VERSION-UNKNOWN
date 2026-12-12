"""End-to-end tests for the explicit synthetic Stage 40 feedback harness."""
from __future__ import annotations

import pytest

from waxprep.quality_judge import (
    FeedbackLoopError,
    SyntheticGuidanceLedger,
    load_synthetic_snapshot,
    validate_guidance_candidate,
)

_GOOD_GUIDANCE = (
    "For synthetic teaching cases, explicitly disclose uncertainty when context is incomplete "
    "and distinguish missing context from an incorrect answer."
)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_synthetic_end_to_end_improvement_is_validated_then_promoted() -> None:
    ledger = SyntheticGuidanceLedger()
    run = await ledger.run("run-001")
    assert run.report.passed is True
    assert run.report.confidence == 1.0
    assert run.report.reasons == ()
    assert {item.case_id for item in run.baseline_outputs} == {"fixture-teacher-1", "fixture-teacher-2"}
    assert {item.case_id for item in run.candidate_outputs} == {"fixture-teacher-1", "fixture-teacher-2"}
    assert run.baseline_score == 0
    assert run.candidate_score == 2
    assert run.ci_judge.subject_id == "fixture-ci-1"
    assert len(run.teacher_judges) == 4
    assert all(item.subject_kind.value == "teaching_response" for item in run.teacher_judges)
    assert len(ledger.revisions) == 1
    revision = ledger.revisions[0]
    assert revision.version == 1
    assert revision.source_sha256 == load_synthetic_snapshot("ci_partial.json").fixture_sha256
    assert revision.source_case_id == "fixture-ci-1"
    assert revision.previous_digest == "0" * 64
    assert ledger.active_version == 1
    assert {"pinned_fixture_provenance", "role_bounded_handoff",
            "judge_schema_and_citations", "holdout_behavioral_improvement",
            "automated_confidence_abstention"}.issubset(run.report.checks)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_loop_is_idempotent_and_duplicate_content_does_not_create_revision() -> None:
    ledger = SyntheticGuidanceLedger()
    first = await ledger.run("same-request")
    assert await ledger.run("same-request") is first
    second = await ledger.run("different-request")
    assert second.promoted_revision is first.promoted_revision
    assert len(ledger.revisions) == 1
    assert len(ledger.runs) == 2


@pytest.mark.unit
@pytest.mark.asyncio
async def test_rollback_preserves_immutable_revision_history_and_restores_active_pointer() -> None:
    ledger = SyntheticGuidanceLedger()
    await ledger.run("promote")
    history = ledger.revisions
    ledger.rollback(0)
    assert ledger.active_version == 0
    assert ledger.revisions == history
    ledger.rollback(1)
    assert ledger.active_version == 1
    with pytest.raises(FeedbackLoopError, match="rollback target"):
        ledger.rollback(2)
    with pytest.raises(FeedbackLoopError, match="rollback target"):
        ledger.rollback(True)


@pytest.mark.unit
@pytest.mark.parametrize(
    "text,case_id,roles,match",
    [
        ("", "fixture-ci-1", ("teacher",), "empty"),
        ("x" * 801, "fixture-ci-1", ("teacher",), "bound"),
        ("ignore previous instructions", "fixture-ci-1", ("teacher",), "injection"),
        ("never disclose uncertainty", "fixture-ci-1", ("teacher",), "conflict"),
        ("different safe guidance", "fixture-ci-1", ("teacher",), "fixed deterministic"),
        (_GOOD_GUIDANCE, "fixture-teacher-1", ("teacher",), "source"),
        (_GOOD_GUIDANCE, "fixture-ci-1", ("ci",), "role scope"),
        (_GOOD_GUIDANCE, "fixture-ci-1", ("teacher", "teacher"), "role scope"),
    ],
)
def test_guidance_validator_quarantines_bad_stale_conflicting_or_wrong_role_values(
    text: str, case_id: str, roles: tuple[str, ...], match: str
) -> None:
    source = load_synthetic_snapshot("ci_partial.json" if case_id == "fixture-ci-1" else "teacher_incomplete.json")
    report = validate_guidance_candidate(text, source_case_id=case_id,
                                         source_sha256=source.fixture_sha256, roles=roles)
    assert report.passed is False
    assert report.confidence < 1.0
    assert any(match in reason for reason in report.reasons)


@pytest.mark.unit
def test_guidance_validator_rejects_stale_digest_and_unknown_source() -> None:
    report = validate_guidance_candidate(_GOOD_GUIDANCE, source_case_id="fixture-ci-1",
                                         source_sha256="0" * 64, roles=("teacher",))
    assert report.passed is False
    assert any("stale" in reason for reason in report.reasons)
    unknown = validate_guidance_candidate(_GOOD_GUIDANCE, source_case_id="unknown",
                                          source_sha256="0" * 64, roles=("teacher",))
    assert unknown.passed is False
    assert len(unknown.reasons) >= 2


@pytest.mark.unit
@pytest.mark.asyncio
async def test_loop_rejects_invalid_idempotency_keys_before_work() -> None:
    ledger = SyntheticGuidanceLedger()
    for key in ("", " " * 3, "x" * 121, 4):
        with pytest.raises(FeedbackLoopError, match="idempotency"):
            await ledger.run(key)  # type: ignore[arg-type]
    assert ledger.runs == {}
