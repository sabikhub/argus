"""Activity queries use a two-sided start bound (events are at most ARGUS_MAX_ACTIVITY_SECONDS long),
so an event that began before a window and ends inside it must still be found."""
from datetime import date, timedelta

import pytest
from django.utils import timezone

from analytics.models import DailySummary
from analytics.rollup import day_bounds, rollup_employee_day, rollup_recent
from dashboard.services.days import local_today
from dashboard.services.durations import durations_by
from dashboard.services.presence import AWAY, ONLINE, presence_for
from dashboard.services.timeline import day_timeline
from dashboard.tests.helpers import add_event
from monitoring.models import ActivityEvent

pytestmark = pytest.mark.django_db
DAY = date(2026, 11, 20)


@pytest.fixture
def straddler(world):
    """Began 10 minutes before the local day, ended 5 minutes into it."""
    start, _ = day_bounds(DAY, world.company.timezone)
    return add_event(world.rahim, start - timedelta(minutes=10), start + timedelta(minutes=5), app="excel.exe")


def test_timeline_finds_an_event_that_started_before_the_day(world, straddler):
    segments = day_timeline(world.rahim, ActivityEvent.objects.all(), DAY).segments
    assert [s.seconds for s in segments] == [300]


def test_durations_find_an_event_that_started_before_the_window(world, straddler):
    start, end = day_bounds(DAY, world.company.timezone)
    assert [(r.label, r.seconds) for r in durations_by("app", ActivityEvent.objects.all(), start, end)] == [
        ("excel.exe", 300)
    ]


def test_rollup_finds_an_event_that_started_before_the_day(world, straddler):
    assert rollup_employee_day(world.rahim, DAY).neutral_s == 300


def test_rollup_recent_finds_an_employee_whose_only_event_started_the_day_before(world):
    now = timezone.now()
    yesterday = local_today(world.company, now) - timedelta(days=1)
    start, _ = day_bounds(yesterday, world.company.timezone)
    add_event(world.rahim, start - timedelta(minutes=10), start + timedelta(minutes=5))
    rollup_recent(now)
    assert DailySummary.objects.get(employee=world.rahim, date=yesterday).neutral_s == 300


def test_presence_finds_an_event_that_started_long_ago(world):
    now = timezone.now()
    add_event(world.rahim, now - timedelta(minutes=14), now - timedelta(seconds=30), app="excel.exe")
    p = presence_for([world.rahim], now)[0]
    assert (p.status, p.app) == (ONLINE, "excel.exe")


def test_connected_without_recent_activity_is_away(world):
    now = timezone.now()
    add_event(world.rahim, now - timedelta(minutes=20), now - timedelta(minutes=6))
    p = presence_for([world.rahim], now)[0]
    assert p.status == AWAY and str(p.status_label) == "Away" and p.app == ""
