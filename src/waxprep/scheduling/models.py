"""Schedule definitions, state and occurrence contract models.

These are frozen, strict, self-validating value objects — strict immutable value objects for scheduling infrastructure, but kept inside the scheduling
package because they describe infrastructure state rather than a wire message
payload. They are independent of any scheduling provider, storage engine or
broker:

* ``ScheduleDefinition``  — *when* an operation becomes due;
* ``SchedulePolicy``      — the composable lifecycle rules for its occurrences;
* ``ScheduleRecord``      — the durable state a store persists and reconstructs;
* ``ScheduleOccurrence``  — one materialised, identifiable due instant.

Identity
--------
An occurrence is identified by an id derived from the schedule identity and the
*intended* scheduled instant. Two schedulers that compute the same occurrence
therefore compute the same identity, which is the foundation for de-duplication.
A schedule is identified by an id derived from its unique name, so re-registering
the same schedule updates it in place instead of creating a duplicate.

Fields are frozen and every instant is normalised to UTC on construction.
``ScheduleTarget.payload`` is opaque JSON object data; it is handed to background execution as
the ``parameters`` of
:class:`waxprep.contracts.models.schedule.ScheduledInvocation`, so a declared target
is actually delivered without the scheduler learning any business shape.
``ScheduleOccurrence.fence`` is a claim fencing token: it makes "finalise the claim
I hold" expressible even when that claim has since been reclaimed by another
scheduler.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Self
from uuid import UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from waxprep.contracts.models.base import FrozenJSON
from waxprep.contracts.models.schedule import ScheduledInvocation
from waxprep.scheduling.errors import ScheduleDefinitionError

# A dotted, lower-case identity namespace shared with the background task naming
# convention so a schedule name reads like the task it dispatches.
_IDENTITY = re.compile(r"^[a-z][a-z0-9]*(\.[a-z0-9]+)+$")

# Fixed namespaces so identities are stable across processes and deployments.
_OCCURRENCE_NAMESPACE = UUID("6f9619ff-8b86-d011-b42d-00c04fc964ff")
_SCHEDULE_NAMESPACE = UUID("d1b6c1c4-8c6e-4b8b-9a0e-9d8f3a2c7e11")


def evolve[ModelT: BaseModel](model: ModelT, /, **changes: Any) -> ModelT:
    """Return a validated copy of ``model`` with ``changes`` applied.

    ``model_copy(update=...)`` is forbidden here (and by the repository contract
    check) because it skips validation. Dumping and re-validating keeps every
    schedule occurrence inside the contract boundary: a state transition can
    never produce a record that a fresh load would reject.
    """
    return type(model).model_validate({**model.model_dump(), **changes})


def _to_utc(value: Any) -> Any:
    """Normalise an aware instant to UTC; reject naive datetimes.

    An ISO-8601 string is accepted because a durable store reconstructs records
    from JSON. A naive ``datetime`` *object* is still rejected: that is a
    programming error, not a serialisation artifact.
    """
    if value is None:
        return value
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError as exc:
            raise ScheduleDefinitionError(
                "Schedule instants must be ISO-8601", context={"field": "instant"}
            ) from exc
    if not isinstance(value, datetime):
        return value
    if value.tzinfo is None or value.utcoffset() is None:
        raise ScheduleDefinitionError(
            "Schedule instants must be timezone-aware", context={"field": "instant"}
        )
    return value.astimezone(UTC)


class ScheduleKind(StrEnum):
    """The built-in scheduling-expression discriminators.

    These are the kinds every deployment has out of the box. They are **not** a
    closed set: :class:`ScheduleDefinition` accepts any kind string for which a
    recurrence strategy is registered, so a new strategy does not require editing
    this enumeration or the runtime.
    """

    ONE_TIME = "one_time"
    INTERVAL = "interval"
    CRON = "cron"


_KIND_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class OverlapPolicy(StrEnum):
    """What to do when an occurrence is due while a previous one is unsettled."""

    ALLOW = "allow"
    SKIP = "skip"


class MisfirePolicy(StrEnum):
    """What to do with occurrences that were due while the scheduler was absent."""

    SKIP = "skip"
    CATCH_UP = "catch_up"


class ScheduleState(StrEnum):
    """Lifecycle state of a persisted schedule."""

    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"


class OccurrenceStatus(StrEnum):
    """Lifecycle state of one occurrence, ordered to make recovery explicit.

    ``CLAIMED``    — a scheduler owns it and is attempting dispatch.
    ``DISPATCHED`` — background execution accepted the message. Terminal.
    ``FAILED``     — dispatch raised. Reclaimable after its lease expires.
    ``SKIPPED``    — policy suppressed it (overlap/misfire/expired). Terminal.
    """

    CLAIMED = "claimed"
    DISPATCHED = "dispatched"
    FAILED = "failed"
    SKIPPED = "skipped"


class SchedulePolicy(BaseModel):
    """Composable occurrence-lifecycle rules supplied by the schedule owner.

    Only the mechanisms the foundational scheduler needs are implemented; the
    enum dimensions are open to new members without changing the runtime's shape.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    overlap: OverlapPolicy = OverlapPolicy.SKIP
    misfire: MisfirePolicy = MisfirePolicy.SKIP
    max_catch_up: int = Field(default=1, ge=0, le=1000)
    expiration_seconds: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def catch_up_requires_a_bound(self) -> Self:
        if self.misfire is MisfirePolicy.CATCH_UP and self.max_catch_up < 1:
            raise ValueError("CATCH_UP requires max_catch_up of at least 1")
        return self


