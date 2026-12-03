"""Typed payload contract for handing scheduled work to background execution.

A due schedule occurrence is handed to background execution as one
``ScheduledInvocation``. This is the contract between the scheduler and an
arbitrary job handler, and it is deliberately shape-agnostic:

* the scheduler states *which* schedule fired, *when*, and *which* task should run;
* the caller's parameters travel as opaque, immutable JSON;
* the handler owns whatever typed interpretation its own capability needs.

Putting this in the contracts layer (not the scheduling package) is what lets a
handler in any component declare it as its ``payload_type`` without importing the
scheduler, and keeps the scheduler from learning any business payload shape.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

from pydantic import Field, field_validator

from waxprep.contracts.models.base import ContractModel, FrozenJSON

_IDENTITY = re.compile(r"^[a-z][a-z0-9]*(\.[a-z0-9]+)+$")


class ScheduledInvocation(ContractModel):
    """The validated payload of one scheduled invocation."""

    schedule_name: str = Field(pattern=_IDENTITY.pattern, max_length=128)
    scheduled_for: datetime
    task_name: str = Field(pattern=_IDENTITY.pattern, max_length=128)
    parameters: FrozenJSON = Field(default_factory=FrozenJSON)

    @field_validator("scheduled_for")
    @classmethod
    def scheduled_for_must_be_utc_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("scheduled_for must be timezone-aware")
        return value.astimezone(UTC)
