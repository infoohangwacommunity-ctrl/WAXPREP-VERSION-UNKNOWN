"""Hypothesis profiles: a deterministic fast gate profile and a deep campaign.

The specification requires that *deterministic fast settings and deeper campaign
settings are separated* (§16 Phase 3). Two profiles are therefore registered:

* ``fast`` — deterministic and cheap; what a blocking gate can run on every
  commit without becoming nondeterministic or slow. Inline example counts no
  longer drift below it.
* ``deep`` — a longer campaign for periodic or pre-merge exploration.

``deep`` is loaded by ``tests/conftest.py``, preserving the stronger day-to-day
evidence the suite had before the split.
"""

from __future__ import annotations

from hypothesis import HealthCheck, settings

#: Examples for the deterministic fast profile. Must stay at or above every
#: inline setting it replaced (max 40) so the gate never loses coverage.
FAST_MAX_EXAMPLES = 50

#: Examples for the deep campaign. Greater than every inline setting replaced.
DEEP_MAX_EXAMPLES = 300

settings.register_profile(
    "fast",
    max_examples=FAST_MAX_EXAMPLES,
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.register_profile(
    "deep",
    max_examples=DEEP_MAX_EXAMPLES,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
