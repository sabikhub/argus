from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from analytics.models import ProductivityRule
from capture.models import VideoSegment
from dashboard.services.recordings import build_player, event_track, group_by_monitor, seek, segment_events
from dashboard.tests.helpers import add_event, add_video, local
from monitoring.models import ActivityEvent

DHAKA = ZoneInfo("Asia/Dhaka")
PAST = date(2026, 11, 20)


def at(hour, minute=0, second=0):
    return datetime(2026, 11, 20, hour, minute, second, tzinfo=DHAKA)


def seg(pk, start, monitor=0, minutes=5):
    return SimpleNamespace(pk=pk, start=start, end=start + timedelta(minutes=minutes), monitor=monitor)


def ev(start, end, app="excel.exe", title="", domain="", idle=False):
    return SimpleNamespace(start=start, end=end, app=app, title=title, domain=domain, idle=idle)


def neutral(app, domain):
    return "neutral"


def test_segments_are_grouped_by_monitor_in_time_order():
    monitors = group_by_monitor([seg(1, at(9, 5)), seg(2, at(9, 0), monitor=1), seg(3, at(9, 0))])
    assert [(m.number, m.label, [s.pk for s in m.segments]) for m in monitors] == [(0, 1, [3, 1]), (1, 2, [2])]


def test_player_defaults_to_the_first_segment_of_the_lowest_monitor():
    player = build_player([seg(1, at(9, 5)), seg(2, at(9, 0), monitor=1), seg(3, at(9, 0))])
    assert player.current.pk == 3 and player.monitor.number == 0
    assert player.prev is None and player.next.pk == 1 and player.t == 0.0
    assert player.duration_s == 300.0


def test_player_opens_the_wanted_segment_with_neighbours_on_the_same_monitor():
    segments = [seg(1, at(9, 0)), seg(2, at(9, 5)), seg(3, at(9, 10)), seg(4, at(9, 5), monitor=1)]
    player = build_player(segments, wanted_pk=2, t=42.5)
    assert (player.current.pk, player.prev.pk, player.next.pk, player.t) == (2, 1, 3, 42.5)


@pytest.mark.parametrize("t,expected", [(-5, 0.0), (999, 300.0), (None, 0.0)])
def test_start_time_is_clamped_to_the_segment(t, expected):
    assert build_player([seg(1, at(9, 0))], wanted_pk=1, t=t).t == expected


def test_start_time_is_ignored_when_the_wanted_segment_is_not_in_the_day():
    assert build_player([seg(1, at(9, 0))], wanted_pk=99, t=60).t == 0.0


def test_monitor_switch_targets_the_segment_covering_the_same_moment():
    segments = [seg(1, at(9, 0)), seg(2, at(9, 5)), seg(3, at(9, 2), monitor=1), seg(4, at(9, 7), monitor=1)]
    player = build_player(segments, wanted_pk=2)
    assert [(s.monitor.number, s.segment.pk, s.current) for s in player.switches] == [(0, 2, True), (1, 3, False)]


def test_monitor_switch_falls_back_to_the_nearest_segment():
    player = build_player([seg(1, at(9, 0)), seg(2, at(12, 0), monitor=1), seg(3, at(10, 0), monitor=1)], wanted_pk=1)
    assert player.switches[1].segment.pk == 3


def test_no_segments_means_no_player():
    assert build_player([]) is None


def test_event_track_clips_to_the_segment_and_gives_offsets():
    track = event_track(
        seg(1, at(9, 0)),
        [
            ev(at(8, 58), at(9, 1), app="chrome.exe", title="Inbox", domain="mail.google.com"),
            ev(at(9, 2), at(9, 2, 30), idle=True),
            ev(at(9, 4), at(9, 9)),
        ],
        neutral,
    )
    assert track == [
        {"offset_s": 0.0, "duration_s": 60.0, "app": "chrome.exe", "title": "Inbox", "domain": "mail.google.com",
         "idle": False, "category": "neutral"},
        {"offset_s": 120.0, "duration_s": 30.0, "app": "excel.exe", "title": "", "domain": "", "idle": True,
         "category": "idle"},
        {"offset_s": 240.0, "duration_s": 60.0, "app": "excel.exe", "title": "", "domain": "", "idle": False,
         "category": "neutral"},
    ]


