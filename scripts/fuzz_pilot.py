"""Run Atheris in an isolated, resource-bounded Phase 8 pilot sandbox.

The runner accepts only committed source, one statically named target, and a
small tracked seed corpus. Reports and discovered artifacts stay outside the
checkout. This is a bounded test harness, not a production chaos service.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import io
import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

if __package__:
    from .fuzzing_sandbox import (
        ADDRESS_SPACE_LIMIT_BYTES,
        FILE_SIZE_LIMIT_BYTES,
        child_preexec,
    )
    from .fuzzing_targets import TARGETS, target_for
else:
    from fuzzing_sandbox import (
        ADDRESS_SPACE_LIMIT_BYTES,
        FILE_SIZE_LIMIT_BYTES,
        child_preexec,
    )
    from fuzzing_targets import TARGETS, target_for

ENGINE_VERSION = "3.1.0"
DEFAULT_SECONDS = 30
MAX_SECONDS = 120
MAX_SEED_FILES = 128
MAX_SEED_TOTAL_BYTES = 1024 * 1024
MAX_ARTIFACTS = 64
MAX_ARTIFACT_TOTAL_BYTES = 16 * 1024 * 1024
MAX_LOG_CHARS = 40_000
MAX_TRIAGE_CASES = 8
MAX_TRIAGE_WALL_SECONDS = 60
TERMINATE_GRACE_SECONDS = 2


def _git(root: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return completed.stdout.strip()


def verified_commit(root: Path) -> str:
    """Require a clean checkout so run identity describes exactly its inputs."""
    root = root.resolve(strict=True)
    if _git(root, "status", "--porcelain=v1", "--untracked-files=all"):
        raise ValueError("fuzz pilot requires a clean committed checkout")
    commit = _git(root, "rev-parse", "--verify", "HEAD^{commit}")
    if not re.fullmatch(r"[0-9a-f]{40,64}", commit):
        raise ValueError("Git returned an invalid full commit ID")
    return commit


def validate_request(*, root: Path, target: str, seconds: int, output: Path) -> tuple[Path, Path]:
    """Validate explicit target, runtime budget, and report path before work."""
    resolved_root = root.resolve(strict=True)
    if target not in TARGETS:
        raise ValueError(f"unsupported fuzz target: {target!r}")
    if not 1 <= seconds <= MAX_SECONDS:
        raise ValueError(f"seconds must be between 1 and {MAX_SECONDS}")
    resolved_output = output.expanduser().resolve()
    if resolved_output == resolved_root or resolved_root in resolved_output.parents:
        raise ValueError("fuzz report output must be outside the repository")
    return resolved_root, resolved_output


def _verify_runtime() -> str:
    """Require the exact engine/runtime measured by this pilot."""
    if sys.version_info[:2] != (3, 14):
        raise RuntimeError("the Phase 8 pilot requires CPython 3.14")
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise RuntimeError("the Phase 8 pilot requires Linux x86_64")
    version = importlib.metadata.version("atheris")
    if version != ENGINE_VERSION:
        raise RuntimeError(f"Atheris {ENGINE_VERSION} is required; found {version}")
    return version


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(64 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _seed_inventory(directory: Path, max_len: int) -> list[dict[str, Any]]:
    seeds = sorted(path for path in directory.iterdir() if path.is_file())
    if not seeds or len(seeds) > MAX_SEED_FILES:
        raise ValueError("seed corpus must contain 1 to 128 regular files")
    total = 0
    records = []
    for path in seeds:
        if path.is_symlink():
            raise ValueError("seed corpus must not contain symbolic links")
        size = path.stat().st_size
        if size > max_len:
            raise ValueError(f"seed exceeds target max length: {path.name}")
        total += size
        records.append({"name": path.name, "size_bytes": size, "sha256": _sha256(path)})
    if total > MAX_SEED_TOTAL_BYTES:
        raise ValueError("seed corpus exceeds its total size budget")
    return records


def _minimal_environment(*, home: Path, temp: Path, target: str) -> dict[str, str]:
    """Run no user config, credentials, or inherited application environment."""
    env = {
        "PATH": str(Path(sys.executable).absolute().parent) + os.pathsep + os.defpath,
        "HOME": str(home),
        "TMPDIR": str(temp),
        "PYTHONNOUSERSITE": "1",
        "PYTHONPATH": "src",
        "WAXPREP_FUZZ_TARGET": target,
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    }
    return env


def _terminate_group(process: subprocess.Popen[str]) -> None:
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=TERMINATE_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
    else:
        process.kill()
        process.wait()


def _run_child(
    command: list[str], *, cwd: Path, env: dict[str, str], timeout: int
) -> tuple[int, bool, str]:
    """Launch one disposable process with fail-closed kernel controls."""
    if platform.system() != "Linux" or os.name != "posix":
        raise RuntimeError("fuzz campaigns require the reviewed Linux seccomp sandbox")
    process = subprocess.Popen(
        command,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
        preexec_fn=child_preexec(timeout + 2),
    )
    try:
        output, _ = process.communicate(timeout=timeout)
        return process.returncode, False, output
    except subprocess.TimeoutExpired:
        _terminate_group(process)
        output, _ = process.communicate()
        return process.returncode or -signal.SIGKILL, True, output


def _verify_sandbox(python: str, work: Path, env: dict[str, str], seconds: int) -> str:
    """Prove network syscalls fail and CPU/memory/file bounds reached the child."""
    probe = f"""import resource, socket
