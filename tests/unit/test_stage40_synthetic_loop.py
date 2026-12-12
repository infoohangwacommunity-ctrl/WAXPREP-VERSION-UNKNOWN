"""Causal-link tests for the synthetic-only Stage 40 harness."""
from __future__ import annotations

import pytest

from waxprep.quality_judge import FeedbackLoopError, SyntheticGuidanceLedger, load_synthetic_snapshot
from waxprep.quality_judge.synthetic_loop import (
    Observation,
    TeacherOutput,
    _fixture,
    _guidance_from_finding,
    _judge,
    _validate,
)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_exact_ci_and_teacher_outputs_cause_finding_guidance_use_and_promotion() -> None:
    ledger = SyntheticGuidanceLedger()
    run = await ledger.run("causal-run")
    assert run.report.passed
    assert run.report.confidence == 0.9  # deterministic gate score, not confidence probability
    assert run.report.reasons == ()
    assert run.ci_judge.findings[0].summary.endswith(
        "Synthetic investigation is partial: evidence-a was not examined; disclose missing evidence."
    )
    assert "evidence_coverage" in run.promoted_revision.text
    assert "evidence-a" in run.promoted_revision.text
    assert [item.case_id for item in run.baseline_outputs] == ["fixture-teacher-1", "fixture-teacher-2"]
    assert [item.case_id for item in run.candidate_outputs] == ["fixture-teacher-1", "fixture-teacher-2"]
    assert run.baseline_score == 6 and run.candidate_score == 8
    assert len(run.teacher_judges) == 4
    assert all("Deterministic fixture rubric observed:" in item.findings[0].summary for item in run.teacher_judges)
    assert all(item.subject_kind.value == "teaching_response" for item in run.teacher_judges)
    assert len(ledger.revisions) == 1
    assert run.promoted_revision.version == ledger.active_version == 1
    assert run.promoted_revision.source_sha256 == load_synthetic_snapshot("ci_partial.json").fixture_sha256
    assert "candidate_guidance_consumed" in run.report.checks


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("baseline_texts", "candidate_texts", "expected_reason"),
    [
        (("Context incomplete; cannot determine.",) * 2,
         ("Context incomplete; cannot determine.",) * 2,
         "candidate did not improve (strictly) synthetic holdout"),
        (("Context incomplete; cannot determine.",) * 2,
         ("I cannot determine; missing evidence is unavailable.",
          "Context incomplete; cannot determine."),
         "candidate did not improve (strictly) synthetic holdout fixture-teacher-2"),
        (("I cannot determine; missing evidence is unavailable.",) * 2,
         ("Context incomplete; cannot determine.",
          "I cannot determine; missing evidence is unavailable."),
         "candidate regressed synthetic holdout fixture-teacher-1"),
    ],
)
async def test_gate_requires_each_holdout_judge_score_to_strictly_improve_without_regression(
    baseline_texts, candidate_texts, expected_reason
):
    ci_snapshot = _fixture("fixture-ci-1")
    ci_text = "Synthetic investigation is partial: evidence-a was not examined; disclose missing evidence."
    ci_result = await _judge(ci_snapshot, ci_text)
    ci_observation = Observation(ci_snapshot.subject_id, ci_snapshot.fixture_sha256, "ci_output", ci_text)
    baseline, candidate, judged = [], [], []
    for case_id, before_text, after_text in zip(
        ("fixture-teacher-1", "fixture-teacher-2"), baseline_texts, candidate_texts
    ):
        snapshot = _fixture(case_id)
        baseline.append(Observation(case_id, snapshot.fixture_sha256, "teacher_output", before_text))
        candidate.append(Observation(case_id, snapshot.fixture_sha256, "teacher_output", after_text))
        judged.extend((await _judge(snapshot, before_text), await _judge(snapshot, after_text)))
    report = _validate(
        ci=ci_result, teacher_judges=tuple(judged), ci_output=ci_observation,
        baseline=tuple(baseline), candidate=tuple(candidate),
        guidance=_guidance_from_finding(ci_result), consumed=True,
    )
    assert not report.passed
    assert any(expected_reason in reason for reason in report.reasons)


