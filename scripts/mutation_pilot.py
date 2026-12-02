"""Run a bounded mutation pilot against an immutable, isolated Git commit.

The runner is deliberately advisory: it records outcomes and never changes the
project's CI policy or decides that surviving mutants are equivalent.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import uuid
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, TextIO

TOOL_VERSION = "3.10.0"
MAX_CAPTURED_OUTPUT = 40_000
DEFAULT_TIMEOUT_SECONDS = 900
MAX_TIMEOUT_SECONDS = 7_200
_TIMEOUT_CODES = {-24, 24, 36, 152, 255}


def classify_exit_code(exit_code: int | None) -> str:
    """Map mutmut's raw worker exit code conservatively to a pilot outcome."""
    if exit_code == 1:
        return "killed"
    if exit_code == 0:
        return "survived"
    if exit_code in _TIMEOUT_CODES:
        return "timeout"
    if exit_code == 3:
        # mutmut maps pytest internal errors to killed; an internal error is
        # not evidence that an assertion detected a behavior change.
        return "invalid"
    return "undetermined"


def classify_mutants(exit_codes: object) -> list[dict[str, Any]]:
    """Validate mutmut's result mapping and preserve every raw exit code."""
    if not isinstance(exit_codes, dict):
        raise ValueError("mutmut result metadata must contain an exit-code mapping")
    results: list[dict[str, Any]] = []
    for mutant_id, raw_code in sorted(exit_codes.items()):
        if not isinstance(mutant_id, str) or not mutant_id:
            raise ValueError("mutmut returned an empty or non-text mutant id")
        if raw_code is not None and (not isinstance(raw_code, int) or isinstance(raw_code, bool)):
            raise ValueError(f"mutmut returned an invalid exit code for {mutant_id}")
        results.append({
            "id": mutant_id,
            "exit_code": raw_code,
            "outcome": classify_exit_code(raw_code),
        })
    return results


def summarize_mutants(mutants: list[dict[str, Any]]) -> dict[str, int]:
    """Return fixed outcome counts, including zero-count categories."""
    counts = Counter(mutant["outcome"] for mutant in mutants)
    return {
        outcome: counts[outcome]
        for outcome in ("killed", "survived", "timeout", "invalid", "undetermined")
    }


def validate_repo_path(value: str, *, root: str) -> str:
    """Accept only tracked-looking relative paths within the requested scope."""
    candidate = PurePosixPath(value)
    raw_parts = value.split("/")
    if (
        "\\" in value
        or candidate.is_absolute()
        or not candidate.parts
        or any(part in {"", ".", ".."} for part in raw_parts)
    ):
        raise ValueError(f"path must be a safe repository-relative path: {value!r}")
    if candidate.parts[0] != root:
        raise ValueError(f"path must be under {root}/: {value!r}")
    return candidate.as_posix()


def bounded_output(value: str) -> str:
    """Keep reports useful without copying unbounded test logs into evidence."""
    if len(value) <= MAX_CAPTURED_OUTPUT:
        return value
    return value[:MAX_CAPTURED_OUTPUT] + "\n...[truncated]"


def _run(
    command: list[str], *, cwd: Path, env: dict[str, str], timeout: int
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=cwd,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=timeout,
        check=False,
    )


def _minimal_environment(
    *,
    home: Path,
    venv: Path | None = None,
    uv_cache: str | None = None,
    uv_python_dir: str | None = None,
) -> dict[str, str]:
    """Do not pass user credentials, home config, or arbitrary env to test code."""
    keep = ("PATH", "TMPDIR", "LANG", "LC_ALL", "SYSTEMROOT", "WINDIR")
    env = {key: os.environ[key] for key in keep if key in os.environ}
    env["HOME"] = str(home)
    if os.name == "nt":
        env["USERPROFILE"] = str(home)
    env["PYTHONNOUSERSITE"] = "1"
    env["UV_LINK_MODE"] = "copy"
    if uv_cache:
        env["UV_CACHE_DIR"] = uv_cache
    if uv_python_dir:
        env["UV_PYTHON_INSTALL_DIR"] = uv_python_dir
    if venv is not None:
        env["UV_PROJECT_ENVIRONMENT"] = str(venv)
    return env


