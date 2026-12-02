"""Branch protection policy tests: no network, no credentials."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from waxprep.ci.protection import (
    ACCEPTANCE_CHECK,
    POLICY_FILENAME,
    ProtectionPolicyError,
    compare_policy,
    default_policy,
    load_policy,
)

pytestmark = pytest.mark.regression

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def live_settings(**overrides: object) -> dict[str, object]:
    """A GitHub ``GET /branches/{branch}/protection`` body matching the policy."""
    body: dict[str, object] = {
        "required_status_checks": {"strict": False, "contexts": [ACCEPTANCE_CHECK]},
        "required_pull_request_reviews": None,
        "enforce_admins": {"enabled": False},
        "allow_force_pushes": {"enabled": False},
        "allow_deletions": {"enabled": False},
    }
    body.update(overrides)
    return body


def test_policy_matches_a_correctly_protected_branch() -> None:
    assert compare_policy(live_settings(), default_policy()) == ()


def test_missing_required_check_is_reported() -> None:
    actual = live_settings(required_status_checks={"strict": False, "contexts": []})

    findings = compare_policy(actual, default_policy())

    assert any("not enforced" in finding for finding in findings)


def test_force_push_enabled_is_reported() -> None:
    actual = live_settings(allow_force_pushes={"enabled": True})

    findings = compare_policy(actual, default_policy())

    assert any("force pushes" in finding for finding in findings)


def test_deletion_enabled_is_reported() -> None:
    actual = live_settings(allow_deletions={"enabled": True})

    findings = compare_policy(actual, default_policy())

    assert any("deletion" in finding for finding in findings)


def test_a_required_reviewer_is_reported_for_a_solo_repository() -> None:
    actual = live_settings(required_pull_request_reviews={"required_approving_review_count": 1})

    findings = compare_policy(actual, default_policy())

    assert any("approving reviews" in finding for finding in findings)


def test_a_solo_policy_requests_no_reviewer_in_the_github_payload() -> None:
    payload = default_policy().to_github_payload()

    assert payload["required_pull_request_reviews"] is None
    assert payload["required_status_checks"] == {
        "strict": False,
        "contexts": [ACCEPTANCE_CHECK],
    }
    assert payload["allow_force_pushes"] is False
    assert payload["allow_deletions"] is False


def test_policy_file_in_the_repository_matches_the_code_default() -> None:
    # The committed policy must not silently differ from default_policy().
    assert load_policy(PROJECT_ROOT / POLICY_FILENAME) == default_policy()


def test_a_malformed_policy_file_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "branch-protection.json"
    path.write_text("not json", encoding="utf-8")

    with pytest.raises(ProtectionPolicyError):
        load_policy(path)


def test_a_non_object_policy_file_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "branch-protection.json"
    path.write_text(json.dumps([1, 2, 3]), encoding="utf-8")

    with pytest.raises(ProtectionPolicyError, match="JSON object"):
        load_policy(path)


def test_an_absent_policy_file_falls_back_to_the_default(tmp_path: Path) -> None:
    assert load_policy(tmp_path / "absent.json") == default_policy()


# ── CLI: check and dry-run never touch the network ─────────────────────────


def test_cli_dry_run_prints_the_payload_without_applying(tmp_path: Path, capsys) -> None:
    from waxprep.ci.cli import main

    # A dry run must not call gh at all, so it works with no network and no token.
    code = main([
        "protection",
        "--root",
        str(PROJECT_ROOT),
        "--repository",
        "example/repo",
        "--apply",
        "--dry-run",
    ])

    assert code == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["allow_force_pushes"] is False
    assert printed["required_pull_request_reviews"] is None


def test_cli_reports_a_missing_policy_file_as_an_error(tmp_path: Path, capsys) -> None:
    from waxprep.ci.cli import main

    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "branch-protection.json").write_text("not json", encoding="utf-8")

    code = main(["protection", "--root", str(tmp_path), "--repository", "example/repo"])

    assert code == 1
    assert "policy error" in capsys.readouterr().err


# ── CLI: the gh-backed paths, exercised with a stub ────────────────────────


class _Completed:
    def __init__(self, returncode: int, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _patch_gh(monkeypatch: pytest.MonkeyPatch, result) -> list[list[str]]:
    """Replace subprocess.run inside the CI CLI with a controllable stub."""
    calls: list[list[str]] = []

    def fake_run(arguments, **kwargs):
        calls.append(list(arguments))
        if isinstance(result, Exception):
            raise result
        return result

    import waxprep.ci.cli as cli_module

    monkeypatch.setattr(cli_module.subprocess, "run", fake_run)
    return calls


def _check(monkeypatch, capsys, result) -> int:
    from waxprep.ci.cli import main

    _patch_gh(monkeypatch, result)
    return main(["protection", "--root", str(PROJECT_ROOT), "--repository", "example/repo"])


def _good_body() -> str:
    return json.dumps({
        "required_status_checks": {"strict": False, "contexts": [ACCEPTANCE_CHECK]},
        "required_pull_request_reviews": None,
        "enforce_admins": {"enabled": False},
        "allow_force_pushes": {"enabled": False},
        "allow_deletions": {"enabled": False},
    })


def test_cli_passes_when_gh_reports_matching_protection(monkeypatch, capsys) -> None:
    assert _check(monkeypatch, capsys, _Completed(0, _good_body())) == 0
    assert "PASSED" in capsys.readouterr().out


def test_cli_treats_a_404_as_unprotected_not_an_outage(monkeypatch, capsys) -> None:
    code = _check(monkeypatch, capsys, _Completed(1, stderr="HTTP 404: Not Found"))

    assert code == 1
    assert "no protection configured" in capsys.readouterr().err


def test_cli_reports_a_non_404_query_failure(monkeypatch, capsys) -> None:
    code = _check(monkeypatch, capsys, _Completed(1, stderr="HTTP 401: Bad credentials"))

    assert code == 1
    assert "query FAILED" in capsys.readouterr().err


def test_cli_reports_when_gh_is_absent(monkeypatch, capsys) -> None:
    code = _check(monkeypatch, capsys, FileNotFoundError("gh"))

    assert code == 1
    assert "cannot run gh" in capsys.readouterr().err


def test_cli_reports_invalid_json_from_gh(monkeypatch, capsys) -> None:
    code = _check(monkeypatch, capsys, _Completed(0, "not json"))

    assert code == 1
    assert "query FAILED" in capsys.readouterr().err


def test_cli_reports_an_unexpected_response_shape(monkeypatch, capsys) -> None:
    code = _check(monkeypatch, capsys, _Completed(0, json.dumps([1, 2])))

    assert code == 1
    assert "unexpected response shape" in capsys.readouterr().err


def test_cli_apply_puts_the_policy_and_reports_success(monkeypatch, capsys) -> None:
    from waxprep.ci.cli import main

    calls = _patch_gh(monkeypatch, _Completed(0, "{}"))

    code = main([
        "protection",
        "--root",
        str(PROJECT_ROOT),
        "--repository",
        "example/repo",
        "--apply",
    ])

    assert code == 0
    assert "applied" in capsys.readouterr().out
    assert calls and calls[0][:4] == ["gh", "api", "-X", "PUT"]


def test_cli_apply_reports_a_failure(monkeypatch, capsys) -> None:
    from waxprep.ci.cli import main

    _patch_gh(monkeypatch, _Completed(1, stderr="HTTP 403: Forbidden"))

    code = main([
        "protection",
        "--root",
        str(PROJECT_ROOT),
        "--repository",
        "example/repo",
        "--apply",
    ])

    assert code == 1
    assert "apply FAILED" in capsys.readouterr().err


# ── Policy edge cases ──────────────────────────────────────────────────────


def test_an_empty_response_body_is_treated_as_no_data(monkeypatch, capsys) -> None:
    code = _check(monkeypatch, capsys, _Completed(0, "   "))

    assert code == 1
    assert "no protection configured" in capsys.readouterr().err


def test_a_policy_with_a_reviewer_requests_one_in_the_payload() -> None:
    from waxprep.ci.protection import ProtectionPolicy

    policy = ProtectionPolicy(
        branch="main",
        required_checks=("x",),
        strict=True,
        enforce_admins=False,
        allow_force_pushes=False,
        allow_deletions=False,
        required_approving_review_count=2,
    )

    payload = policy.to_github_payload()

    assert payload["required_pull_request_reviews"] == {"required_approving_review_count": 2}
    assert payload["required_status_checks"] == {"strict": True, "contexts": ["x"]}


def test_a_policy_with_no_checks_sends_no_status_check_requirement() -> None:
    from waxprep.ci.protection import ProtectionPolicy

    policy = ProtectionPolicy("main", (), False, False, False, False, 0)

    assert policy.to_github_payload()["required_status_checks"] is None


def test_a_non_integer_review_count_in_the_file_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "branch-protection.json"
    path.write_text(json.dumps({"required_approving_review_count": "two"}), encoding="utf-8")

    with pytest.raises(ProtectionPolicyError, match="unusable value"):
        load_policy(path)


def test_an_unexpected_shape_for_a_flag_is_reported(tmp_path: Path) -> None:
    # GitHub wraps flags as {"enabled": bool}; a bare boolean is a shape change.
    actual = live_settings(allow_force_pushes=True)

    findings = compare_policy(actual, default_policy())

    assert any("force pushes" in finding for finding in findings)


def test_strictness_drift_is_reported() -> None:
    from dataclasses import replace

    strict_policy = replace(default_policy(), strict=True)
    actual = live_settings(required_status_checks={"strict": False, "contexts": [ACCEPTANCE_CHECK]})

    findings = compare_policy(actual, strict_policy)

    assert any("strict" in finding for finding in findings)


def test_enforce_admins_drift_is_reported() -> None:
    actual = live_settings(enforce_admins={"enabled": True})

    findings = compare_policy(actual, default_policy())

    assert any("enforce_admins" in finding for finding in findings)


def test_absent_enable_wrappers_count_as_off() -> None:
    from waxprep.ci.protection import _enabled

    assert _enabled(None) is None
    assert _enabled({"enabled": True}) is True
    assert _enabled({"enabled": False}) is False


def test_missing_status_checks_section_is_treated_as_unenforced() -> None:
    # A live document with no required_status_checks at all.
    actual = live_settings(required_status_checks=None)

    findings = compare_policy(actual, default_policy())

    assert any("not enforced" in finding for finding in findings)
