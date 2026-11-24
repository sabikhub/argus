from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from analytics.models import ProductivityRule
from analytics.rollup import day_bounds
from dashboard.services.timeline import build_timeline, day_timeline
from dashboard.tests.helpers import add_event
from monitoring.models import ActivityEvent

DHAKA = ZoneInfo("Asia/Dhaka")
DAY = date(2026, 11, 24)
START, END = day_bounds(DAY, "Asia/Dhaka")


def at(hour, minute=0, day=24):
    return datetime(2026, 11, day, hour, minute, tzinfo=DHAKA)


def ev(start, end, app="excel.exe", domain="", idle=False, title=""):
    return SimpleNamespace(start=start, end=end, app=app, domain=domain, idle=idle, title=title)


def neutral(app, domain):
    return "neutral"


def test_segment_is_positioned_as_percent_of_the_local_day():
    seg = build_timeline([ev(at(6), at(12))], START, END, neutral).segments[0]
    assert (seg.left, seg.width, seg.category, seg.seconds) == (25.0, 25.0, "neutral", 21600)


def test_event_from_before_midnight_is_clipped_to_the_day_start():
    seg = build_timeline([ev(at(23, 30, day=23), at(0, 30))], START, END, neutral).segments[0]
    assert (seg.left, seg.width, seg.seconds) == (0.0, 2.083, 1800)
    assert seg.start == START


def test_event_past_midnight_is_clipped_to_the_day_end():
    seg = build_timeline([ev(at(23), at(1, day=25))], START, END, neutral).segments[0]
    assert (seg.left, seg.width, seg.seconds) == (95.833, 4.167, 3600)
    assert seg.end == END


def test_events_outside_the_day_or_empty_are_dropped():
    events = [ev(at(22, day=23), at(23, day=23)), ev(at(9), at(9)), ev(at(1, day=25), at(2, day=25))]
    assert build_timeline(events, START, END, neutral).segments == []


def test_idle_is_its_own_lane_and_categories_come_from_the_classifier():
    def classify(app, domain):
        return "unproductive" if domain == "youtube.com" else "productive"

    events = [
        ev(at(11), at(11, 15), app="chrome.exe", domain="youtube.com"),
        ev(at(9), at(10)),
        ev(at(10), at(10, 30), idle=True),
    ]
    timeline = build_timeline(events, START, END, classify)
    assert [s.start for s in timeline.segments] == [at(9), at(10), at(11)]
    assert [s.category for s in timeline.active] == ["productive", "unproductive"]
    assert [s.category for s in timeline.idle] == ["idle"]
    assert (timeline.active_s, timeline.idle_s) == (4500, 1800)
    assert str(timeline.idle[0].label) == "Idle"


@pytest.mark.django_db
def test_day_timeline_uses_the_employees_department_rules(world, company):
    ProductivityRule.objects.create(
        company=company, department=world.pharmacy, match_type="app", pattern="excel.exe", category="productive"
    )
    ProductivityRule.objects.create(company=company, match_type="app", pattern="excel.exe", category="unproductive")
    add_event(world.rahim, at(9), at(10), app="excel.exe")
    add_event(world.karim, at(9), at(10), app="excel.exe")
    add_event(world.rahim, at(9, day=23), at(10, day=23), app="excel.exe")
    events = ActivityEvent.objects.all()
    assert [s.category for s in day_timeline(world.rahim, events, DAY).segments] == ["productive"]
    assert [s.category for s in day_timeline(world.karim, events, DAY).segments] == ["unproductive"]
