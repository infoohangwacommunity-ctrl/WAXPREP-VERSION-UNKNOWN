"""Branch protection policy: declarative desired state, verified without network.

GitHub branch protection lives in repository settings, not in the repository.
That makes it invisible to code review and easy to weaken by accident. This
module lets the repository carry its intended protection as a file
(``.github/branch-protection.json``) and verify a live settings document
against it.

The desired policy requires no reviewer and leaves ``enforce_admins`` off. It
lists a CI acceptance check and disallows force pushes and deletion. This file
is a declaration, not proof of live enforcement; rulesets and bypass privileges
are outside the comparison performed here.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class ProtectionPolicyError(ValueError):
    """The policy file or the live settings document is unusable."""


@dataclass(frozen=True)
class ProtectionPolicy:
    """Desired branch protection for the default branch."""

    branch: str
    required_checks: tuple[str, ...]
    strict: bool
    enforce_admins: bool
    allow_force_pushes: bool
    allow_deletions: bool
    required_approving_review_count: int

    def to_github_payload(self) -> dict[str, Any]:
        """Return the body for ``PUT /branches/{branch}/protection``.

        ``None`` means "no such rule" to the GitHub API, which is how a solo
        maintainer expresses "no required reviewer".
        """
        reviews: dict[str, Any] | None = None
        if self.required_approving_review_count > 0:
            reviews = {"required_approving_review_count": self.required_approving_review_count}
        checks: dict[str, Any] | None = None
        if self.required_checks:
            checks = {"strict": self.strict, "contexts": list(self.required_checks)}
        return {
            "required_status_checks": checks,
            "enforce_admins": self.enforce_admins,
            "required_pull_request_reviews": reviews,
            "restrictions": None,
            "allow_force_pushes": self.allow_force_pushes,
            "allow_deletions": self.allow_deletions,
            "required_conversation_resolution": False,
            "required_linear_history": False,
            "lock_branch": False,
            "allow_fork_syncing": True,
        }


#: The one check that matters: it verifies every other job's evidence, so
#: requiring it is equivalent to requiring the whole gate without the
#: brittleness of naming each matrix leg.
ACCEPTANCE_CHECK = "CI Acceptance — Independent Evidence Verification"

POLICY_FILENAME = Path(".github") / "branch-protection.json"


def default_policy() -> ProtectionPolicy:
    """Protection intended for this repository (solo maintainer)."""
    return ProtectionPolicy(
        branch="main",
        required_checks=(ACCEPTANCE_CHECK,),
        # Not strict: with a single maintainer there is nothing to race, and
        # strict would re-run the whole gate after every merge to main.
        strict=False,
        # Off: the maintainer (and anyone holding the maintainer's token) keeps
        # an explicit escape hatch for emergencies. Documented in the README.
        enforce_admins=False,
        # History on the default branch must not be rewritten or removed.
        allow_force_pushes=False,
        allow_deletions=False,
        # Solo maintainer: there is no second person to approve.
        required_approving_review_count=0,
    )


def load_policy(path: Path = POLICY_FILENAME) -> ProtectionPolicy:
    """Load the committed policy, falling back to :func:`default_policy`."""
    if not path.exists():
        return default_policy()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ProtectionPolicyError(f"cannot read {path}: {exc}") from exc
    if not isinstance(raw, Mapping):
        raise ProtectionPolicyError(f"{path} must contain a JSON object")
    try:
        return ProtectionPolicy(
            branch=str(raw.get("branch", "main")),
            required_checks=tuple(str(c) for c in raw.get("required_checks", [ACCEPTANCE_CHECK])),
            strict=bool(raw.get("strict", False)),
            enforce_admins=bool(raw.get("enforce_admins", False)),
            allow_force_pushes=bool(raw.get("allow_force_pushes", False)),
            allow_deletions=bool(raw.get("allow_deletions", False)),
            required_approving_review_count=int(raw.get("required_approving_review_count", 0)),
        )
    except (TypeError, ValueError) as exc:
        raise ProtectionPolicyError(f"{path} has an unusable value: {exc}") from exc


def _enabled(value: object) -> bool | None:
    """Read GitHub's ``{"enabled": bool}`` wrapper; ``None`` means absent."""
    if isinstance(value, Mapping):
        return bool(value.get("enabled"))
    return None


def compare_policy(actual: Mapping[str, Any], policy: ProtectionPolicy) -> tuple[str, ...]:
    """Return human-readable drift findings between live settings and policy.

    ``actual`` is the JSON body of ``GET /branches/{branch}/protection``. An
    empty tuple means the fields compared here match the declared policy; it
    does not verify rulesets or all effective bypass privileges.
    """
    findings: list[str] = []

    checks = actual.get("required_status_checks")
    actual_contexts: tuple[str, ...] = ()
    actual_strict = False
    if isinstance(checks, Mapping):
        actual_contexts = tuple(str(c) for c in checks.get("contexts") or ())
        actual_strict = bool(checks.get("strict"))
    for required in policy.required_checks:
        if required not in actual_contexts:
            findings.append(f"required status check {required!r} is not enforced")

    if policy.required_checks and actual_strict != policy.strict:
        findings.append(
            f"required checks are {'strict' if actual_strict else 'not strict'}; "
            f"policy expects {'strict' if policy.strict else 'not strict'}"
        )

    reviews = actual.get("required_pull_request_reviews")
    actual_reviews = 0
    if isinstance(reviews, Mapping):
        actual_reviews = int(reviews.get("required_approving_review_count") or 0)
    if actual_reviews != policy.required_approving_review_count:
        findings.append(
            f"required approving reviews is {actual_reviews}; "
            f"policy expects {policy.required_approving_review_count}"
        )

    if _enabled(actual.get("enforce_admins")) is not policy.enforce_admins:
        findings.append(
            "enforce_admins does not match policy "
            f"(expected {'on' if policy.enforce_admins else 'off'})"
        )

    if _enabled(actual.get("allow_force_pushes")) is not policy.allow_force_pushes:
        findings.append(
            "force pushes are "
            f"{'allowed' if _enabled(actual.get('allow_force_pushes')) else 'blocked'}; "
            f"policy expects {'allowed' if policy.allow_force_pushes else 'blocked'}"
        )

    if _enabled(actual.get("allow_deletions")) is not policy.allow_deletions:
        findings.append(
            "branch deletion is "
            f"{'allowed' if _enabled(actual.get('allow_deletions')) else 'blocked'}; "
            f"policy expects {'allowed' if policy.allow_deletions else 'blocked'}"
        )

    return tuple(findings)
