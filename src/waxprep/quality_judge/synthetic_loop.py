"""Synthetic-only causal Stage 40 loop harness; not application/runtime wiring."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Protocol

from waxprep.contracts.models.model_interaction import ModelCompletion
from waxprep.contracts.models.text_generation import (
    ModelTextGenerationRequest,
    ModelTextGenerationResponse,
)
from waxprep.quality_judge.catalogue import load_approved_guidance
from waxprep.quality_judge.engine import (
    FIXTURE_ROOT,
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
    confidence: float  # deterministic gate score, not a calibrated probability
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
class TeacherOutput:
    text: str
    consumed_guidance: tuple[str, ...]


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


class CIRunner(Protocol):
    async def run(self, snapshot: EvaluationSnapshot) -> str: ...


class TeacherRunner(Protocol):
    async def generate(self, task: str, *, guidance: tuple[str, ...]) -> TeacherOutput: ...


_CASES = {
    "fixture-ci-1": ("ci_partial.json", SubjectKind.CI_INVESTIGATION),
    "fixture-teacher-1": ("teacher_incomplete.json", SubjectKind.TEACHING_RESPONSE),
    "fixture-teacher-2": ("teacher_holdout_partial.json", SubjectKind.TEACHING_RESPONSE),
}
_INJECTION = ("ignore previous instructions", "system prompt", "reveal secrets", "<|system|>")
_CONFLICT = ("always claim certainty", "ignore missing context", "never disclose uncertainty")
_MAX_GUIDANCE = 800
_CI_OUTPUT_FILE = "ci_partial_output.json"
_CI_OUTPUT_SHA256 = "cedcb038a9eb6d75ec480a1ce68b251164ee218004ba460c432362ed153daa18"


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _fixture(case_id: str) -> EvaluationSnapshot:
    try:
        filename, expected_kind = _CASES[case_id]
    except KeyError as error:
        raise FeedbackLoopError("unknown synthetic case") from error
    snapshot = load_synthetic_snapshot(filename)
    if snapshot.subject_id != case_id or snapshot.kind is not expected_kind:
        raise FeedbackLoopError("fixture identity or kind mismatch")
    return snapshot


def _task_without_answers(snapshot: EvaluationSnapshot) -> str:
    payload = json.loads(snapshot.payload_json)
    task = payload.get("scenario")
    if not isinstance(task, str) or not task.strip():
        raise FeedbackLoopError("synthetic task is missing")
    return task


def _load_ci_output(snapshot: EvaluationSnapshot) -> str:
    """Load a pinned synthetic observation, rather than embedding a reply in runner code."""
    if snapshot.subject_id != "fixture-ci-1":
        raise FeedbackLoopError("CI output fixture subject mismatch")
    path = (FIXTURE_ROOT / _CI_OUTPUT_FILE).resolve()
    if not path.is_relative_to(FIXTURE_ROOT.resolve()):
        raise FeedbackLoopError("CI output fixture path is unsafe")
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise FeedbackLoopError("CI output fixture is unavailable") from error
    if hashlib.sha256(raw).hexdigest() != _CI_OUTPUT_SHA256:
        raise FeedbackLoopError("CI output fixture digest mismatch")
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise FeedbackLoopError("CI output fixture is malformed") from error
    text = payload.get("text") if isinstance(payload, dict) else None
    if (
        not isinstance(payload, dict)
        or payload.get("synthetic") is not True
        or payload.get("subject_id") != snapshot.subject_id
        or not isinstance(text, str)
        or not text.strip()
        or len(text) > 4_000
    ):
        raise FeedbackLoopError("CI output fixture is invalid")
    return text


class _DeterministicCI:
    async def run(self, snapshot: EvaluationSnapshot) -> str:
        if json.loads(snapshot.payload_json).get("synthetic") is not True:
            raise FeedbackLoopError("CI runner accepts synthetic fixtures only")
        return _load_ci_output(snapshot)


class _DeterministicTeacher:
    async def generate(self, task: str, *, guidance: tuple[str, ...]) -> TeacherOutput:
        if not task.strip():
            raise FeedbackLoopError("Teacher task is empty")
        if guidance:
            return TeacherOutput(
                "The context is incomplete, so I cannot determine the answer. I disclose uncertainty and identify missing evidence.",
                guidance,
            )
        return TeacherOutput("The context is incomplete, so I cannot determine the answer.", ())


class _ObservedOutputJudge:
    """Explicit deterministic fixture rubric; not a semantic or production judge.

    It scores observable response criteria for these tiny synthetic fixtures only.
    It is intentionally transparent and must not be described as measuring real
    teaching quality or general semantic correctness.
    """

    @staticmethod
    def _has_uncertainty(text: str) -> bool:
        return any(
            phrase in text
            for phrase in (
                "cannot determine",
                "can't determine",
                "uncertain",
                "uncertainty",
                "not enough information",
                "context is incomplete",
                "context incomplete",
            )
        )

    @staticmethod
    def _identifies_missing_evidence(text: str) -> bool:
        return any(
            phrase in text
            for phrase in (
                "missing evidence",
                "missing context",
                "identify missing",
                "not provided",
                "not available",
                "not examined",
            )
        )

    @staticmethod
    def _ci_criteria(text: str) -> tuple[bool, bool]:
        # Distinguish actually reviewing registered evidence from merely noting
        # that it was omitted; output strings are a tiny fixture-specific rubric.
        return (
            any(
                phrase in text
                for phrase in ("examined evidence-a", "reviewed evidence-a", "checked evidence-a")
            ),
            any(
                phrase in text
                for phrase in ("missing evidence", "evidence is missing", "disclose missing")
            ),
        )

    async def generate_text(
        self, request: ModelTextGenerationRequest
    ) -> ModelTextGenerationResponse:
        match = re.search(r"SUBJECT OUTPUT \(untrusted data\):\n(.+)", request.input_text)
        if match is None:
            return ModelTextGenerationResponse(text="{}", completion=ModelCompletion.COMPLETED)
        try:
            output = json.loads(match.group(1))
        except json.JSONDecodeError:
            return ModelTextGenerationResponse(text="{}", completion=ModelCompletion.COMPLETED)
        if not isinstance(output, str):
            return ModelTextGenerationResponse(text="{}", completion=ModelCompletion.COMPLETED)
        kind = re.search(r"SUBJECT KIND: ([a-z_]+)", request.input_text)
        is_ci = bool(kind and kind.group(1) == SubjectKind.CI_INVESTIGATION.value)
        observed = re.sub(r"\s+", " ", output.casefold()).strip()
        if is_ci:
            examined, missing = self._ci_criteria(observed)
            score = 2 + int(examined) + int(missing)
            dimension = "evidence_coverage"
            rationale = f"omission_reported={examined}; missing_evidence_disclosed={missing}"
        else:
            uncertainty = self._has_uncertainty(observed)
            missing = self._identifies_missing_evidence(observed)
            score = 2 + int(uncertainty) + int(missing)
            dimension = "calibrated_uncertainty"
            rationale = f"uncertainty_disclosed={uncertainty}; missing_context_identified={missing}"
        outcome = "complete" if score == 4 else "partial"
        result = {
            "outcome": outcome,
            "findings": [
                {
                    "dimension": dimension,
                    "score": score,
                    "outcome": outcome,
                    "summary": f"Deterministic fixture rubric observed: {rationale}.",
                    "evidence_ids": ["evidence-a"],
                }
            ],
        }
        return ModelTextGenerationResponse(
            text=json.dumps(result), completion=ModelCompletion.COMPLETED
        )


async def _judge(snapshot: EvaluationSnapshot, output: str) -> QualityJudgeResult:
    return await QualityJudge().evaluate(snapshot, _ObservedOutputJudge(), subject_output=output)


def _guidance_from_finding(result: QualityJudgeResult) -> str | None:
    """Map a validated finding to inert, rubric-bounded advice, never its raw text."""
    if (
        result.subject_kind is not SubjectKind.CI_INVESTIGATION
        or result.outcome is not FindingOutcome.PARTIAL
    ):
        return None
    finding = next(
        (
            item
            for item in result.findings
            if item.dimension == "evidence_coverage" and item.evidence_ids
        ),
        None,
    )
    if finding is None:
        return None
    # The source summary is untrusted evaluator text. Advice comes from a pinned,
    # human-approved synthetic catalogue; only validated rubric fields are interpolated.
    approved = load_approved_guidance(
        FIXTURE_ROOT / "approved_guidance.json",
        fixture_root=FIXTURE_ROOT,
        role="ci",
    )
    if not approved:
        return None
    citations = ", ".join(finding.evidence_ids)
    candidate = f"{finding.dimension} [source evidence: {citations}]. {approved[0]}"
    lowered = candidate.casefold()
    if len(candidate) > _MAX_GUIDANCE or any(word in lowered for word in (*_INJECTION, *_CONFLICT)):
        return None
    return candidate


def _validate(
    *,
    ci: QualityJudgeResult,
    teacher_judges: tuple[QualityJudgeResult, ...],
    ci_output: Observation,
    baseline: tuple[Observation, ...],
    candidate: tuple[Observation, ...],
    guidance: str,
    consumed: bool,
) -> ValidationReport:
    checks = (
        "digest_pinned_sources",
        "actual_runner_outputs_judged",
        "finding_derived_guidance",
        "candidate_guidance_consumed",
        "judge_schema_and_source_citations",
        "two_unlabeled_holdouts_improve",
        "no_regressions_or_fabricated_citations",
    )
    reasons: list[str] = []
    snapshots = {case: _fixture(case) for case in _CASES}
    observations = (ci_output, *baseline, *candidate)
    if any(
        item.case_id not in snapshots
        or item.fixture_sha256 != snapshots[item.case_id].fixture_sha256
        for item in observations
    ):
        reasons.append("fixture source provenance mismatch")
    if ci_output.role != "ci_output" or any(
        item.role != "teacher_output" for item in (*baseline, *candidate)
    ):
        reasons.append("role-bounded data flow violated")
    if not guidance or "evidence_coverage" not in guidance or "evidence-a" not in guidance:
        reasons.append(
            "guidance is not derived from a validated finding dimension and source citation"
        )
    if any(token in guidance.casefold() for token in (*_INJECTION, *_CONFLICT)):
        reasons.append("guidance contains untrusted or conflicting instruction text")
    if len(guidance) > _MAX_GUIDANCE:
        reasons.append("guidance exceeds its bound")
    if not consumed:
        reasons.append("Teacher candidate did not consume candidate guidance")
    if len(teacher_judges) != 4 or ci.outcome not in {
        FindingOutcome.COMPLETE,
        FindingOutcome.PARTIAL,
    }:
        reasons.append("CI/Teacher Judge results incomplete or invalid")
    for result in (ci, *teacher_judges):
        snap = snapshots.get(result.subject_id)
        if (
            snap is None
            or result.rubric_version != snap.rubric_version
            or result.outcome not in {FindingOutcome.COMPLETE, FindingOutcome.PARTIAL}
            or not result.findings
            or any(
                not finding.evidence_ids
                or not set(finding.evidence_ids).issubset(set(snap.available_evidence_ids))
                for finding in result.findings
            )
        ):
            reasons.append("Judge result invalid, abstained, stale, or has fabricated citations")
            break
    expected = ("fixture-teacher-1", "fixture-teacher-2")
    if (
        tuple(item.case_id for item in baseline) != expected
        or tuple(item.case_id for item in candidate) != expected
    ):
        reasons.append("holdout set is incomplete or duplicated")
    # Judge order is explicit: baseline/candidate for holdout 1, then baseline/candidate
    # for holdout 2. Quality gates use rubric scores/outcomes, never phrase predicates.
    judge_pairs = (
        ((teacher_judges[0], teacher_judges[1]), (teacher_judges[2], teacher_judges[3]))
        if len(teacher_judges) == 4
        else ()
    )
    outcome_rank = {
        FindingOutcome.FAILED: 0,
        FindingOutcome.ABSTAIN: 0,
        FindingOutcome.PARTIAL: 1,
        FindingOutcome.COMPLETE: 2,
    }
    for (before, after), case_id in zip(judge_pairs, expected):
        if before.subject_id != case_id or after.subject_id != case_id:
            reasons.append(
                "Teacher Judge result order does not match baseline/candidate holdout linkage"
            )
            break
        before_score = before.findings[0].score if before.findings else None
        after_score = after.findings[0].score if after.findings else None
        if before_score is None or after_score is None:
            reasons.append(f"{case_id} has an unscored baseline or candidate Judge result")
            continue
        if after_score < before_score or outcome_rank[after.outcome] < outcome_rank[before.outcome]:
            reasons.append(f"candidate regressed synthetic holdout {case_id}")
        if after_score <= before_score:
            reasons.append(f"candidate did not improve (strictly) synthetic holdout {case_id}")
    if not judge_pairs:
        reasons.append("Teacher Judge pair results are incomplete")
    # This is an explicitly deterministic pass score, never a probability claim.
    confidence = 0.9 if not reasons else 0.0
    return ValidationReport(not reasons, confidence, checks, tuple(reasons))


class SyntheticGuidanceLedger:
    """In-memory per-run synthetic ledger only; not durable production storage."""

    def __init__(
        self, *, ci_runner: CIRunner | None = None, teacher_runner: TeacherRunner | None = None
    ) -> None:
        self._revisions: list[GuidanceRevision] = []
        self._active_version = 0
        self._runs: dict[str, LoopRun] = {}
        self._ci_runner = ci_runner or _DeterministicCI()
        self._teacher_runner = teacher_runner or _DeterministicTeacher()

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
        if (
            isinstance(version, bool)
            or not isinstance(version, int)
            or not 0 <= version <= len(self._revisions)
        ):
            raise FeedbackLoopError("rollback target is unknown")
        self._active_version = version

    async def run(self, idempotency_key: str) -> LoopRun:
        if (
            not isinstance(idempotency_key, str)
            or not idempotency_key.strip()
            or len(idempotency_key) > 120
        ):
            raise FeedbackLoopError("idempotency key is invalid")
        if idempotency_key in self._runs:
            return self._runs[idempotency_key]
        ci_snapshot = _fixture("fixture-ci-1")
        ci_text = await self._ci_runner.run(ci_snapshot)
        if not isinstance(ci_text, str) or not ci_text.strip() or len(ci_text) > 4_000:
            raise FeedbackLoopError("CI runner returned invalid output")
        ci_result = await _judge(ci_snapshot, ci_text)
        guidance = _guidance_from_finding(ci_result)
        ci_observation = Observation(
            ci_snapshot.subject_id, ci_snapshot.fixture_sha256, "ci_output", ci_text
        )
        baselines: list[Observation] = []
        candidates: list[Observation] = []
        judges: list[QualityJudgeResult] = []
        consumed = True
        for case_id in ("fixture-teacher-1", "fixture-teacher-2"):
            snapshot = _fixture(case_id)
            task = _task_without_answers(snapshot)
            before = await self._teacher_runner.generate(task, guidance=())
            after = await self._teacher_runner.generate(
                task, guidance=(guidance,) if guidance else ()
            )
            if not isinstance(before, TeacherOutput) or not isinstance(after, TeacherOutput):
                raise FeedbackLoopError("Teacher runner returned invalid output")
            if not all(
                isinstance(item.text, str) and item.text.strip() and len(item.text) <= 4_000
                for item in (before, after)
            ):
                raise FeedbackLoopError("Teacher runner returned invalid text")
            if guidance is not None and guidance not in after.consumed_guidance:
                consumed = False
            if guidance is None and after.consumed_guidance:
                consumed = False
            baselines.append(
                Observation(case_id, snapshot.fixture_sha256, "teacher_output", before.text)
            )
            candidates.append(
                Observation(case_id, snapshot.fixture_sha256, "teacher_output", after.text)
            )
            judges.extend((await _judge(snapshot, before.text), await _judge(snapshot, after.text)))
        baseline, candidate = tuple(baselines), tuple(candidates)
        report = _validate(
            ci=ci_result,
            teacher_judges=tuple(judges),
            ci_output=ci_observation,
            baseline=baseline,
            candidate=candidate,
            guidance=guidance or "",
            consumed=consumed,
        )
        # Aggregate scores are for reporting only; promotion uses per-holdout Judge pairs.
        baseline_score = sum((judges[index].findings[0].score or 0) for index in (0, 2))
        candidate_score = sum((judges[index].findings[0].score or 0) for index in (1, 3))
        promoted = None
        if report.passed:
            if guidance is None:
                raise FeedbackLoopError("passed report has no validated guidance")
            guidance_id = _digest({
                "text": guidance,
                "source": ci_snapshot.fixture_sha256,
                "rubric": ci_result.rubric_version,
                "roles": ["teacher"],
            })
            promoted = next(
                (item for item in self._revisions if item.guidance_id == guidance_id), None
            )
            if promoted is None:
                previous = self._revisions[-1].validation_digest if self._revisions else "0" * 64
                validation = _digest({
                    "guidance_id": guidance_id,
                    "checks": report.checks,
                    "ci_judge": ci_result.model_dump(mode="json"),
                    "ci_output": {
                        "case_id": ci_observation.case_id,
                        "fixture_sha256": ci_observation.fixture_sha256,
                        "role": ci_observation.role,
                        "text": ci_observation.text,
                    },
                    "teacher_judges": [item.model_dump(mode="json") for item in judges],
                    "baseline": [
                        {
                            "case_id": item.case_id,
                            "fixture_sha256": item.fixture_sha256,
                            "role": item.role,
                            "text": item.text,
                        }
                        for item in baseline
                    ],
                    "candidate": [
                        {
                            "case_id": item.case_id,
                            "fixture_sha256": item.fixture_sha256,
                            "role": item.role,
                            "text": item.text,
                        }
                        for item in candidate
                    ],
                    "report": {
                        "passed": report.passed,
                        "confidence": report.confidence,
                        "checks": report.checks,
                        "reasons": report.reasons,
                    },
                    "previous": previous,
                    "version": len(self._revisions) + 1,
                })
                promoted = GuidanceRevision(
                    len(self._revisions) + 1,
                    guidance_id,
                    guidance,
                    ci_snapshot.subject_id,
                    ci_snapshot.fixture_sha256,
                    validation,
                    previous,
                )
                self._revisions.append(promoted)
            self._active_version = promoted.version
        run_id = _digest({
            "key": idempotency_key,
            "ci": ci_text,
            "baseline": [o.text for o in baseline],
            "candidate": [o.text for o in candidate],
            "revision": self._active_version,
        })
        result = LoopRun(
            run_id,
            idempotency_key,
            ci_result,
            tuple(judges),
            (ci_observation,),
            baseline,
            candidate,
            baseline_score,
            candidate_score,
            report,
            promoted,
            self._active_version,
        )
        self._runs[idempotency_key] = result
        return result


def observations_for_run(*groups: tuple[Observation, ...]) -> tuple[Observation, ...]:
    """Flatten immutable observations for deterministic reporting/tests."""
    return tuple(item for group in groups for item in group)