def _run_bounded(
    command: list[str], *, cwd: Path, env: dict[str, str], timeout: int, log_file: TextIO
) -> tuple[int, bool]:
    """Run one process tree with a wall-clock bound and return exit/timed-out."""
    process = subprocess.Popen(
        command,
        cwd=cwd,
        env=env,
        text=True,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        start_new_session=(os.name == "posix"),
    )
    try:
        return process.wait(timeout=timeout), False
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
        else:
            process.kill()
            process.wait()
        return process.returncode if process.returncode is not None else -signal.SIGKILL, True


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=root, text=True, capture_output=True, check=True)
    return result.stdout.strip()


def _verify_clean_checkout(root: Path) -> str:
    status = _git(root, "status", "--porcelain=v1", "--untracked-files=all")
    if status:
        raise ValueError("refusing to run from a dirty checkout; commit or move all changes first")
    return _git(root, "rev-parse", "--verify", "HEAD^{commit}")


def _verify_tracked_paths(root: Path, commit: str, target: str, tests: list[str]) -> None:
    for path, prefix, suffix in [
        (target, "src", ".py"),
        *((test, "tests", ".py") for test in tests),
    ]:
        if not path.endswith(suffix):
            raise ValueError(f"expected a {suffix} file: {path}")
        if not path.startswith(prefix + "/"):
            raise ValueError(f"path must be under {prefix}/: {path}")
        subprocess.run(
            ["git", "cat-file", "-e", f"{commit}:{path}"],
            cwd=root,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )


def _extract_commit(root: Path, commit: str, destination: Path) -> None:
    archive = subprocess.run(
        ["git", "archive", "--format=tar", commit],
        cwd=root,
        capture_output=True,
        check=True,
    )
    with tarfile.open(fileobj=io.BytesIO(archive.stdout), mode="r:") as bundle:
        bundle.extractall(destination, filter="data")


def _read_mutmut_results(mutants_dir: Path, target: str) -> list[dict[str, Any]]:
    metadata_path = mutants_dir / Path(target)
    metadata_path = metadata_path.with_suffix(metadata_path.suffix + ".meta")
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"missing or malformed mutmut result metadata at {metadata_path}") from exc
    if not isinstance(metadata, dict):
        raise ValueError("mutmut result metadata must be a JSON object")
    results = classify_mutants(metadata.get("exit_code_by_key"))
    spans = metadata.get("source_span_by_key", {})
    removed = metadata.get("removed_span_by_key", {})
    if not isinstance(spans, dict) or not isinstance(removed, dict):
        raise ValueError("mutmut result metadata contains invalid source spans")
    for result in results:
        if result["id"] in spans:
            result["source_span"] = spans[result["id"]]
        if result["id"] in removed:
            result["removed_span"] = removed[result["id"]]
    return results


