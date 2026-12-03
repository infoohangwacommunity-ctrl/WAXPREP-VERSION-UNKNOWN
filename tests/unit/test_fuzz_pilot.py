"""Tests for the bounded Phase 8 fuzz pilot and its sandbox controls."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from scripts.fuzz_pilot import (
    MAX_SECONDS,
    _coverage_progress,
    _minimal_environment,
    _seed_inventory,
    _verify_runtime,
    _verify_sandbox,
    validate_request,
)
from scripts.fuzzing_targets import CONTRACT_TARGET, CRON_TARGET, TARGETS, target_for
from waxprep.ci.inventory import default_policy

pytestmark = pytest.mark.unit
REPO_ROOT = Path(__file__).resolve().parents[2]


def test_selected_engine_and_runtime_match_the_pinned_pilot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("scripts.fuzz_pilot.importlib.metadata.version", lambda _: "3.1.0")
    assert _verify_runtime() == "3.1.0"


def test_fuzz_targets_are_explicit_and_bounded() -> None:
    assert set(TARGETS) == {CRON_TARGET, CONTRACT_TARGET}
    assert target_for(CRON_TARGET)[1] == 128
    assert target_for(CONTRACT_TARGET)[1] == 4097  # one byte beyond the validator's 4 KiB limit
    with pytest.raises(ValueError, match="unsupported fuzz target"):
        target_for("waxprep.main:run")


def test_fuzz_callbacks_distinguish_invalid_input_from_unexpected_exceptions() -> None:
    cron, _ = target_for(CRON_TARGET)
    contract, _ = target_for(CONTRACT_TARGET)

    for payload in (b"", b"- * * * *", b"1,,2 * * * *", b"*/0 * * * *"):
        assert cron(payload) is None
    for payload in (
        b"",
        b"\xff",
        b'{"status":"success","detail":"ok"}',
        b'{"status":',
        b'{"status":"success","extra":"FUZZ_SECRET_SENTINEL_7f3a"}',
        b"x" * 4097,
    ):
        assert contract(payload) is None


def test_seed_corpora_have_an_explicit_inventory_disposition() -> None:
    policy = default_policy()
    for target in (CRON_TARGET, CONTRACT_TARGET):
        seed_dir = TARGETS[target]["corpus"]
        for path in (REPO_ROOT / seed_dir).iterdir():
            assert policy.review_reason(path.relative_to(REPO_ROOT).as_posix()) == (
                "small reviewed seed inputs for the opt-in, target-specific Phase 8 fuzz pilot"
            )


def test_seed_corpora_are_small_and_hash_bound() -> None:
    for target in (CRON_TARGET, CONTRACT_TARGET):
        directory = REPO_ROOT / TARGETS[target]["corpus"]
        records = _seed_inventory(directory, TARGETS[target]["max_len"])
        assert records
        assert all(len(record["sha256"]) == 64 for record in records)
        assert all(record["size_bytes"] <= TARGETS[target]["max_len"] for record in records)


def test_campaign_logs_parse_coverage_progress_without_claiming_exhaustiveness() -> None:
    parsed = _coverage_progress(
        "#8 INITED cov: 14 ft: 21 corp: 2/19b\n#9 cov: 18 ft: 27\nDone 11 runs in 1 second(s)"
    )
    assert parsed == {
        "max_edge_coverage_events": 18,
        "max_feature_count": 27,
        "printed_execution_counts": 2,
        "total_runs_reported": 11,
    }
    assert _coverage_progress("no stats") == {
        "max_edge_coverage_events": 0,
        "max_feature_count": 0,
        "printed_execution_counts": 0,
        "total_runs_reported": 0,
    }


def test_request_rejects_unsupported_target_unbounded_budget_and_repo_output(
    tmp_path: Path,
) -> None:
    outside = tmp_path / "report.json"
    with pytest.raises(ValueError, match="unsupported fuzz target"):
        validate_request(root=REPO_ROOT, target="main", seconds=1, output=outside)
    with pytest.raises(ValueError, match="seconds"):
        validate_request(
            root=REPO_ROOT, target=CRON_TARGET, seconds=MAX_SECONDS + 1, output=outside
        )
    with pytest.raises(ValueError, match="outside the repository"):
        validate_request(
            root=REPO_ROOT,
            target=CRON_TARGET,
            seconds=1,
            output=REPO_ROOT / "report.json",
        )


def test_child_environment_does_not_inherit_credentials_or_network_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "do-not-pass")
    monkeypatch.setenv("HTTP_PROXY", "http://credential@example.invalid")
    env = _minimal_environment(home=tmp_path, temp=tmp_path, target=CRON_TARGET)
    assert "AWS_SECRET_ACCESS_KEY" not in env
    assert "HTTP_PROXY" not in env
    assert env["WAXPREP_FUZZ_TARGET"] == CRON_TARGET
    assert env["PYTHONNOUSERSITE"] == "1"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="seccomp pilot is Linux-only")
def test_linux_child_sandbox_proves_network_syscalls_are_denied(tmp_path: Path) -> None:
    home, temp, work = (tmp_path / name for name in ("home", "temp", "work"))
    home.mkdir()
    temp.mkdir()
    work.mkdir()
    env = _minimal_environment(home=home, temp=temp, target=CRON_TARGET)
    proof = _verify_sandbox(sys.executable, work, env, seconds=10)
    assert "network=denied" in proof
    assert "sandbox=verified" in proof
