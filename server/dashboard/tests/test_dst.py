"""Days are measured in real (UTC) time: 2026-11-01 in New York has 25 hours, 2026-03-29 in London has 23."""
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from analytics.rollup import day_bounds, rollup_employee_day
from dashboard.services.durations import durations_by
from dashboard.services.timeline import build_timeline
from dashboard.tests.helpers import add_event
from monitoring.models import ActivityEvent

NEW_YORK = ("America/New_York", date(2026, 11, 1), 25)
LONDON = ("Europe/London", date(2026, 3, 29), 23)


def neutral(app, domain):
    return "neutral"


@pytest.mark.parametrize("tz,day,hours", [NEW_YORK, LONDON])
def test_day_bounds_span_the_real_day_length(tz, day, hours):
    start, end = day_bounds(day, tz)
    assert end - start == timedelta(hours=hours)
    assert start == datetime(day.year, day.month, day.day, tzinfo=ZoneInfo(tz))


@pytest.mark.parametrize("tz,day,hours", [NEW_YORK, LONDON])
def test_timeline_positions_use_the_real_day_length(tz, day, hours):
    start, end = day_bounds(day, tz)
    last_hour = datetime(day.year, day.month, day.day, 23, tzinfo=ZoneInfo(tz))
    event = SimpleNamespace(start=last_hour, end=end, app="x", domain="", idle=False, title="")
    whole_day = SimpleNamespace(start=start - timedelta(minutes=1), end=end + timedelta(minutes=1), app="x",
                                domain="", idle=False, title="")
    seg = build_timeline([event], start, end, neutral).segments[0]
    assert seg.left == round((hours - 1) * 100 / hours, 3)
    assert seg.seconds == 3600
    full = build_timeline([whole_day], start, end, neutral).segments[0]
    assert (full.left, full.width, full.seconds) == (0.0, 100.0, hours * 3600)


@pytest.mark.django_db
@pytest.mark.parametrize("tz,day,hours", [NEW_YORK, LONDON])
def test_rollup_and_durations_count_every_real_second(world, tz, day, hours):
    world.company.timezone = tz
    world.company.save()
    start, end = day_bounds(day, tz)
    at = start - timedelta(minutes=5)
    while at < end + timedelta(minutes=5):
        add_event(world.rahim, at, at + timedelta(minutes=15))
        at += timedelta(minutes=15)
    world.rahim.refresh_from_db()
    assert rollup_employee_day(world.rahim, day).neutral_s == hours * 3600
    rows = durations_by("app", ActivityEvent.objects.all(), start, end)
    assert [(r.label, r.seconds) for r in rows] == [("chrome.exe", hours * 3600)]
