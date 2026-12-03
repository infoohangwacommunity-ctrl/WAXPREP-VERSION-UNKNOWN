"""Reviewed, versioned policy for the bounded CI exploration campaigns.

The runner and independent evidence validator consume this single policy so a
new supported engine/target pair cannot silently drift between execution and
acceptance. This is CI policy only; it is not an application runtime catalogue.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

EXPLORATION_SCHEMA_VERSION = 2
EXPLORATION_POLICY_VERSION = 1

ENGINE_TYPES = {
    "mutmut": "mutation-testing",
    "atheris-libfuzzer": "coverage-guided-fuzzing",
}
ENGINE_VERSIONS = {"mutmut": "3.10.0", "atheris-libfuzzer": "3.1.0"}
ENGINE_DISTRIBUTIONS = {"mutmut": "mutmut", "atheris-libfuzzer": "atheris"}
SUPPORTED_PAIRS = (
    ("mutmut", "core-pure"),
    ("atheris-libfuzzer", "contract-validation"),
    ("atheris-libfuzzer", "cron-parser"),
)
REPOSITORY_BUDGETS = {"mutmut": 180, "atheris-libfuzzer": 30}
CHANGED_CODE_BUDGETS = {"mutmut": 180, "atheris-libfuzzer": 15}
BUDGETS = {
    "changed-code": CHANGED_CODE_BUDGETS,
    "repository-wide": REPOSITORY_BUDGETS,
}

# These are the currently reviewed, deliberately bounded targets. Their
# descriptions/options are part of the evidence contract as well as the runner
# configuration, so both sides validate one canonical definition.


@dataclass(frozen=True)
class TargetContract:
    """Reviewed description and execution options for one supported target."""

    description: str
    capability_tag: str
    options: dict[str, Any]


TARGET_CONTRACTS = {
    "core-pure": TargetContract(
        description="Focused mutation pilot for the pure core utilities module.",
        capability_tag="mutation-testing",
        options={
            "mutation_target": "src/waxprep/core/pure.py",
            "tests": ["tests/unit/test_core_pure.py"],
        },
    ),
    "cron-parser": TargetContract(
        description="Bounded Atheris exploration of the cron expression parser.",
        capability_tag="coverage-guided-fuzzing",
        options={"atheris_target": "cron-parser"},
    ),
    "contract-validation": TargetContract(
        description="Bounded Atheris exploration of OperationResult JSON validation.",
        capability_tag="coverage-guided-fuzzing",
        options={"atheris_target": "contract-validation"},
    ),
}


def expected_pairs(lane: str, modules: Iterable[str] = ()) -> set[tuple[str, str]]:
    """Return the exact reviewed engine/target pairs selected for one lane."""
    if lane not in BUDGETS:
        raise ValueError(f"unknown exploration lane {lane!r}")
    if lane == "repository-wide":  # nosemgrep: semgrep.whd-001-fixed-string-comparison
        return set(SUPPORTED_PAIRS)
    changed_modules = set(modules)
    selected = {("mutmut", "core-pure")}
    if "waxprep.scheduling.recurrence" in changed_modules:
        selected.add(("atheris-libfuzzer", "cron-parser"))
    if changed_modules.intersection({
        "waxprep.contracts.validation",
        "waxprep.contracts.models.result",
    }):
        selected.add(("atheris-libfuzzer", "contract-validation"))
    return selected
