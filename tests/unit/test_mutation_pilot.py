"""Unit tests for conservative mutation-result interpretation."""

from __future__ import annotations

import importlib.util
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
def test_subprocess_environment_does_not_inherit_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PATH", "/safe/bin")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "not-forwarded")
    monkeypatch.setenv("PYTHONPATH", "/untrusted/imports")

    env = mutation_pilot._minimal_environment(
        venv=Path("/tmp/pilot-venv"),
        uv_cache="/tmp/uv-cache",
        uv_python_dir="/tmp/uv-python",
    )

    assert env["PATH"] == "/safe/bin"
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
