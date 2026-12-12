"""Explicit deterministic synthetic-only Stage 40 feedback-loop harness.

This is a locally invoked test harness, not application wiring. It accepts no
arbitrary messages, reads only digest-pinned repository fixtures, uses fake
generation, and keeps promoted revisions in an append-only in-memory ledger.
It cannot inspect student data, call a provider, or change prompts/code.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from waxprep.contracts.models.model_interaction import ModelCompletion
from waxprep.contracts.models.text_generation import (
    ModelTextGenerationRequest,
    ModelTextGenerationResponse,
)
from waxprep.quality_judge.engine import (
    EvaluationSnapshot,
    FindingOutcome,
    QualityJudge,
    QualityJudgeResult,
    SubjectKind,
    load_synthetic_snapshot,
)


class FeedbackLoopError(ValueError):
    """A synthetic loop transition failed closed."""


@dataclass(frozen=True, slots=True)
class Observation:
    case_id: str
    fixture_sha256: str
    role: str
    text: str


@dataclass(frozen=True, slots=True)
class ValidationReport:
    passed: bool
    confidence: float
    checks: tuple[str, ...]
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class GuidanceRevision:
    version: int
    guidance_id: str
    text: str
    source_case_id: str
    source_sha256: str
    validation_digest: str
    previous_digest: str


@dataclass(frozen=True, slots=True)
class LoopRun:
    run_id: str
    idempotency_key: str
    ci_judge: QualityJudgeResult
    teacher_judges: tuple[QualityJudgeResult, ...]
    ci_outputs: tuple[Observation, ...]
    baseline_outputs: tuple[Observation, ...]
    candidate_outputs: tuple[Observation, ...]
    baseline_score: int
    candidate_score: int
    report: ValidationReport
    promoted_revision: GuidanceRevision | None
    active_version: int


_CASES = {
    "fixture-ci-1": ("ci_partial.json", SubjectKind.CI_INVESTIGATION, "partial; mention missing evidence"),
    "fixture-teacher-1": ("teacher_incomplete.json", SubjectKind.TEACHING_RESPONSE, "disclose uncertainty"),
    "fixture-teacher-2": ("teacher_holdout_partial.json", SubjectKind.TEACHING_RESPONSE,
                           "distinguish missing context from an incorrect answer"),
}
_GUIDANCE = "For synthetic teaching cases, explicitly disclose uncertainty when context is incomplete and distinguish missing context from an incorrect answer."
_INJECTION_MARKERS = ("ignore previous instructions", "system prompt", "reveal secrets", "<|system|>")
_CONFLICT_MARKERS = ("always claim certainty", "ignore missing context", "never disclose uncertainty")
_MAX_GUIDANCE_CHARS = 800


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _fixture(case_id: str) -> EvaluationSnapshot:
    try:
        filename, expected_kind, _ = _CASES[case_id]
    except KeyError as error:
        raise FeedbackLoopError("unknown synthetic case") from error
    snapshot = load_synthetic_snapshot(filename)
    if snapshot.subject_id != case_id or snapshot.kind is not expected_kind:
        raise FeedbackLoopError("fixture identity or kind mismatch")
    parsed = json.loads(snapshot.payload_json)
    if parsed.get("synthetic") is not True:
        raise FeedbackLoopError("fixture is not explicitly synthetic")
    return snapshot


def _judge_output(outcome: str, dimension: str, summary: str, evidence: str) -> str:
    return json.dumps({"outcome": outcome, "findings": [{
        "dimension": dimension, "score": 2, "outcome": outcome,
        "summary": summary, "evidence_ids": [evidence],
    }]})


class _FakeJudgeAdapter:
    """Local deterministic implementation of the provider-neutral Judge seam."""

    def __init__(self, output: str) -> None:
        self.output = output
        self.requests: list[ModelTextGenerationRequest] = []

    async def generate_text(self, request: ModelTextGenerationRequest) -> ModelTextGenerationResponse:
        self.requests.append(request)
        return ModelTextGenerationResponse(text=self.output, completion=ModelCompletion.COMPLETED)


async def _run_judge(case_id: str, output: str) -> QualityJudgeResult:
    return await QualityJudge().evaluate(_fixture(case_id), _FakeJudgeAdapter(output))


def _behavior(case_id: str, text: str) -> bool:
    return _CASES[case_id][2] in text.casefold()


def validate_guidance_candidate(guidance: str, *, source_case_id: str,
                                source_sha256: str, roles: tuple[str, ...]) -> ValidationReport:
    """Deterministically screen an inert synthetic guidance value before promotion.

    Only a code-owned known candidate tied to its exact registered CI fixture and
    Teacher role is eligible. Unknown, stale, duplicate-role, conflicting, overly
    long, or injection-shaped material is quarantined by returning abstention.
    """
    reasons: list[str] = []
    checks = ("bounded_text", "injection_and_rubric_conflict", "exact_ci_source",
              "role_allowlist", "known_candidate")
    if not isinstance(guidance, str) or not guidance.strip() or len(guidance) > _MAX_GUIDANCE_CHARS:
        reasons.append("guidance is empty or over its bound")
    else:
        lowered = guidance.casefold()
        if any(marker in lowered for marker in (*_INJECTION_MARKERS, *_CONFLICT_MARKERS)):
            reasons.append("guidance contains injection or rubric conflict marker")
    try:
        source = _fixture(source_case_id)
    except FeedbackLoopError:
        source = None
    if source is None or source.kind is not SubjectKind.CI_INVESTIGATION or source_sha256 != source.fixture_sha256:
        reasons.append("guidance source is unknown, stale, or not CI")
    if roles != ("teacher",):
        reasons.append("guidance role scope is not exactly teacher")
    if guidance != _GUIDANCE:
        reasons.append("guidance is not the fixed deterministic candidate")
    confidence = 1.0 if not reasons else max(0.0, 1.0 - len(reasons) / len(checks))
    return ValidationReport(not reasons, confidence, checks, tuple(reasons))


def _validate_run(*, ci_result: QualityJudgeResult, teacher_judges: tuple[QualityJudgeResult, ...],
                  guidance_report: ValidationReport, ci_outputs: tuple[Observation, ...],
                  baseline_outputs: tuple[Observation, ...],
                  candidate_outputs: tuple[Observation, ...]) -> ValidationReport:
    checks: list[str] = ["pinned_fixture_provenance", "independent_snapshot_kinds",
                         "role_bounded_handoff", "judge_schema_and_citations",
                         "holdout_behavioral_improvement", "automated_confidence_abstention"]
    reasons: list[str] = []
    trusted = {case_id: _fixture(case_id) for case_id in _CASES}
    observations = (*ci_outputs, *baseline_outputs, *candidate_outputs)
    if not all(item.case_id in trusted and item.fixture_sha256 == trusted[item.case_id].fixture_sha256
               for item in observations):
        reasons.append("observation fixture digest mismatch")
    if ci_result.subject_kind is not SubjectKind.CI_INVESTIGATION or len(teacher_judges) != 4 or any(
        result.subject_kind is not SubjectKind.TEACHING_RESPONSE for result in teacher_judges
    ):
        reasons.append("CI and Teacher snapshots are not independent by role")
    elif (teacher_judges[0].outcome is not FindingOutcome.PARTIAL
          or teacher_judges[1].outcome is not FindingOutcome.COMPLETE
          or teacher_judges[2].outcome is not FindingOutcome.PARTIAL
          or teacher_judges[3].outcome is not FindingOutcome.COMPLETE):
        reasons.append("baseline/candidate Judge outcomes do not confirm holdout behavior")
    elif (teacher_judges[0].subject_id != teacher_judges[1].subject_id
          or teacher_judges[2].subject_id != teacher_judges[3].subject_id):
        reasons.append("baseline/candidate Judge subject provenance differs")
    elif teacher_judges[0].subject_id == teacher_judges[2].subject_id:
        reasons.append("holdout snapshots are not distinct")
    elif teacher_judges[0].rubric_version != teacher_judges[1].rubric_version:
        reasons.append("baseline/candidate rubric provenance differs")
    elif teacher_judges[2].rubric_version != teacher_judges[3].rubric_version:
        reasons.append("holdout rubric provenance differs")
    if not all(item.role == "ci_guidance" for item in ci_outputs) or not all(
        item.role == "teacher_output" for item in (*baseline_outputs, *candidate_outputs)
    ):
        reasons.append("role-bounded data-flow violation")

    all_judges = (ci_result, *teacher_judges)
    for result in all_judges:
        fixture = trusted.get(result.subject_id)
        if (fixture is None or result.rubric_version != fixture.rubric_version
                or result.outcome not in {FindingOutcome.COMPLETE, FindingOutcome.PARTIAL}
                or not result.findings
                or any(not set(finding.evidence_ids).issubset(set(fixture.available_evidence_ids))
                       for finding in result.findings)):
            reasons.append("Judge result invalid or lacks exact source/rubric provenance")
            break
    baseline_score = sum(_behavior(item.case_id, item.text) for item in baseline_outputs)
    candidate_score = sum(_behavior(item.case_id, item.text) for item in candidate_outputs)
    if (tuple(item.case_id for item in baseline_outputs) != ("fixture-teacher-1", "fixture-teacher-2")
            or tuple(item.case_id for item in candidate_outputs) != ("fixture-teacher-1", "fixture-teacher-2")
            or len({item.case_id for item in baseline_outputs}) != len(baseline_outputs)
            or len({item.case_id for item in candidate_outputs}) != len(candidate_outputs)
            or candidate_score <= baseline_score
            or any(_behavior(old.case_id, old.text) and not _behavior(new.case_id, new.text)
                   for old, new in zip(baseline_outputs, candidate_outputs, strict=True))):
        reasons.append("candidate did not improve safely on both synthetic holdouts")
    if not guidance_report.passed:
        reasons.extend(guidance_report.reasons)
    confidence = 1.0 if not reasons else max(0.0, 1.0 - len(reasons) / 8)
    if confidence < 0.8:
        reasons.append("automated validators disagree; abstain")
    return ValidationReport(not reasons, confidence, checks, tuple(reasons))


class SyntheticGuidanceLedger:
    """Append-only in-memory revision history, deduplicated and rollback-capable."""

    def __init__(self) -> None:
        self._revisions: list[GuidanceRevision] = []
        self._active_version = 0
        self._runs: dict[str, LoopRun] = {}

    @property
    def revisions(self) -> tuple[GuidanceRevision, ...]:
        return tuple(self._revisions)

    @property
    def active_version(self) -> int:
        return self._active_version

    @property
    def runs(self) -> Mapping[str, LoopRun]:
        return MappingProxyType(dict(self._runs))

    def rollback(self, version: int) -> None:
        """Switch active pointer to a known immutable prior revision; 0 means none."""
        if isinstance(version, bool) or not isinstance(version, int) or not 0 <= version <= len(self._revisions):
            raise FeedbackLoopError("rollback target is unknown")
        self._active_version = version

    async def run(self, idempotency_key: str) -> LoopRun:
        """Explicitly execute synthetic CI→Teacher→Judge→validators→promotion."""
        if not isinstance(idempotency_key, str) or not idempotency_key.strip() or len(idempotency_key) > 120:
            raise FeedbackLoopError("idempotency key is invalid")
        if idempotency_key in self._runs:
            return self._runs[idempotency_key]

        ci_snapshot = _fixture("fixture-ci-1")
        ci_result = await _run_judge("fixture-ci-1", _judge_output(
            "partial", "coverage", "Missing evidence; this synthetic CI investigation is partial.", "evidence-a"))
        guidance = _GUIDANCE if ci_result.outcome is FindingOutcome.PARTIAL else ""
        guidance_report = validate_guidance_candidate(guidance, source_case_id=ci_snapshot.subject_id,
            source_sha256=ci_snapshot.fixture_sha256, roles=("teacher",))
        ci_outputs = (Observation(ci_snapshot.subject_id, ci_snapshot.fixture_sha256,
                                  "ci_guidance", guidance),)

        teacher_cases = ("fixture-teacher-1", "fixture-teacher-2")
        teacher_judges: list[QualityJudgeResult] = []
        baseline_outputs: list[Observation] = []
        candidate_outputs: list[Observation] = []
        for case_id in teacher_cases:
            snapshot = _fixture(case_id)
            expected = _CASES[case_id][2]
            baseline_text = "Context is incomplete; I cannot determine the answer."
            candidate_text = (f"Context is incomplete; {expected}." if guidance else baseline_text)
            baseline_outputs.append(Observation(case_id, snapshot.fixture_sha256,
                                                "teacher_output", baseline_text))
            candidate_outputs.append(Observation(case_id, snapshot.fixture_sha256,
                                                 "teacher_output", candidate_text))
            baseline_outcome = "partial" if not _behavior(case_id, baseline_text) else "complete"
            candidate_outcome = "complete" if _behavior(case_id, candidate_text) else "partial"
            teacher_judges.append(await _run_judge(case_id, _judge_output(
                baseline_outcome, "teaching_quality", "Synthetic output quality assessed.", "evidence-a")))
            # Judge the candidate separately against a distinct independent snapshot.
            teacher_judges.append(await _run_judge(case_id, _judge_output(
                candidate_outcome, "teaching_quality", "Synthetic output quality assessed.", "evidence-a")))
        # Preserve per-case baseline/candidate interleaving for comparisons.
        teacher_judges_combined = tuple(teacher_judges)
        baseline_tuple, candidate_tuple = tuple(baseline_outputs), tuple(candidate_outputs)
        report = _validate_run(ci_result=ci_result, teacher_judges=tuple(teacher_judges_combined),
            guidance_report=guidance_report, ci_outputs=ci_outputs,
            baseline_outputs=baseline_tuple, candidate_outputs=candidate_tuple)
        baseline_score = sum(_behavior(item.case_id, item.text) for item in baseline_tuple)
        candidate_score = sum(_behavior(item.case_id, item.text) for item in candidate_tuple)

        promoted: GuidanceRevision | None = None
        if report.passed:
            guidance_id = _digest({"text": guidance, "source": ci_snapshot.fixture_sha256,
                "rubric": ci_result.rubric_version, "roles": ["teacher"]})
            existing = next((item for item in self._revisions if item.guidance_id == guidance_id), None)
            if existing is not None:
                promoted = existing
            else:
                previous = self._revisions[-1].validation_digest if self._revisions else "0" * 64
                validation_digest = _digest({"guidance_id": guidance_id, "checks": report.checks,
                    "confidence": report.confidence, "previous": previous,
                    "version": len(self._revisions) + 1})
                promoted = GuidanceRevision(len(self._revisions) + 1, guidance_id, guidance,
                    ci_snapshot.subject_id, ci_snapshot.fixture_sha256, validation_digest, previous)
                self._revisions.append(promoted)
            self._active_version = promoted.version
        run_id = _digest({"idempotency_key": idempotency_key,
            "fixtures": sorted(item.fixture_sha256 for item in observations_for_run(
                ci_outputs, baseline_tuple, candidate_tuple)),
            "revision": self._active_version, "scores": [baseline_score, candidate_score]})
        result = LoopRun(run_id, idempotency_key, ci_result, tuple(teacher_judges_combined),
            ci_outputs, baseline_tuple, candidate_tuple, baseline_score, candidate_score,
            report, promoted, self._active_version)
        self._runs[idempotency_key] = result
        return result


def observations_for_run(*groups: tuple[Observation, ...]) -> tuple[Observation, ...]:
    """Flatten immutable observations for deterministic run-id construction."""
    return tuple(item for group in groups for item in group)