def _attach_survivor_diffs(
    mutants: list[dict[str, Any]], *, python: Path, cwd: Path, env: dict[str, str], timeout: int
) -> None:
    """Preserve inspectable mutation diffs in the report before temp cleanup."""
    survivors = [mutant for mutant in mutants if mutant["outcome"] == "survived"]
    for mutant in survivors:
        try:
            result = subprocess.run(
                [str(python), "-m", "mutmut", "show", mutant["id"]],
                cwd=cwd,
                env=env,
                text=True,
                capture_output=True,
                timeout=min(timeout, 30),
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            mutant["inspection_error"] = str(exc)
            continue
        mutant["mutation_diff"] = bounded_output(result.stdout + result.stderr)
        mutant["inspection_exit_code"] = result.returncode
        if result.returncode != 0:
            mutant["inspection_error"] = "mutmut show failed"


def _write_report(path: Path, report: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def run_pilot(
    *,
    root: Path,
    target: str,
    tests: list[str],
    output: Path,
    timeout_seconds: int,
    max_children: int,
) -> dict[str, Any]:
    """Run mutmut in an archived commit and write commit-bound JSON evidence."""
    root = root.resolve()
    output = output.expanduser().resolve()
    if output == root or root in output.parents:
        raise ValueError("report output must be outside the repository checkout")
    if not 1 <= timeout_seconds <= MAX_TIMEOUT_SECONDS:
        raise ValueError(f"timeout must be between 1 and {MAX_TIMEOUT_SECONDS} seconds")
    if not 1 <= max_children <= 8:
        raise ValueError("max-children must be between 1 and 8")

    target = validate_repo_path(target, root="src")
    tests = [validate_repo_path(test, root="tests") for test in tests]
    if not tests:
        raise ValueError("at least one focused test path is required")

    commit = _verify_clean_checkout(root)
    _verify_tracked_paths(root, commit, target, tests)
    target_bytes = subprocess.run(
        ["git", "show", f"{commit}:{target}"], cwd=root, stdout=subprocess.PIPE, check=True
    ).stdout
    uv = shutil.which("uv")
    if uv is None:
        raise RuntimeError("uv must be available on PATH")

    report: dict[str, Any] = {
        "schema_version": 1,
        "run_id": f"waxprep-mutmut-{commit[:12]}-{uuid.uuid4().hex[:12]}",
        "started_at": datetime.now(UTC).isoformat(),
        "source": {
            "commit": commit,
            "target": target,
            "target_sha256": hashlib.sha256(target_bytes).hexdigest(),
            "tests": tests,
            "checkout_clean_before_run": True,
        },
        "tool": {"name": "mutmut", "required_version": TOOL_VERSION},
        "runtime": {"python": platform.python_version(), "platform": platform.platform()},
        "limits": {"timeout_seconds": timeout_seconds, "max_children": max_children},
        "outcomes": summarize_mutants([]),
        "mutants": [],
        "campaign_status": "invalid",
        "campaign_timed_out": False,
        "review_required": True,
    }
    started = datetime.now(UTC)
    stdout = ""
    process_exit: int | None = None
    error: str | None = None
    with tempfile.TemporaryDirectory(prefix="waxprep-mutation-pilot-") as temporary:
        work = Path(temporary) / "checkout"
        work.mkdir()
        mutants_dir = Path(temporary) / "mutants"
        venv = Path(temporary) / ".venv"
        isolated_home = Path(temporary) / "home"
        isolated_home.mkdir()
        cache_dir = os.environ.get("UV_CACHE_DIR")
        python_dir = os.environ.get("UV_PYTHON_INSTALL_DIR")
        env = _minimal_environment(
            home=isolated_home,
            venv=venv,
            uv_cache=cache_dir,
            uv_python_dir=python_dir,
        )
        try:
            _extract_commit(root, commit, work)
            pyproject_path = work / "pyproject.toml"
            config = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
            if "mutmut" in config.get("tool", {}):
                raise ValueError("the archived pyproject.toml already has [tool.mutmut]")
            mutation_config = (
                "\n\n[tool.mutmut]\n"
                'source_paths = ["src/"]\n'
                f"only_mutate = {json.dumps([target])}\n"
                f"pytest_add_cli_args_test_selection = {json.dumps(tests)}\n"
                'pytest_add_cli_args = ["--no-cov"]\n'
                f"mutants_dir = {json.dumps(str(mutants_dir))}\n"
                'process_isolation = "forkserver"\n'
            )
            pyproject_path.write_text(
                pyproject_path.read_text(encoding="utf-8") + mutation_config, encoding="utf-8"
            )

            sync = _run(
                [uv, "sync", "--frozen", "--extra", "dev", "--extra", "mutation", "--no-progress"],
                cwd=work,
                env=env,
                timeout=min(timeout_seconds, 600),
            )
            stdout += "## uv sync\n" + sync.stdout
            if sync.returncode != 0:
                raise RuntimeError(f"isolated uv sync failed with exit code {sync.returncode}")

            python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            installed = (
                subprocess
                .run(
                    [
                        str(python),
                        "-c",
                        "import importlib.metadata as m; print(m.version('mutmut')); print(m.version('pytest'))",
                    ],
                    cwd=work,
                    env=env,
                    text=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    check=True,
                )
                .stdout.strip()
                .splitlines()
            )
            report["tool"]["version"] = installed[0]
            report["runtime"]["pytest"] = installed[1]
            if installed[0] != TOOL_VERSION:
                raise ValueError(f"expected mutmut {TOOL_VERSION}, found {installed[0]}")

            run_log = Path(temporary) / "mutmut-output.log"
            with run_log.open("w+", encoding="utf-8") as log_file:
                try:
                    process_exit, timed_out = _run_bounded(
                        [str(python), "-m", "mutmut", "run", "--max-children", str(max_children)],
                        cwd=work,
                        env=env,
                        timeout=timeout_seconds,
                        log_file=log_file,
                    )
                    log_file.flush()
                    log_file.seek(0)
                    stdout += "\n## mutmut run\n" + log_file.read()
                    report["campaign_timed_out"] = timed_out
                    report["mutants"] = _read_mutmut_results(mutants_dir, target)
                    _attach_survivor_diffs(
                        report["mutants"],
                        python=python,
                        cwd=work,
                        env=env,
                        timeout=timeout_seconds,
                    )
                    report["outcomes"] = summarize_mutants(report["mutants"])
                    if not report["mutants"]:
                        error = "mutmut generated no interpretable mutants"
                    elif timed_out:
                        error = f"mutation campaign exceeded {timeout_seconds} seconds"
                    elif process_exit != 0:
                        error = f"mutmut exited with status {process_exit}"
                    elif report["outcomes"]["invalid"] or report["outcomes"]["undetermined"]:
                        error = "one or more mutant results are invalid or undetermined"
                    else:
                        report["campaign_status"] = "complete"
                except ValueError as exc:
                    if timed_out:
                        report["campaign_timed_out"] = True
                        error = f"mutation campaign exceeded {timeout_seconds} seconds; {exc}"
                    else:
                        raise
                    log_file.flush()
                    log_file.seek(0)
                    stdout += "\n## mutmut run\n" + log_file.read()
        except (
            OSError,
            subprocess.CalledProcessError,
            subprocess.TimeoutExpired,
            ValueError,
            RuntimeError,
        ) as exc:
            error = str(exc)

    report["finished_at"] = datetime.now(UTC).isoformat()
    report["duration_seconds"] = round((datetime.now(UTC) - started).total_seconds(), 3)
    report["process_exit_code"] = process_exit
    report["error"] = error
    report["captured_output"] = bounded_output(stdout)
    report["report_path"] = str(output)
    report["campaign_status"] = report["campaign_status"] if error is None else "invalid"
    report["review_required"] = (
        report["outcomes"]["survived"] > 0 or report["campaign_status"] != "complete"
    )
    _write_report(output, report)
    return report


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--target", required=True, help="one tracked production Python file under src/"
    )
    parser.add_argument(
        "--tests", nargs="+", required=True, help="focused tracked pytest files under tests/"
    )
    parser.add_argument(
        "--output",
        required=True,
        type=Path,
        help="JSON report path outside the repository checkout",
    )
    parser.add_argument("--timeout-seconds", type=int, default=DEFAULT_TIMEOUT_SECONDS)
    parser.add_argument("--max-children", type=int, default=2, help="mutant worker processes (1-8)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        report = run_pilot(
            root=Path(__file__).resolve().parents[1],
            target=args.target,
            tests=args.tests,
            output=args.output,
            timeout_seconds=args.timeout_seconds,
            max_children=args.max_children,
        )
    except (OSError, subprocess.CalledProcessError, ValueError, RuntimeError) as exc:
        print(f"mutation pilot refused to run: {exc}", file=sys.stderr)
        return 2
    print(
        json.dumps(
            {
                key: report[key]
                for key in (
                    "run_id",
                    "source",
                    "tool",
                    "duration_seconds",
                    "outcomes",
                    "campaign_status",
                    "review_required",
                    "error",
                    "report_path",
                )
                if key in report
            },
            indent=2,
        )
    )
    return 0 if report["campaign_status"] == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())
