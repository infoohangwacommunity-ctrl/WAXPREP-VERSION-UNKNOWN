"""Claim and hand off due occurrences through the background execution boundary.

The store claim and background submission cannot be made one atomic operation:

    (1) record "I own this occurrence"            (store write)
    (2) submit the message to background execution (broker write)

The protocol prevents concurrent live ownership and makes interrupted claims
recoverable, but it cannot promise exactly-once delivery. A crash after the
background system accepts a message and before the scheduler records
``DISPATCHED`` can cause that occurrence to be submitted again. Delivery is
at-least-once; stable identity makes a deduplication key available, but handlers
must implement any required deduplication themselves.

Dispatch protocol
-----------------
1. **Claim before submit.** The runtime writes a ``CLAIMED`` occurrence with a
   lease *before* submitting to background execution. If the store refuses the claim, another
   scheduler already owns the occurrence and this dispatcher does nothing.
2. **Submit.** The occurrence is turned into a typed ``MessageEnvelope`` and
   handed to ``BackgroundRuntime.submit``. The scheduler never invokes the
   business handler itself and never executes anything.
3. **Finalise.** On acceptance the occurrence becomes ``DISPATCHED``; on failure
   it becomes ``FAILED`` with the error type recorded.

Why this ordering
-----------------
Claiming first means a crash between (1) and (2) leaves a ``CLAIMED`` occurrence
with a lease. When the scheduler restarts it finds that claim, waits for the lease
to expire, and reclaims it — so an interrupted dispatch is *recovered*, not lost.
If we recorded ``DISPATCHED`` before submitting, a crash would permanently drop
the occurrence. If we submitted before claiming, two schedulers could both submit
the same occurrence.

The unavoidable residual risk is a crash *after* background execution accepts the
message but *before* the ``DISPATCHED`` write. That window can produce a second
submission once the lease expires. This is why:

* the occurrence identity is stable and deterministic (schedule name + intended
  instant), so the *same* message identity is reused on redelivery;
* the system promises controlled, at-least-once dispatch — never exactly-once.

The stable occurrence/message identity can be used as a deduplication key, but
identity alone does not make a handler idempotent and the scheduler does not
record external-effect deduplication on the handler's behalf. A handler that
cannot safely repeat an external effect must implement and test its own
idempotency or deduplication policy.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid5

import structlog

from waxprep.background.runtime import BackgroundRuntime
from waxprep.contracts.envelopes import MessageEnvelope, MessageKind
from waxprep.contracts.models.schedule import ScheduledInvocation
from waxprep.scheduling.errors import DispatchError
from waxprep.scheduling.models import (
    OccurrenceStatus,
    ScheduleOccurrence,
    ScheduleRecord,
)

logger = structlog.get_logger()

# Envelope identity for a due occurrence is derived, not random, so a redelivered
# occurrence carries the same message_id and correlation_id.
_ENVELOPE_NAMESPACE = UUID("0a4c6f2e-5f2b-4d1c-9b7a-3e8d5c1f7a90")
_DEFAULT_LEASE_SECONDS = 300
# Cross-host clock skew is absorbed by lengthening the lease, not by trusting a
# second clock. See the module docstring of ``store.py`` for the reasoning.
_DEFAULT_CLOCK_SKEW_SECONDS = 0


def _envelope_ids(occurrence: ScheduleOccurrence) -> tuple[UUID, UUID]:
    """Derive (message_id, correlation_id) from the stable occurrence identity."""
    message_id = uuid5(_ENVELOPE_NAMESPACE, f"{occurrence.occurrence_id}|message")
    correlation_id = uuid5(_ENVELOPE_NAMESPACE, f"{occurrence.schedule_name}|correlation")
    return message_id, correlation_id


class DueOccurrenceDispatcher:
    """Materialise a claimed occurrence into a validated envelope and submit it.

    The dispatcher holds only the background submission boundary. It knows nothing
    about the concrete job work, the broker or partitioning; the background subsystem owns all of
    that.
    """

    def __init__(
        self,
        background: BackgroundRuntime,
        *,
        producer: str = "waxprep.scheduler",
        contract_version: str = "1.0.0",
    ) -> None:
        self._background = background
        self._producer = producer
        self._contract_version = contract_version

    def build_envelope(
        self, record: ScheduleRecord, occurrence: ScheduleOccurrence
    ) -> MessageEnvelope[ScheduledInvocation]:
        """Turn one due occurrence into a validated message envelope.

        The payload is the declared target's parameters, carried inside a
        ``ScheduledInvocation``. The scheduler states *which* schedule fired,
        *when* and *what parameters*, and nothing about what the task does — so a
        handler with its own payload type receives what the schedule actually
        declared instead of a generic status stub.
        """
        message_id, correlation_id = _envelope_ids(occurrence)
        metadata = {
            "x-schedule": record.name,
            "x-occurrence": str(occurrence.occurrence_id),
            "x-scheduled-for": occurrence.scheduled_for.astimezone(UTC).isoformat(),
        }
        return MessageEnvelope[ScheduledInvocation](
            message_id=message_id,
            message_kind=MessageKind.EVENT,
            message_type=record.target.task_name,
            contract_version=self._contract_version,
            correlation_id=correlation_id,
            causation_id=None,
            created_at=occurrence.scheduled_for,
            producer=self._producer,
            payload=record.target.to_payload(
                schedule_name=record.name, scheduled_for=occurrence.scheduled_for
            ),
            metadata=metadata,
        )

    async def dispatch(self, record: ScheduleRecord, occurrence: ScheduleOccurrence) -> str:
        """Submit the occurrence to background execution and return the framework job id."""
        envelope = self.build_envelope(record, occurrence)
        try:
            job_id = await self._background.submit(envelope)
        except Exception as exc:  # noqa: BLE001 - dispatch boundary
            raise DispatchError(
                "The due occurrence could not be handed to background execution",
                context={"schedule": record.name, "task": record.target.task_name},
            ) from exc
        logger.info(
            "schedule_occurrence_dispatched",
            schedule=record.name,
            occurrence=str(occurrence.occurrence_id),
            task=record.target.task_name,
            job_id=job_id,
        )
        return job_id


def make_claim(
    record: ScheduleRecord,
    scheduled_for: datetime,
    *,
    owner: str,
    now: datetime,
    lease_seconds: int = _DEFAULT_LEASE_SECONDS,
    clock_skew_seconds: int = _DEFAULT_CLOCK_SKEW_SECONDS,
    attempts: int = 1,
) -> ScheduleOccurrence:
    """Construct the CLAIMED occurrence record written before submission.

    ``clock_skew_seconds`` widens the lease by the maximum plausible clock
    disagreement. A rival decides "expired" by comparing its own clock to
    ``lease_expires_at``, so a rival running *ahead* would otherwise reclaim a
    lease that has not really expired. Widening the lease by the skew budget
    makes that premature reclamation impossible for any offset within the
    budget, at the cost of delaying legitimate recovery by the same amount.
    """
    for name, value in (("scheduled_for", scheduled_for), ("now", now)):
        if not isinstance(value, datetime) or value.utcoffset() is None:
            raise ValueError(f"{name} must be a timezone-aware datetime")
    if lease_seconds < 1:
        raise ValueError("lease_seconds must be positive")
    if clock_skew_seconds < 0:
        raise ValueError("clock_skew_seconds must not be negative")
    return ScheduleOccurrence(
        schedule_name=record.name,
        scheduled_for=scheduled_for.astimezone(UTC),
        status=OccurrenceStatus.CLAIMED,
        claimed_by=owner,
        claimed_at=now.astimezone(UTC),
        lease_expires_at=(now + timedelta(seconds=lease_seconds + clock_skew_seconds)).astimezone(
            UTC
        ),
        attempts=attempts,
    )


__all__ = [
    "DueOccurrenceDispatcher",
    "make_claim",
]
