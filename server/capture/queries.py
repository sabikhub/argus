from datetime import timedelta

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
