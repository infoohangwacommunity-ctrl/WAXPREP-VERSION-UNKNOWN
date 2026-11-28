"""Time-based recurrence calculation (Stage 20).

Pure functions. Given a schedule definition and an absolute UTC instant, compute
the next occurrence. Nothing here reads the wall clock, the store or a broker, so
every rule is testable directly and deterministically.

Time policy
-----------
* All persisted and computed instants are **UTC**.
* A calendar (cron) schedule is evaluated against the wall clock of its IANA
  ``timezone``. Recurrence is then projected back to UTC at one-minute
  granularity:

  - a local time that does not exist (a spring-forward gap) never matches, so
    the occurrence is implicitly skipped;
  - a local time that occurs twice (a fall-back overlap) matches twice, so two
    occurrences exist with two distinct UTC instants and therefore two distinct
    occurrence identities.

  This is the behaviour of Vixie cron and is deliberately documented rather than
  left to a library default. Ambiguity is never resolved silently.
* Interval recurrence is arithmetic from a fixed anchor (``start_at``), not
  ``now + interval`` accumulation, so a clock adjustment cannot accumulate drift.

DST rules are exercised in ``tests/scheduling/test_recurrence.py`` against
``America/New_York`` transition dates.
"""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from waxprep.scheduling.errors import ScheduleDefinitionError
from waxprep.scheduling.models import ScheduleDefinition, ScheduleKind

# A cron expression that can never fire (e.g. 31 February) must not loop forever.
_CRON_SEARCH_HORIZON = timedelta(days=366 * 5)
_MINUTE = timedelta(minutes=1)

_FIELD_BOUNDS: tuple[tuple[int, int], ...] = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 6))
_CRON_FIELD_COUNT = 5
_CRON_FIELD = re.compile(r"^[0-9*,/\-]+$")


def zone_for(name: str) -> ZoneInfo:
    """Resolve an IANA time-zone name or raise a typed definition error."""
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ScheduleDefinitionError(
            "Schedule timezone must be a valid IANA name",
            context={"timezone": name},
        ) from exc


def _expand_field(spec: str, low: int, high: int, *, label: str) -> frozenset[int]:
    values: set[int] = set()
    for part in spec.split(","):
        if not part:
            raise ScheduleDefinitionError(
                "cron field contains an empty list element", context={"field": label}
            )
        step = 1
        if "/" in part:
            part, _, step_text = part.partition("/")
            if not step_text.isdigit() or int(step_text) == 0:
                raise ScheduleDefinitionError(
                    "cron step must be a positive integer", context={"field": label}
                )
            step = int(step_text)
        if "-" in part:
            start_text, _, end_text = part.partition("-")
            start, end = int(start_text), int(end_text)
        elif part.isdigit():
            start = end = int(part)
            if step != 1:
                # ``a/n`` means "from a to max, every n".
                end = high
        else:
            # The character allowlist above leaves only the wildcard here, which
            # means the whole permitted range.
            start, end = low, high
        if not (low <= start <= high and low <= end <= high) or start > end:
            raise ScheduleDefinitionError(
                "cron field is outside its permitted range",
                context={"field": label, "low": low, "high": high},
            )
        values.update(range(start, end + 1, step))
    return frozenset(values)


class CronExpression:
    """A parsed five-field cron expression (minute hour day-of-month month weekday)."""

    __slots__ = ("_dom", "_dow", "_hour", "_minute", "_month", "source")

    def __init__(self, source: str) -> None:
        fields = source.split()
        if len(fields) != _CRON_FIELD_COUNT:
            raise ScheduleDefinitionError(
                "cron expression must have exactly five fields",
                context={"expression": source},
            )
        for field in fields:
            if _CRON_FIELD.fullmatch(field) is None:
                raise ScheduleDefinitionError(
                    "cron expression contains an unsupported character",
                    context={"expression": source},
                )
        self.source = source
        self._minute = _expand_field(fields[0], *_FIELD_BOUNDS[0], label="minute")
        self._hour = _expand_field(fields[1], *_FIELD_BOUNDS[1], label="hour")
        self._dom = _expand_field(fields[2], *_FIELD_BOUNDS[2], label="day-of-month")
        self._month = _expand_field(fields[3], *_FIELD_BOUNDS[3], label="month")
        self._dow = _expand_field(fields[4], *_FIELD_BOUNDS[4], label="weekday")

    def matches_local(self, moment: datetime) -> bool:
        """Return True when the wall-clock ``moment`` satisfies this expression."""
        if moment.minute not in self._minute or moment.hour not in self._hour:
            return False
        if moment.month not in self._month:
            return False
        dom_ok = moment.day in self._dom
        # Python: Monday=0 .. Sunday=6; cron: Sunday=0 .. Saturday=6.
        dow_ok = ((moment.weekday() + 1) % 7) in self._dow
        # Standard cron semantics: if both day fields are restricted, either may match.
        if self._dom != frozenset(range(1, 32)) and self._dow != frozenset(range(0, 7)):
            return dom_ok or dow_ok
        return dom_ok and dow_ok


