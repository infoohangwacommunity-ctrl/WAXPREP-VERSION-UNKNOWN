"""Registry, capability, and evidence semantics for exploration engines."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest

from scripts.exploration.contract import (
    Capability,
    EngineSpec,
    ExplorationTarget,
    RunRequest,
    RunStatus,
    RuntimeInfo,
)
from scripts.exploration.engines import (
    ATHERIS_VERSION,
    MUTMUT_VERSION,
    AtherisEngine,
    MutmutEngine,
    builtin_targets,
)
from scripts.exploration.orchestrator import ExplorationOrchestrator
from scripts.exploration.registry import ExplorationRegistry
from waxprep.ci.inventory import VerificationMethod, default_registry

pytestmark = pytest.mark.unit
REPO_ROOT = Path(__file__).resolve().parents[2]
COMMIT = "a" * 40


class FakeEngine:
    """Minimal third-party-style test engine using only the common protocol."""

    def __init__(self, name: str = "fake", *, support_tag: str = "fake-capability") -> None:
        self.spec = EngineSpec(name, support_tag, "0.1")
        self.support_tag = support_tag

    def capability(
        self,
        target: ExplorationTarget,
        runtime: RuntimeInfo,
        request: RunRequest | None = None,
    ) -> Capability:
        if self.support_tag not in target.capability_tags:
            return Capability(False, (f"requires {self.support_tag}",))
        return Capability(True)

    def command(
        self, request: RunRequest, target: ExplorationTarget, raw_report_path: Path
    ) -> list[str]:
        return ["fake-engine", str(raw_report_path)]

    def outer_timeout(self, request: RunRequest) -> int:
        return request.budget_seconds + 1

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
            return RunStatus.TIMED_OUT, {}, "timed out"
        if raw_report is None or raw_report.get("source_commit") != expected_commit:
            return RunStatus.FAILED, {}, "missing or stale report"
        if exit_code != 0 or raw_report.get("status") != "completed":
            return RunStatus.FAILED, {}, "engine reported failure"
        return RunStatus.COMPLETED, {"fake_metric": 7}, None


def runtime(
    *,
    operating_system: str = "linux",
    machine: str = "x86_64",
    python_version: str = "3.14.3",
    distributions: dict[str, str] | None = None,
    executables: frozenset[str] = frozenset({"python", "uv", "git"}),
) -> RuntimeInfo:
    return RuntimeInfo(
        python_version=python_version,
        operating_system=operating_system,
        machine=machine,
        executables=executables,
        distributions=distributions or {"atheris": ATHERIS_VERSION},
    )


def test_nested_registry_modules_get_maintenance_script_verification_methods() -> None:
    methods = default_registry().methods_for("scripts/exploration/cli.py")
    assert methods == (
        VerificationMethod.SYNTAX,
        VerificationMethod.LINT,
        VerificationMethod.TYPECHECK,
        VerificationMethod.TEST,
    )


def test_extension_engine_registers_without_changing_existing_engine_implementations() -> None:
    registry = ExplorationRegistry()
    target = ExplorationTarget("target-a", "example", frozenset({"fake-capability"}))
    plugin = FakeEngine("external-example")
    registry.register_target(target)
    registry.register_engine(plugin)

    plan = registry.plan(
        target_names=(target.name,),
        engine_names=(plugin.spec.name,),
        runtime=runtime(),
    )

    assert len(plan) == 1
    assert plan[0].capability == Capability(True)
    assert registry.engine(plugin.spec.name) is plugin


def test_registry_rejects_duplicate_names_instead_of_silently_replacing_plugins() -> None:
    registry = ExplorationRegistry()
    registry.register_engine(FakeEngine())
    with pytest.raises(ValueError, match="already registered"):
        registry.register_engine(FakeEngine())

    target = ExplorationTarget("same", "first", frozenset({"fake-capability"}))
    registry.register_target(target)
    with pytest.raises(ValueError, match="already registered"):
        registry.register_target(target)


def test_registry_preserves_unknown_target_and_engine_as_unsupported_plan_rows() -> None:
    registry = ExplorationRegistry()
    registry.register_engine(FakeEngine())
    registry.register_target(ExplorationTarget("known", "reviewed", frozenset({"fake-capability"})))

    plan = registry.plan(
        target_names=("not-reviewed", "known"),
        engine_names=("fake", "missing-engine"),
        runtime=runtime(),
    )

    assert len(plan) == 4
    assert all(not item.capability.supported or item.target == "known" for item in plan)
    assert any("unknown target" in reason for item in plan for reason in item.capability.reasons)
    assert any("unknown engine" in reason for item in plan for reason in item.capability.reasons)


def test_engine_and_target_ids_are_safe_file_component_identifiers() -> None:
    with pytest.raises(ValueError, match="lowercase identifier"):
        ExplorationTarget("../report", "untrusted", frozenset({"capability"}))
    with pytest.raises(ValueError, match="lowercase identifier"):
        EngineSpec("../engine", "plugin", "1")


def test_run_request_rejects_boolean_values_for_integer_limits(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="budget_seconds"):
        RunRequest(REPO_ROOT, tmp_path / "report.json", budget_seconds=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="seed"):
        RunRequest(REPO_ROOT, tmp_path / "report.json", seed=True)  # type: ignore[arg-type]


def test_registry_requires_nonempty_requested_matrix() -> None:
    with pytest.raises(ValueError, match="at least one"):
        ExplorationRegistry().plan(target_names=(), engine_names=("fake",), runtime=runtime())


def test_built_in_engine_target_matrix_is_explicit_and_reports_incompatibility() -> None:
    registry = ExplorationRegistry()
    for target in builtin_targets():
        registry.register_target(target)
    mutation = MutmutEngine(REPO_ROOT)
    fuzz = AtherisEngine(REPO_ROOT)
    registry.register_engine(mutation)
    registry.register_engine(fuzz)

    plan = registry.plan(
        target_names=("core-pure", "cron-parser", "contract-validation"),
        engine_names=(mutation.spec.name, fuzz.spec.name),
        runtime=runtime(),
    )
    matched = {(item.engine, item.target): item.capability.supported for item in plan}
    assert matched == {
        ("mutmut", "core-pure"): True,
        ("mutmut", "cron-parser"): False,
        ("mutmut", "contract-validation"): False,
        ("atheris-libfuzzer", "core-pure"): False,
        ("atheris-libfuzzer", "cron-parser"): True,
        ("atheris-libfuzzer", "contract-validation"): True,
    }


def test_atheris_capability_matches_runner_budget_and_parallelism_limits(tmp_path: Path) -> None:
    target = next(item for item in builtin_targets() if item.name == "cron-parser")
    engine = AtherisEngine(REPO_ROOT)
    too_long = engine.capability(
        target,
        runtime(),
        RunRequest(REPO_ROOT, tmp_path / "too-long.json", budget_seconds=121),
    )
    too_many_workers = engine.capability(
        target,
        runtime(),
        RunRequest(REPO_ROOT, tmp_path / "parallel.json", parallelism=2),
    )
    supported = engine.capability(
        target,
        runtime(),
        RunRequest(REPO_ROOT, tmp_path / "supported.json", budget_seconds=120),
    )
    assert not too_long.supported and any("120-second" in item for item in too_long.reasons)
    assert not too_many_workers.supported and any(
        "one process" in item for item in too_many_workers.reasons
    )
    assert supported.supported


def test_mutmut_capability_rejects_missing_uv_or_unsupported_host() -> None:
    target = next(item for item in builtin_targets() if item.name == "core-pure")
    engine = MutmutEngine(REPO_ROOT)
    missing_uv = engine.capability(target, runtime(executables=frozenset({"python", "git"})))
    unsupported_os = engine.capability(target, runtime(operating_system="windows"))
    assert not missing_uv.supported and any("uv" in item for item in missing_uv.reasons)
    assert not unsupported_os.supported and any(
        "forkserver" in item for item in unsupported_os.reasons
    )


def test_atheris_capability_refuses_wrong_python_platform_or_version() -> None:
    target = next(item for item in builtin_targets() if item.name == "cron-parser")
    engine = AtherisEngine(REPO_ROOT)
    wrong_version = engine.capability(target, runtime(distributions={"atheris": "9.9"}))
    wrong_python = engine.capability(target, runtime(python_version="3.13.9"))
    wrong_machine = engine.capability(target, runtime(machine="aarch64"))
    assert not wrong_version.supported and any("Atheris" in item for item in wrong_version.reasons)
    assert not wrong_python.supported and any(
        "CPython 3.14" in item for item in wrong_python.reasons
    )
    assert not wrong_machine.supported and any(
        "Linux x86_64" in item for item in wrong_machine.reasons
    )


def test_a_supported_engine_builds_argument_vectors_without_shell_interpolation(
    tmp_path: Path,
) -> None:
    mutation_target = next(item for item in builtin_targets() if item.name == "core-pure")
    fuzz_target = next(item for item in builtin_targets() if item.name == "cron-parser")
    request = RunRequest(
        REPO_ROOT, tmp_path / "report.json", budget_seconds=25, seed=123, parallelism=2
    )
    mutation = MutmutEngine(REPO_ROOT).command(request, mutation_target, tmp_path / "mut.json")
    fuzz = AtherisEngine(REPO_ROOT).command(request, fuzz_target, tmp_path / "fuzz.json")

    assert mutation[0].endswith("python") or "python" in Path(mutation[0]).name
    assert mutation[1].endswith("scripts/mutation_pilot.py")
    assert mutation[mutation.index("--tests") + 1] == "tests/unit/test_core_pure.py"
    assert mutation[mutation.index("--max-children") + 1] == "2"
    assert fuzz[1].endswith("scripts/fuzz_pilot.py")
    assert fuzz[fuzz.index("--target") + 1] == "cron-parser"
    assert fuzz[fuzz.index("--seconds") + 1] == "25"
    assert fuzz[fuzz.index("--seed") + 1] == "123"
    assert all(isinstance(arg, str) for arg in mutation + fuzz)


def test_mutmut_normalization_preserves_native_counts_and_never_accepts_unknowns() -> None:
    target = next(item for item in builtin_targets() if item.name == "core-pure")
    engine = MutmutEngine(REPO_ROOT)
    base = {
        "schema_version": 1,
        "source": {
            "commit": COMMIT,
            "target": "src/waxprep/core/pure.py",
            "tests": ["tests/unit/test_core_pure.py"],
            "target_sha256": "a" * 64,
            "checkout_clean_before_run": True,
        },
        "process_exit_code": 0,
        "tool": {"version": MUTMUT_VERSION},
        "campaign_status": "complete",
        "campaign_timed_out": False,
        "outcomes": {"killed": 28, "survived": 0, "timeout": 0, "invalid": 0, "undetermined": 0},
    }
    status, summary, error = engine.normalize(
        target=target, expected_commit=COMMIT, exit_code=0, timed_out=False, raw_report=base
    )
    assert status is RunStatus.COMPLETED and summary["killed"] == 28 and error is None
    survived = {**base, "outcomes": {**base["outcomes"], "survived": 1}}
    status, _, _ = engine.normalize(
        target=target, expected_commit=COMMIT, exit_code=0, timed_out=False, raw_report=survived
    )
    assert status is RunStatus.FINDINGS
    status, _, _ = engine.normalize(
        target=target,
        expected_commit=COMMIT,
        exit_code=0,
        timed_out=False,
        raw_report={**base, "campaign_status": "maybe"},
    )
    assert status is RunStatus.FAILED
    status, _, _ = engine.normalize(
        target=target, expected_commit="b" * 40, exit_code=0, timed_out=False, raw_report=base
    )
    assert status is RunStatus.FAILED


def test_mutmut_never_counts_invalid_or_undetermined_mutants_as_a_pass() -> None:
    target = next(item for item in builtin_targets() if item.name == "core-pure")
    engine = MutmutEngine(REPO_ROOT)
    report = {
        "schema_version": 1,
        "source": {
            "commit": COMMIT,
            "target": "src/waxprep/core/pure.py",
            "tests": ["tests/unit/test_core_pure.py"],
            "target_sha256": "a" * 64,
            "checkout_clean_before_run": True,
        },
        "process_exit_code": 0,
        "tool": {"version": MUTMUT_VERSION},
        "campaign_status": "complete",
        "outcomes": {"killed": 3, "survived": 0, "timeout": 0, "invalid": 1, "undetermined": 0},
    }
    status, _, _ = engine.normalize(
        target=target, expected_commit=COMMIT, exit_code=0, timed_out=False, raw_report=report
    )
    assert status is RunStatus.FAILED


def test_atheris_normalization_requires_run_progress_and_consistent_no_finding_status() -> None:
    target = next(item for item in builtin_targets() if item.name == "cron-parser")
    engine = AtherisEngine(REPO_ROOT)
    report = {
        "schema_version": 1,
        "source": {"commit": COMMIT, "target": "cron-parser"},
        "engine": {"name": "Atheris/libFuzzer", "version": ATHERIS_VERSION},
        "campaign_status": "completed_no_findings",
        "findings": [],
        "coverage_progress": {"total_runs_reported": 400},
    }
    status, summary, error = engine.normalize(
        target=target, expected_commit=COMMIT, exit_code=0, timed_out=False, raw_report=report
    )
    assert status is RunStatus.COMPLETED and summary["runs"] == 400 and error is None
    no_progress = {**report, "coverage_progress": {"total_runs_reported": 0}}
    status, _, _ = engine.normalize(
        target=target, expected_commit=COMMIT, exit_code=0, timed_out=False, raw_report=no_progress
    )
    assert status is RunStatus.FAILED


def test_atheris_crashes_are_findings_and_missing_artifacts_are_failure() -> None:
    target = next(item for item in builtin_targets() if item.name == "cron-parser")
    engine = AtherisEngine(REPO_ROOT)
    report = {
        "schema_version": 1,
        "source": {"commit": COMMIT, "target": "cron-parser"},
        "engine": {"version": ATHERIS_VERSION},
        "campaign_status": "findings",
        "findings": [{"name": "crash-abcd"}],
        "coverage_progress": {"total_runs_reported": 10},
    }
    status, _, _ = engine.normalize(
        target=target, expected_commit=COMMIT, exit_code=1, timed_out=False, raw_report=report
    )
    assert status is RunStatus.FINDINGS
    status, _, _ = engine.normalize(
        target=target,
        expected_commit=COMMIT,
        exit_code=1,
        timed_out=False,
        raw_report={**report, "findings": []},
    )
    assert status is RunStatus.FAILED


def test_orchestrator_records_unsupported_pairs_and_keeps_raw_engine_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import scripts.exploration.orchestrator as orchestration_module

    registry = ExplorationRegistry()
    target = ExplorationTarget("supported", "fixture", frozenset({"fake-capability"}))
    engine = FakeEngine()
    other = FakeEngine("other", support_tag="other-capability")
    registry.register_target(target)
    registry.register_engine(engine)
    registry.register_engine(other)
    monkeypatch.setattr(orchestration_module, "current_commit", lambda _: COMMIT)

    def run_fake(command: list[str], *, cwd: Path, timeout: int) -> tuple[int, bool, str]:
        report_path = Path(command[1])
        report_path.write_text(
            json.dumps({
                "schema_version": 1,
                "source_commit": COMMIT,
                "status": "completed",
                "private_engine_field": "preserved",
            }),
            encoding="utf-8",
        )
        return 0, False, "fake runner output"

    monkeypatch.setattr(orchestration_module, "_run_bounded", run_fake)
    output = tmp_path / "orchestration.json"
    orchestrator = ExplorationOrchestrator(
        repository=REPO_ROOT, registry=registry, runtime=runtime()
    )
    report = orchestrator.run(
        RunRequest(REPO_ROOT, output), targets=(target.name,), engines=("fake", "other")
    )

    assert report.status is RunStatus.PARTIAL
    assert {item.status for item in report.results} == {RunStatus.COMPLETED, RunStatus.UNSUPPORTED}
    payload = json.loads(output.read_text(encoding="utf-8"))
    supported = next(item for item in payload["results"] if item["engine"]["name"] == "fake")
    assert supported["engine_evidence"]["report"]["private_engine_field"] == "preserved"
    assert supported["engine_evidence"]["runner_output"] == "fake runner output"
    assert payload["summary"]["unsupported"] == 1
    assert payload["source_commit"] == COMMIT


def test_orchestrator_refuses_report_path_inside_checkout(tmp_path: Path) -> None:
    registry = ExplorationRegistry()
    registry.register_target(
        ExplorationTarget("supported", "fixture", frozenset({"fake-capability"}))
    )
    registry.register_engine(FakeEngine())
    orchestrator = ExplorationOrchestrator(
        repository=REPO_ROOT, registry=registry, runtime=runtime()
    )
    with pytest.raises(ValueError, match="outside the repository"):
        orchestrator.run(
            RunRequest(REPO_ROOT, REPO_ROOT / "report.json"),
            targets=("supported",),
            engines=("fake",),
        )


def test_engine_plugin_exception_is_recorded_as_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import scripts.exploration.orchestrator as orchestration_module

    class ExplodingEngine(FakeEngine):
        def normalize(
            self,
            *,
            target: ExplorationTarget,
            expected_commit: str,
            exit_code: int,
            timed_out: bool,
            raw_report: dict[str, Any] | None,
        ) -> tuple[RunStatus, dict[str, Any], str | None]:
            raise RuntimeError("adapter normalization exploded")

    registry = ExplorationRegistry()
    target = ExplorationTarget("supported", "fixture", frozenset({"fake-capability"}))
    registry.register_target(target)
    registry.register_engine(ExplodingEngine())
    monkeypatch.setattr(orchestration_module, "current_commit", lambda _: COMMIT)

    def write_native_report(
        command: list[str], *, cwd: Path, timeout: int
    ) -> tuple[int, bool, str]:
        Path(command[1]).write_text(json.dumps({"schema_version": 1}), encoding="utf-8")
        return 0, False, ""

    monkeypatch.setattr(orchestration_module, "_run_bounded", write_native_report)
    report = ExplorationOrchestrator(
        repository=REPO_ROOT, registry=registry, runtime=runtime()
    ).run(
        RunRequest(REPO_ROOT, tmp_path / "plugin-error.json"),
        targets=(target.name,),
        engines=("fake",),
    )
    assert report.status is RunStatus.FAILED
    assert report.results[0].status is RunStatus.FAILED
    assert "normalization exploded" in (report.results[0].error or "")


def test_report_mismatch_or_runner_failure_can_never_be_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import scripts.exploration.orchestrator as orchestration_module

    registry = ExplorationRegistry()
    target = ExplorationTarget("supported", "fixture", frozenset({"fake-capability"}))
    registry.register_target(target)
    registry.register_engine(FakeEngine())
    monkeypatch.setattr(orchestration_module, "current_commit", lambda _: COMMIT)
    monkeypatch.setattr(
        orchestration_module, "_run_bounded", lambda *a, **k: (0, False, "no report")
    )
    output = tmp_path / "missing.json"
    report = ExplorationOrchestrator(
        repository=REPO_ROOT, registry=registry, runtime=runtime()
    ).run(RunRequest(REPO_ROOT, output), targets=(target.name,), engines=("fake",))
    assert report.status is RunStatus.FAILED
    assert report.results[0].status is RunStatus.FAILED


def test_orchestrator_timeout_is_not_normalized_to_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import scripts.exploration.orchestrator as orchestration_module

    registry = ExplorationRegistry()
    target = ExplorationTarget("supported", "fixture", frozenset({"fake-capability"}))
    registry.register_target(target)
    registry.register_engine(FakeEngine())
    monkeypatch.setattr(orchestration_module, "current_commit", lambda _: COMMIT)
    monkeypatch.setattr(orchestration_module, "_run_bounded", lambda *a, **k: (-9, True, "killed"))
    output = tmp_path / "timeout.json"
    report = ExplorationOrchestrator(
        repository=REPO_ROOT, registry=registry, runtime=runtime()
    ).run(RunRequest(REPO_ROOT, output), targets=(target.name,), engines=("fake",))
    assert report.status is RunStatus.TIMED_OUT
    assert report.results[0].status is RunStatus.TIMED_OUT


def test_report_path_must_not_overwrite_existing_file(tmp_path: Path) -> None:
    output = tmp_path / "existing.json"
    output.write_text("keep", encoding="utf-8")
    with pytest.raises(FileExistsError, match="overwrite"):
        from scripts.exploration.orchestrator import validate_output_path

        validate_output_path(REPO_ROOT, output)


def test_mutmut_normalizer_rejects_native_target_substitution() -> None:
    target = next(item for item in builtin_targets() if item.name == "core-pure")
    report = {
        "schema_version": 1,
        "source": {"commit": COMMIT, "target": "src/waxprep/teacher/engine.py"},
        "tool": {"version": MUTMUT_VERSION},
        "campaign_status": "complete",
        "campaign_timed_out": False,
        "outcomes": {"killed": 1, "survived": 0, "timeout": 0, "invalid": 0, "undetermined": 0},
    }
    status, _, error = MutmutEngine(REPO_ROOT).normalize(
        target=target, expected_commit=COMMIT, exit_code=0, timed_out=False, raw_report=report
    )
    assert status is RunStatus.FAILED
    assert "target" in (error or "")


@pytest.mark.parametrize("mutation_target", [None, "", 7])
def test_mutmut_normalizer_fails_closed_for_invalid_target_contract(mutation_target) -> None:
    target = next(item for item in builtin_targets() if item.name == "core-pure")
    target = dataclasses.replace(target, options={"mutation_target": mutation_target})
    report = {
        "source": {"commit": COMMIT, "target": mutation_target},
        "tool": {"version": MUTMUT_VERSION},
        "campaign_status": "complete",
        "campaign_timed_out": False,
        "outcomes": {"killed": 1, "survived": 0, "timeout": 0, "invalid": 0, "undetermined": 0},
    }
    status, _, _ = MutmutEngine(REPO_ROOT).normalize(
        target=target, expected_commit=COMMIT, exit_code=0, timed_out=False, raw_report=report
    )
    assert status is RunStatus.FAILED


def test_mutmut_normalizer_rejects_forged_source_and_process():
    target = next(item for item in builtin_targets() if item.name == "core-pure")
    engine = MutmutEngine(REPO_ROOT)
    report = {
        "schema_version": 1,
        "source": {
            "commit": COMMIT,
            "target": "src/waxprep/core/pure.py",
            "tests": ["tests/unit/test_core_pure.py"],
            "target_sha256": "a" * 64,
            "checkout_clean_before_run": True,
        },
        "tool": {"version": MUTMUT_VERSION},
        "process_exit_code": 0,
        "campaign_status": "complete",
        "campaign_timed_out": False,
        "outcomes": {"killed": 1, "survived": 0, "timeout": 0, "invalid": 0, "undetermined": 0},
    }

    def status(value):
        return engine.normalize(
            target=target, expected_commit=COMMIT, exit_code=0, timed_out=False, raw_report=value
        )[0]

    assert status(report) is RunStatus.COMPLETED
    for key, value in [
        ("tests", ["tests/unit/weak.py"]),
        ("checkout_clean_before_run", False),
        ("target_sha256", "bad"),
    ]:
        assert status({**report, "source": {**report["source"], key: value}}) is RunStatus.FAILED
    for value in (None, 1, True):
        assert status({**report, "process_exit_code": value}) is RunStatus.FAILED
