"""The single deep Hypothesis profile is registered, loaded, and not weaker."""

from __future__ import annotations

from hypothesis import settings

from tests.hypothesis_profile import DEEP_MAX_EXAMPLES

#: Every inline ``max_examples`` value the migration removed.
PREVIOUS_MAX_EXAMPLES = (20, 30, 40)


def test_deep_profile_is_registered_and_not_weaker() -> None:
    profile = settings.get_profile("deep")
    assert profile.max_examples == DEEP_MAX_EXAMPLES
    assert DEEP_MAX_EXAMPLES >= max(PREVIOUS_MAX_EXAMPLES)


def test_deep_profile_is_the_default() -> None:
    assert settings.default.max_examples == DEEP_MAX_EXAMPLES
