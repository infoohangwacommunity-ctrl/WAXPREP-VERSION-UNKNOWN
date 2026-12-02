"""Unit tests for conservative mutation-result interpretation."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "mutation_pilot.py"
_SPEC = importlib.util.spec_from_file_location("mutation_pilot", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
mutation_pilot = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(mutation_pilot)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("exit_code", "expected"),
    [
        (1, "killed"),
        (0, "survived"),
        (-24, "timeout"),
        (24, "timeout"),
        (36, "timeout"),
        (152, "timeout"),
        (255, "timeout"),
        (3, "invalid"),
        (None, "undetermined"),
        (2, "undetermined"),
        (5, "undetermined"),
        (33, "undetermined"),
        (34, "undetermined"),
        (35, "undetermined"),
        (37, "undetermined"),
        (-9, "undetermined"),
        (127, "undetermined"),
    ],
)
def test_exit_code_mapping_is_conservative(exit_code: int | None, expected: str) -> None:
    assert mutation_pilot.classify_exit_code(exit_code) == expected


@pytest.mark.unit
def test_mutant_mapping_preserves_ids_and_raw_exit_codes() -> None:
    results = mutation_pilot.classify_mutants({"b": 0, "a": 1, "c": 36, "d": 35, "e": 3})

    assert results == [
        {"id": "a", "exit_code": 1, "outcome": "killed"},
        {"id": "b", "exit_code": 0, "outcome": "survived"},
        {"id": "c", "exit_code": 36, "outcome": "timeout"},
        {"id": "d", "exit_code": 35, "outcome": "undetermined"},
        {"id": "e", "exit_code": 3, "outcome": "invalid"},
    ]


@pytest.mark.unit
def test_malformed_mutant_result_metadata_is_rejected() -> None:
    with pytest.raises(ValueError, match="exit-code mapping"):
        mutation_pilot.classify_mutants([])
    with pytest.raises(ValueError, match="mutant id"):
        mutation_pilot.classify_mutants({"": 1})
    with pytest.raises(ValueError, match="exit code"):
        mutation_pilot.classify_mutants({"mutant": "killed"})
    with pytest.raises(ValueError, match="exit code"):
        mutation_pilot.classify_mutants({"mutant": True})


@pytest.mark.unit
def test_mutmut_metadata_is_read_from_the_reported_source_path(tmp_path: Path) -> None:
    metadata = tmp_path / "src" / "waxprep" / "core" / "pure.py.meta"
    metadata.parent.mkdir(parents=True)
    metadata.write_text(
        '{"exit_code_by_key": {"mutant": 1}, "source_span_by_key": {"mutant": [1, 2, 3, 4]}, '
        '"removed_span_by_key": {}}',
        encoding="utf-8",
    )

    assert mutation_pilot._read_mutmut_results(tmp_path, "src/waxprep/core/pure.py") == [
        {
            "id": "mutant",
            "exit_code": 1,
            "outcome": "killed",
            "source_span": [1, 2, 3, 4],
        }
    ]


@pytest.mark.unit
def test_surviving_mutant_diff_is_preserved_in_report(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    captured: list[list[str]] = []

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        captured.append(command)
        return subprocess.CompletedProcess(
            command, 0, stdout="--- original\\n+++ mutant\\n", stderr=""
        )

    monkeypatch.setattr(mutation_pilot.subprocess, "run", fake_run)
    mutants = [
        {"id": "survivor", "exit_code": 0, "outcome": "survived"},
        {"id": "killed", "exit_code": 1, "outcome": "killed"},
    ]

    mutation_pilot._attach_survivor_diffs(
        mutants,
        python=Path("python"),
        cwd=tmp_path,
        env={},
        timeout=60,
    )

    assert mutants[0]["mutation_diff"].startswith("--- original")
    assert mutants[0]["inspection_exit_code"] == 0
    assert "survivor" in captured[0]
    assert "mutation_diff" not in mutants[1]


@pytest.mark.unit
def test_outcome_summary_keeps_all_required_categories() -> None:
    mutants = mutation_pilot.classify_mutants({"a": 1, "b": 0, "c": 36, "d": 3, "e": None})

    assert mutation_pilot.summarize_mutants(mutants) == {
        "killed": 1,
        "survived": 1,
        "timeout": 1,
        "invalid": 1,
        "undetermined": 1,
    }
    assert mutation_pilot.summarize_mutants([]) == {
        "killed": 0,
        "survived": 0,
        "timeout": 0,
        "invalid": 0,
        "undetermined": 0,
    }


@pytest.mark.unit
def test_clean_checkout_is_commit_bound_and_dirty_checkout_is_rejected(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(
        ["git", "-C", str(root), "config", "user.name", "mutation-pilot-test"], check=True
    )
    subprocess.run(
        ["git", "-C", str(root), "config", "user.email", "mutation-pilot@example.invalid"],
        check=True,
    )
    (root / "tracked.txt").write_text("committed\\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "tracked.txt"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-qm", "fixture"], check=True)

    commit = mutation_pilot._verify_clean_checkout(root)
    assert len(commit) == 40

    (root / "untracked.txt").write_text("not committed\\n", encoding="utf-8")
    with pytest.raises(ValueError, match="dirty checkout"):
        mutation_pilot._verify_clean_checkout(root)


@pytest.mark.unit
def test_target_paths_must_be_safe_and_in_their_allowed_tree() -> None:
    assert (
        mutation_pilot.validate_repo_path("src/waxprep/core/pure.py", root="src")
        == "src/waxprep/core/pure.py"
    )
    assert (
        mutation_pilot.validate_repo_path("tests/unit/test_core_pure.py", root="tests")
        == "tests/unit/test_core_pure.py"
    )
    for path in ("/tmp/x.py", "src/../tests/x.py", "scripts/x.py", "src/./x.py", "src\\\\x.py"):
        with pytest.raises(ValueError):
            mutation_pilot.validate_repo_path(path, root="src")


@pytest.mark.unit
def test_bounded_runner_terminates_a_timed_out_process_tree(tmp_path: Path) -> None:
    command = [
        sys.executable,
        "-c",
        "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); time.sleep(30)",
    ]
    with (tmp_path / "child.log").open("w+", encoding="utf-8") as log_file:
        exit_code, timed_out = mutation_pilot._run_bounded(
            command,
            cwd=tmp_path,
            env=mutation_pilot._minimal_environment(home=tmp_path / "home"),
            timeout=1,
            log_file=log_file,
        )

    assert timed_out is True
    assert exit_code != 0


@pytest.mark.unit
def test_subprocess_environment_does_not_inherit_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PATH", "/safe/bin")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "not-forwarded")
    monkeypatch.setenv("PYTHONPATH", "/untrusted/imports")
    monkeypatch.setenv("HOME", "/user/home-with-credentials")

    env = mutation_pilot._minimal_environment(
        home=Path("/tmp/pilot-home"),
        venv=Path("/tmp/pilot-venv"),
        uv_cache="/tmp/uv-cache",
        uv_python_dir="/tmp/uv-python",
    )

    assert env["PATH"] == "/safe/bin"
    assert env["HOME"] == "/tmp/pilot-home"
    assert env["UV_PROJECT_ENVIRONMENT"] == "/tmp/pilot-venv"
    assert env["UV_CACHE_DIR"] == "/tmp/uv-cache"
    assert env["UV_PYTHON_INSTALL_DIR"] == "/tmp/uv-python"
    assert env["PYTHONNOUSERSITE"] == "1"
    assert "AWS_SECRET_ACCESS_KEY" not in env
    assert "PYTHONPATH" not in env


@pytest.mark.unit
def test_large_captured_output_is_bounded_with_marker() -> None:
    result = mutation_pilot.bounded_output("x" * (mutation_pilot.MAX_CAPTURED_OUTPUT + 20))

    assert len(result) < mutation_pilot.MAX_CAPTURED_OUTPUT + 30
    assert result.endswith("\n...[truncated]")
    assert mutation_pilot.bounded_output("small") == "small"
