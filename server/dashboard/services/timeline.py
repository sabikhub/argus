from dataclasses import dataclass
from datetime import UTC, datetime

from django.utils.translation import gettext_lazy as _

from analytics.classify import Classifier
from analytics.rollup import day_bounds
from monitoring.activity import overlapping

IDLE = "idle"
CATEGORY_LABELS = {
    "productive": _("Productive"),
    "unproductive": _("Unproductive"),
    "neutral": _("Neutral"),
    IDLE: _("Idle"),
}


@dataclass(frozen=True)
class Segment:
    """One activity event on the day bar. left and width are percentages of the local day."""

    left: float
    width: float
    category: str
    seconds: int
    start: datetime
    end: datetime
    app: str
    title: str
    domain: str

    @property
    def label(self):
        return CATEGORY_LABELS[self.category]


@dataclass(frozen=True)
class Timeline:
    segments: list

    @property
    def active(self):
        return [s for s in self.segments if s.category != IDLE]

    @property
    def idle(self):
        return [s for s in self.segments if s.category == IDLE]

    @property
    def active_s(self):
        return sum(s.seconds for s in self.active)

    @property
    def idle_s(self):
        return sum(s.seconds for s in self.idle)


def build_timeline(events, start, end, classify):
    """Lay events out on the day [start, end). Each event is clipped to the day; `classify(app, domain)`
    gives the category of non-idle events. Positions use the real day length, so DST days still add up to 100%.

    All arithmetic is in UTC: subtracting two datetimes that share a zone is wall-clock, which gives 24 h for
    a 23 h or 25 h day.
    """
    start, end = start.astimezone(UTC), end.astimezone(UTC)
    span = (end - start).total_seconds()
    segments = []
    for e in events:
        s, f = max(e.start.astimezone(UTC), start), min(e.end.astimezone(UTC), end)
        if f <= s:
            continue
        segments.append(
            Segment(
                left=round((s - start).total_seconds() * 100 / span, 3),
                width=round((f - s).total_seconds() * 100 / span, 3),
                category=IDLE if e.idle else classify(e.app, e.domain),
                seconds=int((f - s).total_seconds()),
                start=s,
                end=f,
                app=e.app,
                title=e.title,
                domain=e.domain,
            )
        )
    segments.sort(key=lambda seg: seg.start)
    return Timeline(segments)


def day_timeline(employee, events, day):
    """The employee's timeline for one company-local day. `events` must already be scoped."""
    start, end = day_bounds(day, employee.company.timezone)
    rows = (
        overlapping(events.filter(employee=employee), start, end)
        .order_by("start")
        .only("start", "end", "app", "title", "domain", "idle")
    )
    classifier = Classifier(employee.company_id, employee.department_id)
    return build_timeline(rows, start, end, classifier.classify)
