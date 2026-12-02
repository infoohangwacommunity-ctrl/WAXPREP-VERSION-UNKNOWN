"""Hypothesis profiles: a fast deterministic gate profile and a deep campaign.

The specification (§16 Phase 3) requires that *deterministic fast settings and
deeper campaign settings are separated*. ``fast`` is what the blocking gate
runs; ``deep`` is the wider campaign used when time permits. The suite still
loads ``deep`` by default so day-to-day evidence is not weakened.
"""

from __future__ import annotations

from hypothesis import settings

from tests.hypothesis_profile import DEEP_MAX_EXAMPLES, FAST_MAX_EXAMPLES

#: Every inline ``max_examples`` value the migration removed.
PREVIOUS_MAX_EXAMPLES = (20, 30, 40)


def test_deep_profile_is_registered_and_not_weaker() -> None:
    profile = settings.get_profile("deep")
    assert profile.max_examples == DEEP_MAX_EXAMPLES
    assert DEEP_MAX_EXAMPLES >= max(PREVIOUS_MAX_EXAMPLES)


def test_deep_profile_is_the_default() -> None:
    assert settings.default.max_examples == DEEP_MAX_EXAMPLES


def test_a_fast_profile_is_registered() -> None:
    profile = settings.get_profile("fast")
    assert profile.max_examples == FAST_MAX_EXAMPLES


def test_the_fast_profile_is_deterministic() -> None:
    # Determinism is what makes the fast profile safe for the blocking gate.
    assert settings.get_profile("fast").derandomize is True


def test_the_fast_profile_is_cheaper_than_the_deep_campaign() -> None:
    assert 0 < FAST_MAX_EXAMPLES < DEEP_MAX_EXAMPLES


def test_the_fast_profile_still_covers_every_migrated_example_count() -> None:
    # It may be cheaper than ``deep`` but must not be weaker than the inline
    # settings it replaces, or the gate would lose coverage.
    assert FAST_MAX_EXAMPLES >= max(PREVIOUS_MAX_EXAMPLES)