def test_event_track_skips_events_that_only_touch_the_segment():
    assert event_track(seg(1, at(9, 0)), [ev(at(8, 50), at(9, 0)), ev(at(9, 5), at(9, 6))], neutral) == []


def test_event_track_mixes_time_zones_safely():
    utc_segment = SimpleNamespace(pk=1, start=at(9, 0).astimezone(UTC), end=at(9, 5).astimezone(UTC), monitor=0)
    assert event_track(utc_segment, [ev(at(9, 1), at(9, 2))], neutral)[0]["offset_s"] == 60.0


@pytest.mark.django_db
def test_segment_events_uses_the_department_rules(world, company):
    ProductivityRule.objects.create(
        company=company, department=world.pharmacy, match_type="app", pattern="excel.exe", category="productive"
    )
    video = add_video(world.rahim, local(PAST, 9))
    add_event(world.rahim, local(PAST, 9, 1), local(PAST, 9, 3), app="excel.exe")
    add_event(world.karim, local(PAST, 9, 1), local(PAST, 9, 3), app="excel.exe")
    track = segment_events(world.rahim, video, ActivityEvent.objects.all())
    assert [(e["offset_s"], e["duration_s"], e["category"]) for e in track] == [(60.0, 120.0, "productive")]


@pytest.mark.django_db
def test_seek_uses_the_session_of_the_event_at_that_moment(world):
    first = add_video(world.rahim, local(PAST, 9))
    add_video(world.rahim, local(PAST, 9), monitor=1)
    add_event(world.rahim, local(PAST, 9), local(PAST, 9, 10))
    events = ActivityEvent.objects.filter(employee=world.rahim)
    segments = VideoSegment.objects.filter(employee=world.rahim)
    assert seek(events, segments, local(PAST, 9, 2)) == (first.pk, 120.0)


@pytest.mark.django_db
def test_seek_falls_back_to_the_employees_segment_in_an_activity_gap(world):
    video = add_video(world.rahim, local(PAST, 9), monitor=1)
    events = ActivityEvent.objects.filter(employee=world.rahim)
    segments = VideoSegment.objects.filter(employee=world.rahim)
    assert seek(events, segments, local(PAST, 9) + timedelta(seconds=30)) == (video.pk, 30.0)


@pytest.mark.django_db
def test_seek_without_a_recording_is_none(world):
    add_event(world.rahim, local(PAST, 9), local(PAST, 9, 10))
    events = ActivityEvent.objects.filter(employee=world.rahim)
    segments = VideoSegment.objects.filter(employee=world.rahim)
    assert seek(events, segments, local(PAST, 9, 5)) == (None, None)


@pytest.mark.django_db
def test_seek_fallback_gives_a_shared_boundary_to_the_later_segment(world):
    add_video(world.rahim, local(PAST, 9))
    later = add_video(world.rahim, local(PAST, 9, 5))
    events = ActivityEvent.objects.filter(employee=world.rahim)
    segments = VideoSegment.objects.filter(employee=world.rahim)
    assert seek(events, segments, local(PAST, 9, 5)) == (later.pk, 0.0)
    assert seek(events, segments, local(PAST, 9, 10)) == (None, None)


@pytest.mark.django_db
def test_segment_events_only_come_from_the_segments_session(world):
    import uuid

    from monitoring.models import Session

    video = add_video(world.rahim, local(PAST, 9))
    add_event(world.rahim, local(PAST, 9, 1), local(PAST, 9, 2), app="excel.exe")
    other = Session.objects.create(
        company=world.rahim.company, device=world.rahim.device, windows_account=world.rahim.session.windows_account,
        client_session_id=uuid.uuid4(), started_at=world.rahim.session.started_at,
    )
    ActivityEvent.objects.create(
        company=world.rahim.company, session=other, employee=world.rahim, event_id=uuid.uuid4(),
        start=local(PAST, 9, 1), end=local(PAST, 9, 2), app="outlook.exe",
    )
    track = segment_events(world.rahim, video, ActivityEvent.objects.all())
    assert [e["app"] for e in track] == ["excel.exe"]
