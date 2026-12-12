"""Adapters for the already-reviewed mutmut and Atheris pilot runners."""

from __future__ import annotations

import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from waxprep.ci.exploration_policy import ENGINE_VERSIONS, TARGET_CONTRACTS

from .contract import (
    Capability,
    EngineSpec,
    ExplorationTarget,
    RunRequest,
    RunStatus,
    RuntimeInfo,
)

MUTATION_TAG = "mutation-testing"
FUZZING_TAG = "coverage-guided-fuzzing"
MUTMUT_NAME = "mutmut"
ATHERIS_NAME = "atheris-libfuzzer"
MUTMUT_VERSION = ENGINE_VERSIONS[MUTMUT_NAME]
ATHERIS_VERSION = ENGINE_VERSIONS[ATHERIS_NAME]


def _required_text(options: Mapping[str, object], name: str) -> str:
    value = options.get(name)
    if not isinstance(value, str) or not value:
        raise ValueError(f"target option {name!r} must be non-empty text")
    return value


def _required_text_list(options: Mapping[str, object], name: str) -> list[str]:
    value = options.get(name)
    if (
        not isinstance(value, list)
        or not value
        or any(not isinstance(item, str) or not item for item in value)
    ):
        raise ValueError(f"target option {name!r} must be a non-empty list of text paths")
    return value


class MutmutEngine:
    """Adapt the existing isolated mutmut runner to the common contract."""

    spec = EngineSpec(MUTMUT_NAME, MUTATION_TAG, MUTMUT_VERSION)
    _report_grace_seconds = 30

    def __init__(self, repository: Path) -> None:
        self._repository = repository.resolve()

    def capability(
        self,
        target: ExplorationTarget,
        runtime: RuntimeInfo,
        request: RunRequest | None = None,
    ) -> Capability:
        reasons: list[str] = []
        if MUTATION_TAG not in target.capability_tags:
            reasons.append(f"target does not declare {MUTATION_TAG!r}")
        if not target.options.get("mutation_target") or not target.options.get("tests"):
            reasons.append("target lacks mutmut source and focused-test options")
        if runtime.operating_system not in {"linux", "darwin"}:
            reasons.append("the isolated mutmut runner uses POSIX forkserver isolation")
        if "uv" not in runtime.executables:
            reasons.append("uv is not available on PATH")
        return Capability(not reasons, tuple(reasons))

    def command(
        self, request: RunRequest, target: ExplorationTarget, raw_report_path: Path
    ) -> list[str]:
        mutation_target = _required_text(dict(target.options), "mutation_target")
        tests = _required_text_list(dict(target.options), "tests")
        return [
            sys.executable,
            str(self._repository / "scripts/mutation_pilot.py"),
            "--target",
            mutation_target,
            "--tests",
            *tests,
            "--output",
            str(raw_report_path),
            "--timeout-seconds",
            str(request.budget_seconds),
            "--max-children",
            str(request.parallelism),
        ]

    def outer_timeout(self, request: RunRequest) -> int:
        return (
            min(request.budget_seconds, 600) + request.budget_seconds + self._report_grace_seconds
        )

    def normalize(
        self,
        *,
        target: ExplorationTarget,
        expected_commit: str,
        exit_code: int,
        timed_out: bool,
        raw_report: dict[str, Any] | None,
    ) -> tuple[RunStatus, dict[str, Any], str | None]:
        if timed_out:
            return (
                RunStatus.TIMED_OUT,
                {},
                "mutmut orchestration process exceeded its wall-clock limit",
            )
        if raw_report is None:
            return (
                RunStatus.FAILED,
                {},
                "mutmut runner did not produce a valid version-1 JSON report",
            )
        source = raw_report.get("source")
        tool = raw_report.get("tool")
        outcomes = raw_report.get("outcomes")
        if not isinstance(source, dict) or source.get("commit") != expected_commit:
            return (
                RunStatus.FAILED,
                {},
                "mutmut report is missing or mismatches the requested source commit",
            )
        mutation_target = target.options.get("mutation_target")
        if (
            not isinstance(mutation_target, str)
            or not mutation_target
            or source.get("target") != mutation_target
        ):
            return RunStatus.FAILED, {}, "mutmut report target does not match the requested target"
        if (
            source.get("tests") != target.options.get("tests")
            or source.get("checkout_clean_before_run") is not True
        ):
            return (
                RunStatus.FAILED,
                {},
                "mutmut report does not bind the focused tests or clean checkout",
            )
        if not isinstance(source.get("target_sha256"), str) or not re.fullmatch(
            r"[0-9a-f]{64}", source["target_sha256"]
        ):
            return RunStatus.FAILED, {}, "mutmut report has an invalid source digest"
        if (
            type(raw_report.get("process_exit_code")) is not int
            or raw_report["process_exit_code"] != 0
        ):
            return RunStatus.FAILED, {}, "mutmut native process did not exit successfully"
        if not isinstance(tool, dict) or tool.get("version") != MUTMUT_VERSION:
            return RunStatus.FAILED, {}, "mutmut report does not confirm the pinned tool version"
        if not isinstance(outcomes, dict):
            return RunStatus.FAILED, {}, "mutmut report is missing its outcome counts"
        categories = ("killed", "survived", "timeout", "invalid", "undetermined")
        counts: dict[str, int] = {}
        for category in categories:
            count = outcomes.get(category)
            if isinstance(count, bool) or not isinstance(count, int) or count < 0:
                return RunStatus.FAILED, {}, f"mutmut report has invalid {category!r} count"
            counts[category] = count
        if raw_report.get("campaign_timed_out") is True:
            return RunStatus.TIMED_OUT, counts, "mutmut campaign reported a timeout"
        if raw_report.get("campaign_status") != "complete" or exit_code != 0:
            return (
                RunStatus.FAILED,
                counts,
                str(raw_report.get("error") or "mutmut campaign was incomplete"),
            )
        if counts["timeout"] or counts["invalid"] or counts["undetermined"]:
            return RunStatus.FAILED, counts, "mutmut returned non-interpretable mutant outcomes"
        if counts["survived"]:
            return RunStatus.FINDINGS, counts, "one or more mutants survived and require review"
        return RunStatus.COMPLETED, counts, None


