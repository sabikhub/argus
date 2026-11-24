import math
from datetime import UTC, datetime
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET

from analytics.rollup import day_bounds
from capture.models import VideoSegment
from dashboard.scoping import get_scoped_or_404, scoped
from dashboard.services.recordings import (
    SPEEDS,
    build_player,
    seconds_between,
    seek,
    seek_on_monitor,
    segment_events,
)
from dashboard.views.employees import employee_or_404, tab_context
from monitoring.models import ActivityEvent

# 2100-01-01: anything later is not a real capture time.
LATEST_INSTANT = 4102444800


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _seconds(value):
    """`?t=` as finite seconds, else 0."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) else 0.0


def employee_recordings(request, pk):
    """The day's segments per monitor and a player.

    `?segment=<pk>&t=<s>` opens that segment at t seconds and shows the segment's own local day. A segment
    of another employee, or outside the viewer's scope, is ignored and the day's first segment plays.
    A day's segments are the ones that start in it.
    """
    employee = employee_or_404(request, pk)
    segments = scoped(VideoSegment.objects.filter(employee=employee), request)
    wanted_pk = _int(request.GET.get("segment"))
    wanted = segments.filter(pk=wanted_pk).first() if wanted_pk is not None else None
    wanted_day = wanted.start.astimezone(ZoneInfo(request.company.timezone)).date() if wanted else None
    day, context = tab_context(request, employee, "recordings", wanted_day)
    start, end = day_bounds(day, request.company.timezone)
    day_segments = segments.filter(start__gte=start, start__lt=end).only("pk", "start", "end", "monitor", "thumb_key")
    context.update(
        player=build_player(list(day_segments), wanted.pk if wanted else None, _seconds(request.GET.get("t"))),
        speeds=SPEEDS,
        missing=request.GET.get("missing") == "1",
        autoplay=request.GET.get("autoplay") == "1",
    )
    return render(request, "dashboard/employees/recordings.html", context)


@require_GET
def recording_events(request, pk):
    """JSON event track of one segment: the activity events overlapping it, as offsets from its start."""
    employee = employee_or_404(request, pk)
    segment_pk = _int(request.GET.get("segment"))
    if segment_pk is None:
        raise Http404
    segment = get_scoped_or_404(VideoSegment.objects.filter(employee=employee), request, pk=segment_pk)
    return JsonResponse(
        {
            "segment": segment.pk,
            "duration_s": seconds_between(segment.start, segment.end),
            "events": segment_events(employee, segment, scoped(ActivityEvent.objects.all(), request)),
        }
    )


def _instant(value):
    """`?at=` as whole unix seconds, as an aware UTC datetime; None if missing, malformed or out of range."""
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        return None
    if not 0 <= seconds <= LATEST_INSTANT:
        return None
    return datetime.fromtimestamp(seconds, UTC)


@require_GET
def employee_seek(request, pk):
    """Timeline click: a 302 to the recording covering `?at=`, or to that local day's recordings with a note.

    `&monitor=<n>` (the player's monitor switch) prefers that monitor: its segment covering `at`, else its
    nearest segment that local day, else the plain seek.
    """
    employee = employee_or_404(request, pk)
    url = reverse("dashboard:employee_recordings", args=[employee.pk])
    at = _instant(request.GET.get("at"))
    if at is None:
        return redirect(url)
    events = scoped(ActivityEvent.objects.filter(employee=employee), request)
    segments = scoped(VideoSegment.objects.filter(employee=employee), request)
    day = at.astimezone(ZoneInfo(request.company.timezone)).date()
    segment_pk = None
    monitor = _int(request.GET.get("monitor"))
    if monitor is not None and monitor >= 0:
        segment_pk, offset = seek_on_monitor(events, segments, at, monitor, *day_bounds(day, request.company.timezone))
    if segment_pk is None:
        segment_pk, offset = seek(events, segments, at)
    if segment_pk is None:
        return redirect(f"{url}?{urlencode({'date': day.isoformat(), 'missing': 1})}")
    return redirect(f"{url}?{urlencode({'segment': segment_pk, 't': int(offset)})}")