class ScheduleDefinition(BaseModel):
    """When one operation should become due.

    ``start_at`` anchors interval/one-time recurrence and bounds cron recurrence
    from below. ``end_at`` bounds any recurrence. Cron expressions are evaluated
    in ``timezone`` (an IANA name); everything persisted is UTC.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    kind: str = Field(pattern=_KIND_PATTERN.pattern)
    timezone: str = Field(default="UTC", min_length=1, max_length=64)
    start_at: datetime
    end_at: datetime | None = None
    interval_seconds: int | None = Field(default=None, ge=1)
    cron_expression: str | None = Field(default=None, max_length=128)

    @field_validator("kind", mode="before")
    @classmethod
    def normalise_kind(cls, value: Any) -> Any:
        """Accept a :class:`ScheduleKind` member or its wire string."""
        return str(value) if isinstance(value, ScheduleKind) else value

    @field_validator("start_at", "end_at", mode="before")
    @classmethod
    def normalise_instant(cls, value: Any) -> Any:
        return _to_utc(value)

    @model_validator(mode="after")
    def validate_shape(self) -> Self:
        if self.end_at is not None and self.end_at < self.start_at:
            raise ValueError("end_at must not precede start_at")
        # Shape validation belongs to the registered strategy for this kind, so a
        # newly registered kind validates itself instead of falling into a
        # built-in ``else`` branch.
        from waxprep.scheduling.recurrence import default_registry

        default_registry().validate(self)
        return self


class ScheduleTarget(BaseModel):
    """The background task to which a due occurrence is handed.

    ``task_name`` is the ``MessageEnvelope.message_type`` the background registry
    dispatches on. ``payload`` is a JSON *object* of task parameters; it is
    carried through to the handler by :meth:`to_payload`, so a declared target is
    never silently dropped at dispatch time.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    task_name: str = Field(pattern=_IDENTITY.pattern, max_length=128)
    payload: dict[str, Any] = Field(default_factory=dict)

    @field_validator("payload")
    @classmethod
    def payload_is_json_data(cls, value: dict[str, Any]) -> dict[str, Any]:
        try:
            json.dumps(value, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValueError("schedule target payload must be JSON-serialisable") from exc
        return value

    def to_payload(self, *, schedule_name: str, scheduled_for: datetime) -> ScheduledInvocation:
        """Build the validated scheduled-invocation payload for one occurrence."""
        return ScheduledInvocation(
            schedule_name=schedule_name,
            scheduled_for=scheduled_for,
            task_name=self.task_name,
            parameters=FrozenJSON(self.payload),
        )


class ScheduleRecord(BaseModel):
    """Durable state for one schedule: definition + policy + target + progress.

    ``next_due_at`` is the persisted cursor of the next occurrence to dispatch.
    ``last_occurrence_at`` records the most recent instant the scheduler consumed,
    which is what makes pause/resume and restart recovery correct without
    replaying ``start_at`` history.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    name: str = Field(pattern=_IDENTITY.pattern, max_length=128)
    definition: ScheduleDefinition
    policy: SchedulePolicy = Field(default_factory=SchedulePolicy)
    target: ScheduleTarget
    state: ScheduleState = ScheduleState.ACTIVE
    created_at: datetime
    updated_at: datetime
    next_due_at: datetime | None = None
    last_occurrence_at: datetime | None = None
    # Optimistic-concurrency revision. ``save_schedule`` is a plain upsert, so
    # progress advances through ``compare_and_swap_schedule`` against this value.
    revision: int = Field(default=0, ge=0)

    @field_validator("created_at", "updated_at", "next_due_at", "last_occurrence_at", mode="before")
    @classmethod
    def normalise_instant(cls, value: Any) -> Any:
        return _to_utc(value)

    @property
    def schedule_id(self) -> UUID:
        return derive_schedule_id(self.name)


class ScheduleOccurrence(BaseModel):
    """One materialised due instant, with a stable identity for de-duplication."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    schedule_name: str = Field(pattern=_IDENTITY.pattern, max_length=128)
    scheduled_for: datetime
    status: OccurrenceStatus = OccurrenceStatus.CLAIMED
    claimed_by: str | None = Field(default=None, max_length=128)
    claimed_at: datetime | None = None
    lease_expires_at: datetime | None = None
    # Monotonic per-occurrence fencing token. Every successful claim increments
    # it, so a scheduler that lost its lease cannot finalise over the winner.
    fence: int = Field(default=0, ge=0)
    attempts: int = Field(default=0, ge=0)
    dispatched_job_id: str | None = Field(default=None, max_length=256)
    last_error: str | None = Field(default=None, max_length=256)

    @field_validator("scheduled_for", "claimed_at", "lease_expires_at", mode="before")
    @classmethod
    def normalise_instant(cls, value: Any) -> Any:
        return _to_utc(value)

    @property
    def occurrence_id(self) -> UUID:
        return derive_occurrence_id(self.schedule_name, self.scheduled_for)

    @property
    def terminal(self) -> bool:
        return self.status in {OccurrenceStatus.DISPATCHED, OccurrenceStatus.SKIPPED}


def derive_schedule_id(name: str) -> UUID:
    """Stable schedule identity derived from its unique name."""
    return uuid5(_SCHEDULE_NAMESPACE, name)


def derive_occurrence_id(schedule_name: str, scheduled_for: datetime) -> UUID:
    """Stable occurrence identity from schedule name + intended UTC instant.

    Two schedulers computing the same due instant derive the same identity, so a
    store keyed by this value can de-duplicate competing dispatchers.
    """
    instant = scheduled_for.astimezone(UTC).isoformat()
    digest = hashlib.sha256(f"{schedule_name}|{instant}".encode()).hexdigest()
    return uuid5(_OCCURRENCE_NAMESPACE, digest)