class AtherisEngine:
    """Adapt the Phase 8 bounded Atheris/libFuzzer runner to the common contract."""

    spec = EngineSpec(ATHERIS_NAME, "coverage-guided-fuzzing", ATHERIS_VERSION)
    _triage_grace_seconds = 75

    def __init__(self, repository: Path) -> None:
        self._repository = repository.resolve()

    def capability(
        self,
        target: ExplorationTarget,
        runtime: RuntimeInfo,
        request: RunRequest | None = None,
    ) -> Capability:
        reasons: list[str] = []
        if FUZZING_TAG not in target.capability_tags:
            reasons.append(f"target does not declare {FUZZING_TAG!r}")
        if not target.options.get("atheris_target"):
            reasons.append("target lacks an Atheris target identifier")
        if runtime.operating_system != "linux" or runtime.machine not in {"x86_64", "amd64"}:
            reasons.append("the reviewed Atheris sandbox currently supports Linux x86_64 only")
        if not runtime.python_version.startswith("3.14."):
            reasons.append("the reviewed Atheris pilot requires CPython 3.14")
        installed = runtime.distributions.get("atheris")
        if installed != ATHERIS_VERSION:
            reasons.append(
                f"Atheris {ATHERIS_VERSION} is required; installed version is {installed!r}"
            )
        if request is not None and request.parallelism != 1:
            reasons.append("the reviewed Atheris runner supports one process per invocation")
        if request is not None and request.budget_seconds > 120:
            reasons.append("the reviewed Atheris runner supports a maximum 120-second campaign")
        return Capability(not reasons, tuple(reasons))

    def command(
        self, request: RunRequest, target: ExplorationTarget, raw_report_path: Path
    ) -> list[str]:
        fuzz_target = _required_text(dict(target.options), "atheris_target")
        return [
            sys.executable,
            str(self._repository / "scripts/fuzz_pilot.py"),
            "--target",
            fuzz_target,
            "--seconds",
            str(request.budget_seconds),
            "--seed",
            str(request.seed),
            "--output",
            str(raw_report_path),
            "--root",
            str(request.repository.resolve()),
        ]

    def outer_timeout(self, request: RunRequest) -> int:
        # The runner performs a 10-second isolation self-test, a campaign with
        # up to 10 seconds child grace, then triage that may consume its full
        # 75-second bound. Include every phase so findings are not killed mid-triage.
        return request.budget_seconds + self._triage_grace_seconds + 20

    def normalize(
        self,
        *,
        target: ExplorationTarget,
        expected_commit: str,
        exit_code: int,
        timed_out: bool,
        raw_report: dict[str, Any] | None,
    ) -> tuple[RunStatus, dict[str, Any], str | None]:
        if timed_out:
            return (
                RunStatus.TIMED_OUT,
                {},
                "Atheris orchestration process exceeded its wall-clock limit",
            )
        if raw_report is None:
            return (
                RunStatus.FAILED,
                {},
                "Atheris runner did not produce a valid version-1 JSON report",
            )
        source = raw_report.get("source")
        engine = raw_report.get("engine")
        if not isinstance(source, dict) or source.get("commit") != expected_commit:
            return (
                RunStatus.FAILED,
                {},
                "Atheris report is missing or mismatches the requested source commit",
            )
        if source.get("target") != target.options.get("atheris_target"):
            return RunStatus.FAILED, {}, "Atheris report target does not match the requested target"
        if not isinstance(engine, dict) or engine.get("version") != ATHERIS_VERSION:
            return RunStatus.FAILED, {}, "Atheris report does not confirm the pinned engine version"
        findings = raw_report.get("findings")
        progress = raw_report.get("coverage_progress")
        if not isinstance(findings, list) or not isinstance(progress, dict):
            return RunStatus.FAILED, {}, "Atheris report is missing findings or engine progress"
        runs = progress.get("total_runs_reported")
        if isinstance(runs, bool) or not isinstance(runs, int) or runs < 0:
            return RunStatus.FAILED, {}, "Atheris report has invalid run-count evidence"
        summary = {
            "runs": runs,
            "max_edge_coverage_events": progress.get("max_edge_coverage_events", 0),
            "max_feature_count": progress.get("max_feature_count", 0),
            "finding_count": len(findings),
        }
        status = raw_report.get("campaign_status")
        if status == "findings":
            if not findings:
                return (
                    RunStatus.FAILED,
                    summary,
                    "Atheris declared findings but supplied no artifacts",
                )
            return RunStatus.FINDINGS, summary, "Atheris found crash or timeout artifacts"
        if status == "completed_no_findings":
            if exit_code != 0 or findings or runs == 0:
                return (
                    RunStatus.FAILED,
                    summary,
                    "Atheris success status conflicts with process or report evidence",
                )
            return RunStatus.COMPLETED, summary, None
        if status == "timed_out" or raw_report.get("timed_out") is True:
            return (
                RunStatus.TIMED_OUT,
                summary,
                str(raw_report.get("error") or "Atheris campaign timed out"),
            )
        return (
            RunStatus.FAILED,
            summary,
            str(raw_report.get("error") or f"Atheris campaign status {status!r} is not accepted"),
        )


def builtin_targets() -> tuple[ExplorationTarget, ...]:
    """The reviewed Phase 6/8 pilot targets, and no arbitrary application entrypoints."""
    return tuple(
        ExplorationTarget(
            name=name,
            description=contract.description,
            capability_tags=frozenset({contract.capability_tag}),
            options=dict(contract.options),
        )
        for name, contract in TARGET_CONTRACTS.items()
    )


def builtin_engines(repository: Path) -> tuple[MutmutEngine | AtherisEngine, ...]:
    """Construct the two pilot adapters at the explicit CLI composition boundary."""
    return MutmutEngine(repository), AtherisEngine(repository)
