"""Single deep Hypothesis profile used by every property test.

The whole suite uses one profile rather than a fast/deep pair: a single, strong
setting is simpler to reason about and gives stronger evidence per commit. The
profile is loaded from ``tests/conftest.py`` so every test inherits it.
"""

from __future__ import annotations

from hypothesis import HealthCheck, settings

#: Greater than or equal to every inline setting this profile replaces (max 40).
DEEP_MAX_EXAMPLES = 300

settings.register_profile(
    "deep",
    max_examples=DEEP_MAX_EXAMPLES,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
