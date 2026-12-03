"""Commit-bound, serial orchestration for registered repository exploration engines."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import tempfile
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .contract import (
    EngineResult,
    EngineSpec,
    ExplorationEngine,
    ExplorationTarget,
    OrchestrationReport,
    PlanItem,
    RunRequest,
    RunStatus,
    RuntimeInfo,
)
from .registry import ExplorationRegistry

MAX_RUNNER_OUTPUT_CHARS = 60_000


def current_commit(repository: Path) -> str:
    """Require a clean Git worktree and return its full immutable commit ID."""
    status = subprocess.run(
        ["git", "-C", str(repository), "status", "--porcelain=v1", "--untracked-files=all"],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout
    if status:
        raise ValueError("exploration orchestration requires a clean committed checkout")
    commit = subprocess.run(
        ["git", "-C", str(repository), "rev-parse", "--verify", "HEAD^{commit}"],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout.strip()
    if len(commit) not in {40, 64} or any(char not in "0123456789abcdef" for char in commit):
        raise ValueError("Git returned an invalid full commit identifier")
    return commit


def validate_output_path(repository: Path, output: Path) -> Path:
    """Resolve a report path and refuse writes inside or onto the source checkout."""
    resolved_root = repository.resolve(strict=True)
    resolved_output = output.expanduser().resolve()
    if resolved_output == resolved_root or resolved_root in resolved_output.parents:
        raise ValueError("orchestration report must be written outside the repository")
    if resolved_output.exists():
        raise FileExistsError(f"refusing to overwrite an existing report: {resolved_output}")
    return resolved_output


def _minimal_environment() -> dict[str, str]:
    """Pass executable lookup and non-secret uv caches, never credentials or app config."""
    keep = {"PATH", "TMPDIR", "LANG", "LC_ALL", "SYSTEMROOT", "WINDIR"}
    env = {key: value for key, value in os.environ.items() if key in keep}
    for key in ("UV_CACHE_DIR", "UV_PYTHON_INSTALL_DIR"):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def _bounded_text(value: str) -> str:
    if len(value) <= MAX_RUNNER_OUTPUT_CHARS:
        return value
    return value[-MAX_RUNNER_OUTPUT_CHARS:] + "\n...[earlier runner output truncated]"


def _stop_process_group(process: subprocess.Popen[bytes]) -> None:
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass
        # The leader can exit while a spawned descendant ignores SIGTERM; always
        # kill the original process group, not only a still-running leader.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()
    else:
        process.kill()
        process.wait()


def _run_bounded(command: list[str], *, cwd: Path, timeout: int) -> tuple[int, bool, str]:
    """Launch an engine through argv (never a shell), bound time, kill child group."""
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=_minimal_environment(),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=(os.name == "posix"),
        )
        try:
            exit_code = process.wait(timeout=timeout)
            timed_out = False
        except subprocess.TimeoutExpired:
            _stop_process_group(process)
            exit_code = process.returncode if process.returncode is not None else -signal.SIGKILL
            timed_out = True
        log.seek(0, os.SEEK_END)
        size = log.tell()
        log.seek(max(0, size - MAX_RUNNER_OUTPUT_CHARS))
        output = log.read().decode("utf-8", errors="replace")
        if size > MAX_RUNNER_OUTPUT_CHARS:
            output = "...[earlier runner output truncated]\n" + output
        return exit_code, timed_out, output


def _read_runner_report(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except OSError, json.JSONDecodeError:
        return None
    version = value.get("schema_version") if isinstance(value, dict) else None
    return value if isinstance(value, dict) and type(version) is int and version == 1 else None


def _overall_status(results: tuple[EngineResult, ...]) -> RunStatus:
    if any(result.status is RunStatus.FAILED for result in results):
        return RunStatus.FAILED
    if any(result.status is RunStatus.TIMED_OUT for result in results):
        return RunStatus.TIMED_OUT
    if any(result.status is RunStatus.FINDINGS for result in results):
        return RunStatus.FINDINGS
    if results and all(result.status is RunStatus.UNSUPPORTED for result in results):
        return RunStatus.UNSUPPORTED
    if any(result.status is RunStatus.UNSUPPORTED for result in results):
        return RunStatus.PARTIAL
    return RunStatus.COMPLETED


class ExplorationOrchestrator:
    """Plan and invoke the engines registered at one explicit composition point."""

    def __init__(
        self,
        *,
        repository: Path,
        registry: ExplorationRegistry,
        runtime: RuntimeInfo | None = None,
    ) -> None:
        self._repository = repository.resolve(strict=True)
        self._registry = registry
        self._runtime = runtime or RuntimeInfo.detect()

    @property
    def runtime(self) -> RuntimeInfo:
        return self._runtime

    def plan(
        self,
        *,
        targets: tuple[str, ...],
        engines: tuple[str, ...],
        request: RunRequest | None = None,
    ) -> tuple[PlanItem, ...]:
        return self._registry.plan(
            target_names=targets,
            engine_names=engines,
            runtime=self._runtime,
            request=request,
        )

    def run(
        self, request: RunRequest, *, targets: tuple[str, ...], engines: tuple[str, ...]
    ) -> OrchestrationReport:
        """Execute every supported pair and record unsupported pairs explicitly."""
        if request.repository.resolve(strict=True) != self._repository:
            raise ValueError(
                "request repository differs from the orchestrator's selected repository"
            )
        output = validate_output_path(self._repository, request.output)
        if not targets or not engines:
            raise ValueError("a run requires at least one target and one engine")
        started = datetime.now(UTC).isoformat()
        commit = current_commit(self._repository)
        output.parent.mkdir(parents=True, exist_ok=True)
        plan = self.plan(targets=targets, engines=engines, request=request)
        results: list[EngineResult] = []
        run_nonce = uuid.uuid4().hex[:12]
        for item in plan:
            engine = self._registry.engine(item.engine)
            target = self._registry.target(item.target)
            if engine is None or target is None:
                spec = (
                    engine.spec
                    if engine is not None
                    else EngineSpec(item.engine, "unknown", "unknown")
                )
                results.append(
                    EngineResult.unsupported(
                        run_id=f"exploration-{run_nonce}-{len(results):03d}",
                        engine=spec,
                        target=item.target,
                        source_commit=commit,
                        budget_seconds=request.budget_seconds,
                        capability=item.capability,
                    )
                )
                continue
            if not item.capability.supported:
                results.append(
                    EngineResult.unsupported(
                        run_id=f"exploration-{run_nonce}-{len(results):03d}",
                        engine=engine.spec,
                        target=target.name,
                        source_commit=commit,
                        budget_seconds=request.budget_seconds,
                        capability=item.capability,
                    )
                )
                continue
            results.append(
                self._run_one(
                    engine=engine,
                    target=target,
                    request=request,
                    expected_commit=commit,
                    raw_report_path=output.with_name(
                        f"{output.stem}.{len(results):03d}.{engine.spec.name}.{target.name}.raw.json"
                    ),
                    sequence=len(results),
                    run_nonce=run_nonce,
                )
            )
        finished = datetime.now(UTC).isoformat()
        result_tuple = tuple(results)
        report = OrchestrationReport(
            schema_version=1,
            run_id=f"waxprep-exploration-{commit[:12]}-{run_nonce}",
            source_commit=commit,
            started_at=started,
            finished_at=finished,
            targets=tuple(sorted(set(targets))),
            engines=tuple(sorted(set(engines))),
            plan=plan,
            results=result_tuple,
            status=_overall_status(result_tuple),
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_name(output.name + ".tmp")
        temporary.write_text(
            json.dumps(report.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        temporary.replace(output)
        return report

    def _run_one(
        self,
        *,
        engine: ExplorationEngine,
        target: ExplorationTarget,
        request: RunRequest,
        expected_commit: str,
        raw_report_path: Path,
        sequence: int,
        run_nonce: str,
    ) -> EngineResult:
        run_id = f"exploration-{run_nonce}-{sequence:03d}"
        start_clock = time.monotonic()
        started = datetime.now(UTC).isoformat()
        error: str | None = None
        exit_code: int | None = None
        timed_out = False
        runner_output = ""
        raw_report: dict[str, Any] | None = None
        try:
            if raw_report_path.exists():
                raise FileExistsError(f"refusing to overwrite engine report: {raw_report_path}")
            command = engine.command(request, target, raw_report_path)
            timeout = engine.outer_timeout(request)
            if (
                isinstance(timeout, bool)
                or not isinstance(timeout, int)
                or not 1 <= timeout <= 8000
            ):
                raise ValueError("engine outer timeout must be between 1 and 8000 seconds")
            exit_code, timed_out, runner_output = _run_bounded(
                command,
                cwd=self._repository,
                timeout=timeout,
            )
            raw_report = _read_runner_report(raw_report_path)
            status, summary, error = engine.normalize(
                target=target,
                expected_commit=expected_commit,
                exit_code=exit_code,
                timed_out=timed_out,
                raw_report=raw_report,
            )
            if timed_out:
                status = RunStatus.TIMED_OUT
        except Exception as exc:  # noqa: BLE001 — engine plug-ins fail closed into evidence, never success.
            status = RunStatus.FAILED
            summary = {}
            error = f"{type(exc).__name__}: {exc}"
        finished = datetime.now(UTC).isoformat()
        evidence: dict[str, Any] | None
        if raw_report is None and not runner_output:
            evidence = None
        else:
            evidence = {"report": raw_report, "runner_output": _bounded_text(runner_output)}
        return EngineResult(
            schema_version=1,
            run_id=run_id,
            engine=engine.spec,
            target=target.name,
            source_commit=expected_commit,
            status=status,
            started_at=started,
            finished_at=finished,
            duration_seconds=round(time.monotonic() - start_clock, 3),
            budget_seconds=request.budget_seconds,
            process_exit_code=exit_code,
            summary=summary,
            report_path=str(raw_report_path) if raw_report_path.exists() else None,
            error=error,
            engine_evidence=evidence,
        )


def make_builtin_registry(repository: Path) -> ExplorationRegistry:
    """Compose only the reviewed Phase 6/8 targets and their separate engines."""
    from .engines import builtin_engines, builtin_targets

    registry = ExplorationRegistry()
    for target in builtin_targets():
        registry.register_target(target)
    for engine in builtin_engines(repository):
        registry.register_engine(engine)
    return registry
