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
