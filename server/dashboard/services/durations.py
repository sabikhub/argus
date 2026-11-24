from dataclasses import dataclass

from django.db.models import DurationField, ExpressionWrapper, F, Sum, Value
from django.db.models.functions import Greatest, Least

from monitoring.activity import overlapping

FIELDS = ("app", "domain")


@dataclass(frozen=True)
class Row:
    """One ranked line: a label, its seconds, and its bar length as a percentage of the largest row."""

    label: str
    seconds: int
    share: float


def with_shares(pairs):
    pairs = [(label, seconds) for label, seconds in pairs if seconds > 0]
    top = max((seconds for _, seconds in pairs), default=0)
    return [Row(label, seconds, round(seconds * 100 / top, 1)) for label, seconds in pairs]


def clipped_duration(start, end):
    """SQL for the part of an activity event inside [start, end), as an interval. Use it on events already
    narrowed with monitoring.activity.overlapping(), so the result is never negative."""
    return ExpressionWrapper(
        Least(F("end"), Value(end)) - Greatest(F("start"), Value(start)), output_field=DurationField()
    )


def durations_by(field, events, start, end, limit=None):
    """Seconds of non-idle activity per app or domain, with each event clipped to [start, end). Largest first.

    `events` must already be scoped. Blank values (no domain) are skipped.
    """
    if field not in FIELDS:
        raise ValueError(f"durations_by field must be one of {FIELDS}, not {field!r}")
    rows = (
        overlapping(events.filter(idle=False), start, end)
        .exclude(**{field: ""})
        .values(field)
        .annotate(total=Sum(clipped_duration(start, end)))
        .order_by("-total", field)
    )
    if limit is not None:
        rows = rows[:limit]
    return with_shares([(r[field], int(r["total"].total_seconds())) for r in rows])
