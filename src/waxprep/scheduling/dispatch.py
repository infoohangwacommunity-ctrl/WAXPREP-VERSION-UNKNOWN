"""Due-occurrence dispatch boundary (Stage 20).

This module owns the one genuinely hard problem in scheduling: handing a due
occurrence to Stage 19 *without* either losing it or duplicating its side effect.
The two operations cannot be made atomic:

    (1) record "I own this occurrence"            (store write)
    (2) submit the message to background execution (broker write)

so the design makes the ambiguity visible and recoverable instead of pretending
it does not exist.

Dispatch protocol
-----------------
1. **Claim before submit.** The runtime writes a ``CLAIMED`` occurrence with a
   lease *before* submitting to Stage 19. If the store refuses the claim, another
   scheduler already owns the occurrence and this dispatcher does nothing.
2. **Submit.** The occurrence is turned into a Stage 17 ``MessageEnvelope`` and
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

The unavoidable residual risk is a crash *after* Stage 19 accepted the message but
*before* the ``DISPATCHED`` write. That window can produce a second submission
once the lease expires. This is why:

* the occurrence identity is stable and deterministic (schedule name + intended
  instant), so the *same* message identity is reused on redelivery;
* handlers are required to be idempotent for external effects;
* the system promises controlled, at-least-once dispatch — never exactly-once.

There is no idempotency key beyond the stable occurrence identity, because none
is needed: duplicate deliveries of one occurrence share that identity, so a
handler that records it once is naturally idempotent.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid5

import structlog

from waxprep.background.runtime import BackgroundRuntime
from waxprep.contracts.envelopes import MessageEnvelope, MessageKind
from waxprep.contracts.models.result import (
    OperationStatus,
    OperationSuccess,
)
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


def _envelope_ids(occurrence: ScheduleOccurrence) -> tuple[UUID, UUID]:
    """Derive (message_id, correlation_id) from the stable occurrence identity."""
    message_id = uuid5(_ENVELOPE_NAMESPACE, f"{occurrence.occurrence_id}|message")
    correlation_id = uuid5(_ENVELOPE_NAMESPACE, f"{occurrence.schedule_name}|correlation")
    return message_id, correlation_id


class DueOccurrenceDispatcher:
    """Materialise a claimed occurrence into a Stage 17 envelope and submit it.

    The dispatcher holds only the Stage 19 submission boundary. It knows nothing
    about the concrete job work, the broker or partitioning; Stage 19 owns all of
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
    ) -> MessageEnvelope[OperationSuccess]:
        """Turn one due occurrence into a validated Stage 17 envelope.

        The payload is intentionally opaque (``OperationSuccess`` with a detail
        describing the occurrence). A future product component reads the
        occurrence identity from envelope metadata and resolves its own payload;
        the scheduler does not encode business fields.
        """
        message_id, correlation_id = _envelope_ids(occurrence)
        metadata = {
            "x-schedule": record.name,
            "x-occurrence": str(occurrence.occurrence_id),
            "x-scheduled-for": occurrence.scheduled_for.astimezone(UTC).isoformat(),
        }
        return MessageEnvelope[OperationSuccess](
            message_id=message_id,
            message_kind=MessageKind.EVENT,
            message_type=record.target.task_name,
            contract_version=self._contract_version,
            correlation_id=correlation_id,
            causation_id=None,
            created_at=occurrence.scheduled_for,
            producer=self._producer,
            payload=OperationSuccess(
                status=OperationStatus.SUCCESS,
                detail=f"scheduled:{record.name}",
            ),
            metadata=metadata,
        )

    async def dispatch(self, record: ScheduleRecord, occurrence: ScheduleOccurrence) -> str:
        """Submit the occurrence to Stage 19 and return the framework job id."""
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
    attempts: int = 1,
) -> ScheduleOccurrence:
    """Construct the CLAIMED occurrence record written before submission."""
    return ScheduleOccurrence(
        schedule_name=record.name,
        scheduled_for=scheduled_for.astimezone(UTC),
        status=OccurrenceStatus.CLAIMED,
        claimed_by=owner,
        claimed_at=now.astimezone(UTC),
        lease_expires_at=(now + timedelta(seconds=lease_seconds)).astimezone(UTC),
        attempts=attempts,
    )


__all__ = [
    "DueOccurrenceDispatcher",
    "make_claim",
]