def parse_cron(expression: str) -> CronExpression:
    return CronExpression(expression)


def next_cron_occurrence(
    expression: CronExpression,
    zone: ZoneInfo,
    after: datetime,
    *,
    horizon: timedelta = _CRON_SEARCH_HORIZON,
) -> datetime | None:
    """Return the first matching UTC instant strictly after ``after``.

    Iteration is in absolute UTC so a nonexistent local time is naturally
    skipped and a repeated local time naturally yields two instants.
    """
    cursor = after.astimezone(UTC).replace(second=0, microsecond=0) + _MINUTE
    limit = after.astimezone(UTC) + horizon
    while cursor <= limit:
        if expression.matches_local(cursor.astimezone(zone)):
            return cursor
        cursor += _MINUTE
    return None


def next_interval_occurrence(
    anchor: datetime,
    interval_seconds: int,
    after: datetime,
) -> datetime | None:
    """Return the first ``anchor + k*interval`` strictly after ``after``."""
    anchor = anchor.astimezone(UTC)
    after = after.astimezone(UTC)
    if interval_seconds <= 0:
        raise ScheduleDefinitionError("interval_seconds must be positive")
    if after < anchor:
        return anchor
    steps = math.floor((after - anchor).total_seconds() / interval_seconds) + 1
    return anchor + timedelta(seconds=steps * interval_seconds)


def next_occurrence(definition: ScheduleDefinition, after: datetime) -> datetime | None:
    """Return the next occurrence strictly after ``after``, or None when ended.

    ``after`` must be timezone-aware. The result is UTC and respects ``end_at``.
    """
    if after.tzinfo is None or after.utcoffset() is None:
        raise ScheduleDefinitionError("'after' must be a timezone-aware instant")
    candidate: datetime | None
    if definition.kind is ScheduleKind.ONE_TIME:
        candidate = definition.start_at.astimezone(UTC)
        if candidate <= after.astimezone(UTC):
            candidate = None
    elif definition.kind is ScheduleKind.INTERVAL:
        assert definition.interval_seconds is not None  # guaranteed by the model
        candidate = next_interval_occurrence(
            definition.start_at, definition.interval_seconds, after
        )
    else:
        assert definition.cron_expression is not None  # guaranteed by the model
        candidate = next_cron_occurrence(
            parse_cron(definition.cron_expression),
            zone_for(definition.timezone),
            after,
        )
    if candidate is not None and definition.end_at is not None:
        if candidate > definition.end_at.astimezone(UTC):
            return None
    return candidate


def first_occurrence(definition: ScheduleDefinition, at: datetime) -> datetime | None:
    """Return the first occurrence at or after ``at`` (inclusive).

    Distinct from :func:`next_occurrence`, which is strictly after. Creating a
    schedule uses this so an occurrence exactly at ``start_at``/now is not
    skipped, while advancing a cursor uses the strict form so a consumed instant
    is never re-derived.
    """
    if at.tzinfo is None or at.utcoffset() is None:
        raise ScheduleDefinitionError("'at' must be a timezone-aware instant")
    aligned = at.astimezone(UTC)
    candidate: datetime | None
    if definition.kind is ScheduleKind.ONE_TIME:
        candidate = definition.start_at.astimezone(UTC)
        if candidate < aligned:
            candidate = None
    elif definition.kind is ScheduleKind.INTERVAL:
        assert definition.interval_seconds is not None
        seconds = definition.interval_seconds
        anchor = definition.start_at.astimezone(UTC)
        gap = (aligned - anchor).total_seconds()
        # ``next_interval_occurrence`` is strict, so an instant already sitting on
        # the grid has to be recognised here to make the lower bound inclusive.
        candidate = (
            aligned
            if gap >= 0 and gap % seconds == 0
            else next_interval_occurrence(anchor, seconds, aligned)
        )
    else:
        assert definition.cron_expression is not None
        expression = parse_cron(definition.cron_expression)
        zone = zone_for(definition.timezone)
        candidate = aligned if expression.matches_local(aligned.astimezone(zone)) else None
        if candidate is None:
            candidate = next_cron_occurrence(expression, zone, aligned)
    if candidate is not None:
        end_at = definition.end_at
        if end_at is not None and candidate > end_at.astimezone(UTC):
            return None
    return candidate


def occurrences_between(
    definition: ScheduleDefinition,
    after: datetime,
    until: datetime,
    *,
    limit: int,
) -> tuple[datetime, ...]:
    """Return up to ``limit`` occurrences in the half-open interval ``(after, until]``.

    Used for bounded catch-up. ``limit`` must be positive; the caller decides how
    many missed occurrences a policy may recover.
    """
    if limit <= 0:
        raise ScheduleDefinitionError("catch-up limit must be positive")
    found: list[datetime] = []
    cursor = after
    while len(found) < limit:
        candidate = next_occurrence(definition, cursor)
        if candidate is None or candidate > until:
            break
        found.append(candidate)
        cursor = candidate
    return tuple(found)
