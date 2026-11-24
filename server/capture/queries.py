from datetime import timedelta

from django.db.models import Q

from capture.models import Screenshot, VideoSegment

SCREENSHOT_WINDOW = timedelta(seconds=120)
# Which segment wins when several cover an instant: the lowest monitor, then the latest start.
VIDEO_ORDER = ("monitor", "-start")


def nearest_screenshot(session_id, at, window=SCREENSHOT_WINDOW):
    """pk of the screenshot in this session closest to `at` (any monitor), or None if none is within `window`."""
    shots = Screenshot.objects.filter(session_id=session_id)
    before = shots.filter(taken_at__lte=at, taken_at__gte=at - window).order_by("-taken_at", "monitor").first()
    after = shots.filter(taken_at__gt=at, taken_at__lte=at + window).order_by("taken_at", "monitor").first()
    candidates = [s for s in (before, after) if s is not None]
    if not candidates:
        return None
    return min(candidates, key=lambda s: abs((s.taken_at - at).total_seconds())).pk


def video_at(session_id, at):
    """(segment pk, offset seconds) of the lowest-numbered monitor's segment covering `at`, else (None, None).

    A segment covers [start, end): where two segments meet, the instant belongs to the later one, and the end
    of the last segment is not covered. On one monitor, overlapping segments resolve to the latest start.
    """
    seg = (
        VideoSegment.objects.filter(session_id=session_id, start__lte=at, end__gt=at)
        .order_by(*VIDEO_ORDER)
        .only("pk", "start")
        .first()
    )
    if seg is None:
        return None, None
    return seg.pk, (at - seg.start).total_seconds()


def _windows(points, window):
    """[(session_id, lo, hi)]: each session's instants ± `window`, merged where they overlap."""
    by_session = {}
    for session_id, at in points:
        by_session.setdefault(session_id, []).append(at)
    spans = []
    for session_id, moments in by_session.items():
        moments.sort()
        lo = hi = moments[0]
        for at in moments[1:]:
            if at - hi > 2 * window:
                spans.append((session_id, lo - window, hi + window))
                lo = at
            hi = at
        spans.append((session_id, lo - window, hi + window))
    return spans


def _rows_by_session(model, points, window, span_filter, fields):
    """One query: the rows of `model` in each session's merged spans around its instants, grouped by session.

    Spans are the instants ± `window`, merged per session when they overlap, so a few hits months apart
    never load the months in between.
    """
    q = Q()
    for session_id, lo, hi in _windows(points, window):
        q |= Q(session_id=session_id, **span_filter(lo, hi))
    grouped = {}
    for row in model.objects.filter(q).values(*fields):
        grouped.setdefault(row["session_id"], []).append(row)
    return grouped


def nearest_screenshots(points, window=SCREENSHOT_WINDOW):
    """nearest_screenshot() for each (session_id, at) in `points`, in order, with one query."""
    if not points:
        return []
    shots = _rows_by_session(
        Screenshot, points, window, lambda lo, hi: {"taken_at__gte": lo, "taken_at__lte": hi},
        ("pk", "session_id", "taken_at", "monitor"),
    )
    out = []
    for session_id, at in points:
        rows = shots.get(session_id, ())
        # Same picks as nearest_screenshot(): the latest at or before `at` (lowest monitor), the earliest after
        # it (lowest monitor), then the closer of the two, the earlier one on a tie.
        before = min(
            (r for r in rows if at - window <= r["taken_at"] <= at),
            key=lambda r: (at - r["taken_at"], r["monitor"]), default=None,
        )
        after = min(
            (r for r in rows if at < r["taken_at"] <= at + window),
            key=lambda r: (r["taken_at"] - at, r["monitor"]), default=None,
        )
        candidates = [r for r in (before, after) if r is not None]
        out.append(
            min(candidates, key=lambda r: abs((r["taken_at"] - at).total_seconds()))["pk"] if candidates else None
        )
    return out


def videos_at(points):
    """video_at() for each (session_id, at) in `points`, in order, with one query."""
    if not points:
        return []
    segments = _rows_by_session(
        VideoSegment, points, timedelta(0), lambda lo, hi: {"start__lte": hi, "end__gt": lo},
        ("pk", "session_id", "start", "end", "monitor"),
    )
    out = []
    for session_id, at in points:
        # VIDEO_ORDER: the lowest monitor, then the latest start.
        seg = min(
            (r for r in segments.get(session_id, ()) if r["start"] <= at < r["end"]),
            key=lambda r: (r["monitor"], -r["start"].timestamp()), default=None,
        )
        out.append((None, None) if seg is None else (seg["pk"], (at - seg["start"]).total_seconds()))
    return out
