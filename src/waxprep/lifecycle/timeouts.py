"""Central lifecycle timeout policy.

Timeout budgets are defined once and validated here instead of being scattered
as arbitrary literals through startup and shutdown code. Every value is a
positive, finite number of seconds. The lifecycle requests cancellation when a
budget expires; Python cancellation is cooperative, so a component or exporter
that suppresses cancellation may delay return. Lifecycle components must not
suppress cancellation during acquisition or cleanup.

Policy:

* ``startup_seconds`` budgets the whole mandatory initialization sequence.
* ``component_seconds`` budgets one component's initialization and one cleanup
  callback before cancellation is requested.
* ``background_stop_seconds`` budgets cooperative background-task termination.
* ``observability_seconds`` budgets the final telemetry flush/shutdown before
  cancellation is requested.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class LifecycleTimeouts:
    """Validated, centrally defined lifecycle deadlines."""

    startup_seconds: float = 30.0
    component_seconds: float = 10.0
    background_stop_seconds: float = 10.0
    observability_seconds: float = 10.0

    def __post_init__(self) -> None:
        for name, value in (
            ("startup_seconds", self.startup_seconds),
            ("component_seconds", self.component_seconds),
            ("background_stop_seconds", self.background_stop_seconds),
            ("observability_seconds", self.observability_seconds),
        ):
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be a positive finite number of seconds")
