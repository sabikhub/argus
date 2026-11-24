from datetime import date

import pytest
from django.contrib.staticfiles import finders

from dashboard.tests.helpers import add_event, add_video, local

PAST = date(2026, 11, 20)


def seek_url(employee, at):
    return f"/app/employees/{employee.pk}/seek?at={at}"


@pytest.mark.django_db
def test_seek_redirects_to_the_covering_recording(admin_client, world):
    video = add_video(world.rahim, local(PAST, 9))
    add_event(world.rahim, local(PAST, 9), local(PAST, 9, 10))
    r = admin_client.get(seek_url(world.rahim, int(local(PAST, 9, 2).timestamp())))
    assert r.status_code == 302
    assert r.url == f"/app/employees/{world.rahim.pk}/recordings?segment={video.pk}&t=120"


@pytest.mark.django_db
def test_seek_without_a_recording_opens_that_local_day_with_a_note(admin_client, world):
    r = admin_client.get(seek_url(world.rahim, int(local(PAST, 23, 30).timestamp())))
    assert r.status_code == 302
    assert r.url == f"/app/employees/{world.rahim.pk}/recordings?date=2026-11-20&missing=1"


@pytest.mark.django_db
@pytest.mark.parametrize("value", ["", "abc", "1.5", "-1", "99999999999"])
def test_bad_instants_open_the_recordings_tab(admin_client, world, value):
    r = admin_client.get(seek_url(world.rahim, value))
    assert r.status_code == 302 and r.url == f"/app/employees/{world.rahim.pk}/recordings"


@pytest.mark.django_db
def test_timeline_links_segments_to_seek_and_the_bar_carries_the_day(admin_client, world):
    add_event(world.rahim, local(PAST, 6), local(PAST, 12), app="excel.exe")
    html = admin_client.get(f"/app/employees/{world.rahim.pk}/?date=2026-11-20").content.decode()
    start = int(local(PAST, 0).timestamp())
    assert (
        f'data-seek-url="/app/employees/{world.rahim.pk}/seek" data-day-start="{start}" data-day-end="{start + 86400}"'
        in html
    )
    assert f'href="/app/employees/{world.rahim.pk}/seek?at={int(local(PAST, 6).timestamp())}" tabindex="-1"' in html
    assert 'data-label="Recording"' in html and ">Watch</a>" in html


def test_timeline_click_script_uses_the_pointer_position():
    with open(finders.find("dashboard/argus.js"), encoding="utf-8") as fh:
        js = fh.read()
    assert "data-seek-url" in js and "event.detail > 0" in js and "data-day-start" in js


def seek_on(employee, moment, monitor):
    return f"/app/employees/{employee.pk}/seek?at={int(moment.timestamp())}&monitor={monitor}"


def recording(employee, segment, t):
    return f"/app/employees/{employee.pk}/recordings?segment={segment.pk}&t={t}"


@pytest.mark.django_db
def test_seek_on_a_monitor_opens_that_monitors_segment_at_the_moment(admin_client, world):
    add_video(world.rahim, local(PAST, 9))
    second = add_video(world.rahim, local(PAST, 9, 1), monitor=1)
    add_event(world.rahim, local(PAST, 9), local(PAST, 9, 10))
    r = admin_client.get(seek_on(world.rahim, local(PAST, 9, 3), 1))
    assert r.status_code == 302 and r.url == recording(world.rahim, second, 120)


@pytest.mark.django_db
def test_seek_on_a_monitor_without_a_covering_segment_opens_its_nearest_that_day(admin_client, world):
    primary = add_video(world.rahim, local(PAST, 9))
    later = add_video(world.rahim, local(PAST, 9, 20), monitor=1)
    add_video(world.rahim, local(date(2026, 11, 21), 9, 3), monitor=1)  # nearer, but the next day
    assert admin_client.get(seek_on(world.rahim, local(PAST, 9, 3), 1)).url == recording(world.rahim, later, 0)
    earlier = add_video(world.rahim, local(PAST, 8), monitor=2)
    # A segment that ended before the moment opens at its end.
    assert admin_client.get(seek_on(world.rahim, local(PAST, 9, 3), 2)).url == recording(world.rahim, earlier, 300)
    assert admin_client.get(seek_on(world.rahim, local(PAST, 9, 3), 0)).url == recording(world.rahim, primary, 180)


@pytest.mark.django_db
@pytest.mark.parametrize("monitor", ["7", "x", "-1", ""])
def test_seek_on_a_monitor_with_nothing_that_day_or_a_bad_value_seeks_as_before(admin_client, world, monitor):
    primary = add_video(world.rahim, local(PAST, 9))
    r = admin_client.get(seek_on(world.rahim, local(PAST, 9, 3), monitor))
    assert r.url == recording(world.rahim, primary, 180)


@pytest.mark.django_db
def test_seek_on_a_monitor_never_opens_another_employees_segment(admin_client, world):
    add_video(world.karim, local(PAST, 9), monitor=1)
    primary = add_video(world.rahim, local(PAST, 9))
    assert admin_client.get(seek_on(world.rahim, local(PAST, 9, 3), 1)).url == recording(world.rahim, primary, 180)


@pytest.mark.django_db
def test_monitor_switch_links_seek_on_that_monitor_from_the_segment_start(admin_client, world):
    primary = add_video(world.rahim, local(PAST, 9))
    add_video(world.rahim, local(PAST, 9, 1), monitor=1)
    html = admin_client.get(f"/app/employees/{world.rahim.pk}/recordings?date=2026-11-20").content.decode()
    base = f"/app/employees/{world.rahim.pk}/seek?at={int(primary.start.timestamp())}&amp;monitor="
    assert f'href="{base}1" data-switch-seek>Monitor 2</a>' in html
    assert f'href="{base}0" data-switch-seek aria-current="true">Monitor 1</a>' in html


def test_monitor_switch_script_fills_the_moment_from_the_playhead():
    with open(finders.find("dashboard/player.js"), encoding="utf-8") as fh:
        js = fh.read()
    assert "[data-switch-seek]" in js
    assert 'url.searchParams.set("at", String(Math.floor(segmentStart + position())))' in js