limits = (
    resource.getrlimit(resource.RLIMIT_CPU),
    resource.getrlimit(resource.RLIMIT_AS),
    resource.getrlimit(resource.RLIMIT_FSIZE),
)
assert limits[0][0] >= 1 and limits[0][1] >= 1
assert limits[1][0] == {ADDRESS_SPACE_LIMIT_BYTES}
assert limits[2][0] == {FILE_SIZE_LIMIT_BYTES}
try:
    socket.socket()
except PermissionError:
    print('sandbox=verified; network=denied')
else:
    raise SystemExit('network socket unexpectedly permitted')
"""
    result, timed_out, output = _run_child(
        [python, "-c", probe], cwd=work, env=env, timeout=seconds
    )
    if timed_out or result != 0 or "network=denied" not in output:
        raise RuntimeError(f"sandbox self-test failed (exit={result}, timeout={timed_out})")
    return output.strip()


def _extract_commit(root: Path, commit: str, destination: Path) -> None:
    archive = subprocess.run(
        ["git", "-C", str(root), "archive", "--format=tar", commit],
        check=True,
        capture_output=True,
        timeout=60,
    )
    with tarfile.open(fileobj=io.BytesIO(archive.stdout), mode="r:") as bundle:
        bundle.extractall(destination, filter="data")


def _bounded_log(output: str) -> str:
    if len(output) <= MAX_LOG_CHARS:
        return output
    return output[:MAX_LOG_CHARS] + "\n...[truncated]"


def _coverage_progress(output: str) -> dict[str, int]:
    progress = re.findall(r"#\d+[^\n]*\bcov: (\d+)[^\n]*\bft: (\d+)", output)
    completed_runs = re.findall(r"Done (\d+) runs in ", output)
    return {
        "max_edge_coverage_events": max((int(row[0]) for row in progress), default=0),
        "max_feature_count": max((int(row[1]) for row in progress), default=0),
        "printed_execution_counts": len(progress),
        "total_runs_reported": int(completed_runs[-1]) if completed_runs else 0,
    }


def _triage_artifacts(
    *,
    artifacts: Path,
    work: Path,
    env: dict[str, str],
    target: str,
    max_len: int,
) -> dict[str, dict[str, Any]]:
    """Replay and, for reproducible crashes, minimize artifacts within a bound."""
    cases = sorted(
        path
        for path in artifacts.iterdir()
        if path.is_file() and path.name.startswith(("crash-", "timeout-", "leak-"))
    )[:MAX_TRIAGE_CASES]
    target_script = work / TARGETS[target]["script"]
    target_script.chmod(0o700)
    results: dict[str, dict[str, Any]] = {}
    started = time.monotonic()
    for case in cases:
        if time.monotonic() - started >= MAX_TRIAGE_WALL_SECONDS:
            results[case.name] = {"replay_status": "not_attempted_triage_budget"}
            continue
        replay_exit, replay_timeout, replay_output = _run_child(
            [sys.executable, str(target_script), "--replay", str(case)],
            cwd=work,
            env=env,
            timeout=8,
        )
        reproduced = replay_timeout or replay_exit != 0
        result: dict[str, Any] = {
            "replay_status": "reproduced" if reproduced else "not_reproduced",
            "replay_exit_code": replay_exit,
            "replay_timed_out": replay_timeout,
            "replay_output": _bounded_log(replay_output),
        }
        if reproduced and case.name.startswith("crash-"):
            minimized = artifacts / f"minimized-{case.name}"
            minimize_exit, minimize_timeout, minimize_output = _run_child(
                [
                    str(target_script),
                    "-minimize_crash=1",
                    "-runs=500",
                    f"-max_len={max_len}",
                    "-timeout=3",
                    f"-exact_artifact_path={minimized}",
                    str(case),
                ],
                cwd=work,
                env=env,
                timeout=15,
            )
            result["minimization"] = {
                "exit_code": minimize_exit,
                "timed_out": minimize_timeout,
                "output": _bounded_log(minimize_output),
                "status": "not_minimized",
            }
            if minimized.is_file() and minimized.stat().st_size <= max_len:
                mini_exit, mini_timeout, mini_output = _run_child(
                    [sys.executable, str(target_script), "--replay", str(minimized)],
                    cwd=work,
                    env=env,
                    timeout=8,
                )
                if mini_timeout or mini_exit != 0:
                    result["minimized_path"] = str(minimized)
                    result["minimization"].update({
                        "status": "minimized_and_reproduced",
                        "minimized_size_bytes": minimized.stat().st_size,
                        "minimized_sha256": _sha256(minimized),
                        "replay_exit_code": mini_exit,
                        "replay_timed_out": mini_timeout,
                        "replay_output": _bounded_log(mini_output),
                    })
                else:
                    result["minimization"]["status"] = "minimized_but_not_reproducible"
        results[case.name] = result
    return results


def _copy_bounded_results(
    *,
    corpus: Path,
    artifacts: Path,
    output_dir: Path,
    max_len: int,
    target: str,
    triage: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    corpus_copy = output_dir / "corpus"
    artifact_copy = output_dir / "artifacts"
    corpus_copy.mkdir(parents=True, exist_ok=True)
    artifact_copy.mkdir(parents=True, exist_ok=True)
    generated = sorted(path for path in corpus.iterdir() if path.is_file())
    if len(generated) > MAX_ARTIFACTS * 32:
        raise ValueError("generated corpus file count exceeds the pilot limit")
    corpus_records: list[dict[str, Any]] = []
    total = 0
    for index, path in enumerate(generated):
        if path.is_symlink() or path.stat().st_size > max_len:
            continue
        total += path.stat().st_size
        if total > MAX_ARTIFACT_TOTAL_BYTES:
            raise ValueError("generated corpus exceeds the pilot artifact size limit")
        destination = corpus_copy / f"input-{index:05d}-{_sha256(path)[:12]}"
        shutil.copyfile(path, destination)
        corpus_records.append({
            "name": destination.name,
            "size_bytes": destination.stat().st_size,
            "sha256": _sha256(destination),
        })
    found = sorted(
        path
        for path in artifacts.iterdir()
        if path.is_file() and path.name.startswith(("crash-", "timeout-", "leak-"))
    )
    if len(found) > MAX_ARTIFACTS:
        raise ValueError("fuzzer produced more than 64 crash/timeout artifacts")
    total = 0
    artifact_records = []
    for path in found:
        size = path.stat().st_size
        total += size
        if size > max_len or total > MAX_ARTIFACT_TOTAL_BYTES:
            raise ValueError("crash artifacts exceed the configured output size bound")
        destination = artifact_copy / path.name
        shutil.copyfile(path, destination)
        triage_record = triage.get(path.name, {"replay_status": "not_attempted"})
        finding: dict[str, Any] = {
            "name": path.name,
            "kind": path.name.split("-", 1)[0],
            "size_bytes": size,
            "sha256": _sha256(destination),
            "triage": {
                key: value for key, value in triage_record.items() if key != "minimized_path"
            },
            "replay_command": (
                f"uv run --extra dev --extra fuzzing --frozen python scripts/fuzz_pilot.py "
                f"--target {target} --replay {destination} --output REPORT.json"
            ),
        }
        minimized_path = triage_record.get("minimized_path")
        if minimized_path:
            minimized_source = Path(minimized_path)
            minimized_destination = artifact_copy / minimized_source.name
            shutil.copyfile(minimized_source, minimized_destination)
            finding["minimized_case"] = {
                "name": minimized_destination.name,
                "size_bytes": minimized_destination.stat().st_size,
                "sha256": _sha256(minimized_destination),
            }
        artifact_records.append(finding)
    return corpus_records, artifact_records


def run_pilot(*, root: Path, target: str, seconds: int, output: Path, seed: int) -> dict[str, Any]:
    """Fuzz one reviewed target and preserve complete, commit-bound evidence."""
    root, output = validate_request(root=root, target=target, seconds=seconds, output=output)
    engine_version = _verify_runtime()
    if not 0 <= seed <= 0xFFFFFFFF:
        raise ValueError("seed must be an unsigned 32-bit integer")
    commit = verified_commit(root)
    target_function, max_len = target_for(target)
    del target_function  # validates the reviewed callback before starting a campaign
    target_config = TARGETS[target]
    seed_dir = root / target_config["corpus"]
    seed_inventory = _seed_inventory(seed_dir, max_len)
    run_id = f"waxprep-atheris-{commit[:12]}-{uuid.uuid4().hex[:12]}"
    output_dir = output.parent / run_id
    if output_dir.exists():
        raise FileExistsError(output_dir)
    output_dir.mkdir(parents=True)
    started = datetime.now(UTC)
    report: dict[str, Any] = {
        "schema_version": 1,
        "run_id": run_id,
        "started_at": started.isoformat(),
        "source": {"commit": commit, "target": target, "seed_files": seed_inventory},
        "engine": {"name": "Atheris/libFuzzer", "version": engine_version},
        "runtime": {"python": platform.python_version(), "platform": platform.platform()},
        "limits": {
            "campaign_seconds": seconds,
            "cpu_seconds_hard": seconds + 2,
            "input_max_bytes": max_len,
            "timeout_per_input_seconds": 3,
            "address_space_bytes": ADDRESS_SPACE_LIMIT_BYTES,
            "file_size_bytes": FILE_SIZE_LIMIT_BYTES,
            "artifact_limit_count": MAX_ARTIFACTS,
            "artifact_limit_bytes": MAX_ARTIFACT_TOTAL_BYTES,
        },
        "sandbox": {
            "network_syscalls_denied": True,
            "network_self_test": "pending",
            "filesystem_namespace": "not available in this host; fixed pure target and temp checkout only",
            "credentials_in_child_environment": False,
        },
        "campaign_status": "incomplete",
        "exit_code": None,
        "timed_out": False,
        "coverage_progress": {},
        "corpus": [],
        "findings": [],
        "fuzzer_output": "",
    }
    log_output = ""
    timed_out = False
    exit_code: int | None = None
    try:
        with tempfile.TemporaryDirectory(prefix="waxprep-fuzz-pilot-") as temporary:
            work = Path(temporary) / "checkout"
            home = Path(temporary) / "home"
            temp = Path(temporary) / "tmp"
            corpus = Path(temporary) / "corpus"
            artifact_dir = Path(temporary) / "artifacts"
            for directory in (work, home, temp, corpus, artifact_dir):
                directory.mkdir(parents=True)
            _extract_commit(root, commit, work)
            source_seed_dir = work / target_config["corpus"]
            for source in sorted(source_seed_dir.iterdir()):
                if source.is_file() and not source.is_symlink():
                    shutil.copyfile(source, corpus / source.name)
            env = _minimal_environment(home=home, temp=temp, target=target)
            report["sandbox"]["network_self_test"] = _verify_sandbox(
                sys.executable, work, env, seconds=10
            )
            fuzz_script = work / target_config["script"]
            fuzz_script.chmod(0o700)
            command = [
                sys.executable,
                str(fuzz_script),
                f"-max_total_time={seconds}",
                f"-max_len={max_len}",
                "-timeout=3",
                "-rss_limit_mb=768",
                f"-seed={seed}",
                f"-artifact_prefix={artifact_dir}{os.sep}",
                str(corpus),
            ]
            exit_code, timed_out, log_output = _run_child(
                command,
                cwd=work,
                env=env,
                timeout=seconds + 10,
            )
            triage = _triage_artifacts(
                artifacts=artifact_dir,
                work=work,
                env=env,
                target=target,
                max_len=max_len,
            )
            corpus_records, findings = _copy_bounded_results(
                corpus=corpus,
                artifacts=artifact_dir,
                output_dir=output_dir,
                max_len=max_len,
                target=target,
                triage=triage,
            )
            report["corpus"] = corpus_records
            report["findings"] = findings
            report["triage_wall_limit_seconds"] = MAX_TRIAGE_WALL_SECONDS
            report["coverage_progress"] = _coverage_progress(log_output)
            report["fuzzer_output"] = _bounded_log(log_output)
            report["exit_code"] = exit_code
            report["timed_out"] = timed_out
            if findings:
                report["campaign_status"] = "findings"
            elif timed_out or exit_code in {-signal.SIGXCPU, -signal.SIGKILL}:
                report["campaign_status"] = "timed_out"
            elif exit_code == 0 and report["coverage_progress"]["total_runs_reported"] > 0:
                report["campaign_status"] = "completed_no_findings"
            elif exit_code == 0:
                report["campaign_status"] = "invalid_no_engine_progress"
            else:
                report["campaign_status"] = "failed"
    except Exception as exc:
        report["campaign_status"] = "infrastructure_failure"
        report["error"] = f"{type(exc).__name__}: {exc}"
    report["finished_at"] = datetime.now(UTC).isoformat()
    report["duration_seconds"] = round(
        (datetime.fromisoformat(report["finished_at"]) - started).total_seconds(), 3
    )
    report["report_path"] = str(output)
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def replay_case(
    *, root: Path, target: str, seconds: int, case: Path, output: Path
) -> dict[str, Any]:
    """Replay one saved artifact in the same sandbox; nonzero means it reproduces."""
    root, output = validate_request(root=root, target=target, seconds=seconds, output=output)
    _verify_runtime()
    commit = verified_commit(root)
    max_len = TARGETS[target]["max_len"]
    case = case.expanduser().resolve(strict=True)
    if not case.is_file() or case.is_symlink() or case.stat().st_size > max_len:
        raise ValueError("replay case must be a regular file within the target's input limit")
    run_id = f"waxprep-replay-{commit[:12]}-{uuid.uuid4().hex[:12]}"
    started = datetime.now(UTC)
    with tempfile.TemporaryDirectory(prefix="waxprep-fuzz-replay-") as temporary:
        work = Path(temporary) / "checkout"
        home = Path(temporary) / "home"
        temp = Path(temporary) / "tmp"
        for directory in (work, home, temp):
            directory.mkdir(parents=True)
        _extract_commit(root, commit, work)
        target_script = work / TARGETS[target]["script"]
        target_script.chmod(0o700)
        env = _minimal_environment(home=home, temp=temp, target=target)
        network_probe = _verify_sandbox(sys.executable, work, env, seconds=10)
        replay = Path(temporary) / "case"
        shutil.copyfile(case, replay)
        exit_code, timed_out, output_log = _run_child(
            [sys.executable, str(target_script), "--replay", str(replay)],
            cwd=work,
            env=env,
            timeout=min(seconds + 2, 30),
        )
    report = {
        "schema_version": 1,
        "run_id": run_id,
        "source": {"commit": commit, "target": target},
        "case": {"name": case.name, "size_bytes": case.stat().st_size, "sha256": _sha256(case)},
        "sandbox_network_self_test": network_probe,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "reproduced": exit_code != 0 or timed_out,
        "output": _bounded_log(output_log),
        "started_at": started.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=sorted(TARGETS), required=True)
    parser.add_argument("--seconds", type=int, default=DEFAULT_SECONDS)
    parser.add_argument("--seed", type=int, default=20261203)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args(argv)
    try:
        if args.replay is None:
            report = run_pilot(
                root=args.root,
                target=args.target,
                seconds=args.seconds,
                output=args.output,
                seed=args.seed,
            )
        else:
            report = replay_case(
                root=args.root,
                target=args.target,
                seconds=args.seconds,
                case=args.replay,
                output=args.output,
            )
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        print(f"fuzz pilot did not run: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(
        json.dumps(
            {
                key: report.get(key)
                for key in ("run_id", "campaign_status", "findings", "report_path", "reproduced")
                if key in report
            },
            sort_keys=True,
        )
    )
    if report.get("campaign_status") not in {None, "completed_no_findings", "findings"}:
        return 2
    if report.get("findings") or report.get("reproduced"):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
