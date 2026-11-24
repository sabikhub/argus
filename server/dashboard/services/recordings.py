"""Recordings tab: the day's video segments per monitor, where the player is, and the event track under it."""
from dataclasses import dataclass
from datetime import UTC, timedelta

from analytics.classify import Classifier
from capture.queries import VIDEO_ORDER, video_at
from dashboard.services.timeline import IDLE
from monitoring.activity import overlapping

SPEEDS = (1, 2, 4, 8, 16)


def seconds_between(a, b):
    """Real seconds from a to b, whatever their time zones."""
    return (b.astimezone(UTC) - a.astimezone(UTC)).total_seconds()


@dataclass(frozen=True)
class Monitor:
    number: int  # as stored: 0 is the primary screen
    segments: list

    @property
    def label(self):
        return self.number + 1


@dataclass(frozen=True)
class Switch:
    """One button of the monitor switch: the segment to open on that monitor, and whether it is playing."""

    monitor: Monitor
    segment: object
    current: bool


@dataclass(frozen=True)
class Player:
    monitors: list
    monitor: Monitor
    current: object
    prev: object
    next: object
    switches: list
    t: float  # start position, seconds from the segment start

    @property
    def duration_s(self):
        return seconds_between(self.current.start, self.current.end)


def group_by_monitor(segments):
    """[Monitor] in monitor order, each with its segments in start order."""
    by_number = {}
    for segment in sorted(segments, key=lambda s: (s.monitor, s.start, s.pk)):
        by_number.setdefault(segment.monitor, []).append(segment)
    return [Monitor(number, items) for number, items in by_number.items()]


def _switch_target(monitor, moment):
    covering = [s for s in monitor.segments if s.start <= moment < s.end]
    if covering:
        return covering[0]
    return min(monitor.segments, key=lambda s: abs(seconds_between(s.start, moment)))


def build_player(segments, wanted_pk=None, t=0.0):
    """Where the player is, or None when there is nothing to play.

    Plays the wanted segment if it is in `segments`, else the first segment of the lowest monitor. `t` applies
    only to the wanted segment and is clamped to its length. Prev and next stay on the same monitor.
    """
    monitors = group_by_monitor(segments)
    if not monitors:
        return None
    chosen = next(((m, s) for m in monitors for s in m.segments if s.pk == wanted_pk), None)
    monitor, current = chosen or (monitors[0], monitors[0].segments[0])
    index = monitor.segments.index(current)
    duration = seconds_between(current.start, current.end)
    start_at = min(max(float(t or 0), 0.0), duration) if chosen else 0.0
    switches = [
        Switch(m, current if m is monitor else _switch_target(m, current.start), m is monitor) for m in monitors
    ]
    return Player(
        monitors=monitors,
        monitor=monitor,
        current=current,
        prev=monitor.segments[index - 1] if index > 0 else None,
        next=monitor.segments[index + 1] if index + 1 < len(monitor.segments) else None,
        switches=switches,
        t=start_at,
    )


def event_track(segment, events, classify):
    """Events overlapping the segment, clipped to it, as offsets in seconds from its start. In time order.

    `classify(app, domain)` gives the category of non-idle events.
    """
    seg_start, seg_end = segment.start.astimezone(UTC), segment.end.astimezone(UTC)
    track = []
    for e in events:
        s, f = max(e.start.astimezone(UTC), seg_start), min(e.end.astimezone(UTC), seg_end)
        if f <= s:
            continue
        track.append(
            {
                "offset_s": round((s - seg_start).total_seconds(), 1),
                "duration_s": round((f - s).total_seconds(), 1),
                "app": e.app,
                "title": e.title,
                "domain": e.domain,
                "idle": e.idle,
                "category": IDLE if e.idle else classify(e.app, e.domain),
            }
        )
    track.sort(key=lambda item: item["offset_s"])
    return track


def segment_events(employee, segment, events):
    """The event track for one of the employee's segments. `events` must already be scoped.

    Only the segment's own Windows session: the same employee may be signed in elsewhere at the same time.
    """
    rows = (
        overlapping(events.filter(employee=employee, session_id=segment.session_id), segment.start, segment.end)
        .order_by("start")
        .only("start", "end", "app", "title", "domain", "idle")
    )
    return event_track(segment, rows, Classifier(employee.company_id, employee.department_id).classify)


def seek(events, segments, at):
    """(segment pk, offset seconds) of the recording at the instant `at`, or (None, None).

    The Windows session comes from the employee's activity event at that moment, and video_at() picks that
    session's lowest monitor. With no event at `at` (a gap in activity), the employee's own segment covering
    `at` is used. Both querysets must already be scoped and filtered to the employee.
    """
    event = overlapping(events, at, at + timedelta(seconds=1)).order_by("-start").only("session_id").first()
    if event is not None:
        pk, offset = video_at(event.session_id, at)
        if pk is not None:
            return pk, offset
    segment = segments.filter(start__lte=at, end__gt=at).order_by(*VIDEO_ORDER).only("pk", "start").first()
    if segment is None:
        return None, None
    return segment.pk, seconds_between(segment.start, at)


def seek_on_monitor(events, segments, at, monitor, day_start, day_end):
    """(segment pk, offset seconds) on one monitor at the instant `at`, for the monitor switch; or (None, None).

    The monitor's segment covering `at` (in the session of the activity event at that moment if it has one),
    else the monitor's segment of the day [day_start, day_end) whose start is nearest `at`, with the offset
    clamped to that segment. Both querysets must already be scoped and filtered to the employee.
    """
    on_monitor = segments.filter(monitor=monitor)
    covering = on_monitor.filter(start__lte=at, end__gt=at).order_by("-start").only("pk", "start")
    event = overlapping(events, at, at + timedelta(seconds=1)).order_by("-start").only("session_id").first()
    segment = covering.filter(session_id=event.session_id).first() if event is not None else None
    segment = segment or covering.first()
    if segment is not None:
        return segment.pk, seconds_between(segment.start, at)
    day = on_monitor.filter(start__gte=day_start, start__lt=day_end).only("pk", "start", "end")
    segment = min(day, key=lambda s: (abs(seconds_between(s.start, at)), s.start), default=None)
    if segment is None:
        return None, None
    return segment.pk, min(max(seconds_between(segment.start, at), 0.0), seconds_between(segment.start, segment.end))