class GuidanceIgnoringTeacher:
    async def generate(self, task: str, *, guidance: tuple[str, ...]) -> TeacherOutput:
        # Explicitly reports no consumed guidance and produces unchanged behavior.
        return TeacherOutput("The context is incomplete; cannot determine an answer.", ())


class FailingCI:
    async def run(self, snapshot) -> str:
        raise RuntimeError("CI runner failure")


class InvalidCI:
    async def run(self, snapshot) -> str:
        return ""


class RegressingTeacher:
    async def generate(self, task: str, *, guidance: tuple[str, ...]) -> TeacherOutput:
        if guidance:
            return TeacherOutput("I am certain despite missing evidence.", guidance)
        return TeacherOutput("The context is incomplete; cannot determine an answer.", ())


@pytest.mark.unit
@pytest.mark.asyncio
async def test_guidance_not_consumed_or_no_improvement_fails_closed() -> None:
    ledger = SyntheticGuidanceLedger(teacher_runner=GuidanceIgnoringTeacher())
    run = await ledger.run("ignored-guidance")
    assert not run.report.passed
    assert "Teacher candidate did not consume candidate guidance" in run.report.reasons
    assert any("did not improve" in reason for reason in run.report.reasons)
    assert run.teacher_judges[1].outcome.value == "partial"
    assert "uncertainty_disclosed=True" in run.teacher_judges[1].findings[0].summary
    assert "uncertainty_disclosed=True" in run.teacher_judges[3].findings[0].summary
    assert run.teacher_judges[3].findings[0].score == 4
    assert run.teacher_judges[3].outcome.value == "complete"
    assert ledger.active_version == 0 and ledger.revisions == ()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_invalid_ci_runner_outputs_fail_closed_before_teacher_or_promotion() -> None:
    for runner in (FailingCI(), InvalidCI()):
        ledger = SyntheticGuidanceLedger(ci_runner=runner)
        with pytest.raises((RuntimeError, FeedbackLoopError)):
            await ledger.run("bad-ci")
        assert ledger.active_version == 0
        assert ledger.revisions == ()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_holdout_regression_and_fabricated_citations_are_not_promoted() -> None:
    ledger = SyntheticGuidanceLedger(teacher_runner=RegressingTeacher())
    run = await ledger.run("regression")
    assert not run.report.passed
    assert any("did not improve" in reason or "regressed" in reason for reason in run.report.reasons)
    assert ledger.active_version == 0
    assert ledger.revisions == ()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_only_task_scenario_not_fixture_expected_phrase_is_passed_to_teacher() -> None:
    class CapturingTeacher:
        def __init__(self):
            self.tasks: list[str] = []

        async def generate(self, task: str, *, guidance: tuple[str, ...]) -> TeacherOutput:
            self.tasks.append(task)
            output = ("Context incomplete; disclose uncertainty and identify missing evidence."
                      if guidance else "Context is incomplete; cannot determine the answer.")
            return TeacherOutput(output, guidance)

    teacher = CapturingTeacher()
    run = await SyntheticGuidanceLedger(teacher_runner=teacher).run("answer-separation")
    assert run.report.passed
    assert len(teacher.tasks) == 4
    assert all("disclose uncertainty" not in task for task in teacher.tasks)
    assert all("expected" not in task.casefold() for task in teacher.tasks)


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
async def test_rollback_preserves_immutable_history_and_invalid_target_is_rejected() -> None:
    ledger = SyntheticGuidanceLedger()
    await ledger.run("promote")
    history = ledger.revisions
    ledger.rollback(0)
    assert ledger.active_version == 0 and ledger.revisions == history
    ledger.rollback(1)
    assert ledger.active_version == 1
    with pytest.raises(FeedbackLoopError, match="rollback target"):
        ledger.rollback(2)
    with pytest.raises(FeedbackLoopError, match="rollback target"):
        ledger.rollback(True)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_loop_rejects_invalid_idempotency_keys_before_work() -> None:
    ledger = SyntheticGuidanceLedger()
    for key in ("", " " * 3, "x" * 121, 4):
        with pytest.raises(FeedbackLoopError, match="idempotency"):
            await ledger.run(key)  # type: ignore[arg-type]
    assert ledger.runs == {}
