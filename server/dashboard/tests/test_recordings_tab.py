from datetime import date

import pytest

from dashboard.tests.helpers import add_video, local

pytestmark = pytest.mark.django_db
PAST = date(2026, 11, 20)


def url(employee, query=""):
    return f"/app/employees/{employee.pk}/recordings{query}"


def test_recordings_tab_lists_the_days_segments_and_plays_the_first(admin_client, world):
    first = add_video(world.rahim, local(PAST, 9), thumb_key="v/a.thumb.jpg")
    second = add_video(world.rahim, local(PAST, 9, 5))
    add_video(world.rahim, local(date(2026, 11, 19), 9))
    r = admin_client.get(url(world.rahim, "?date=2026-11-20"))
    assert r.status_code == 200
    player = r.context["player"]
    assert player.current.pk == first.pk and player.next.pk == second.pk
    assert [s.pk for s in player.monitors[0].segments] == [first.pk, second.pk]
    html = r.content.decode()
    assert f'src="/app/media/video/{first.pk}"' in html
    assert f'poster="/app/media/video/{first.pk}/thumb"' in html
    assert f'src="/app/media/video/{first.pk}/thumb" loading="lazy"' in html
    assert 'class="thumb-placeholder"' in html  # the second segment has no thumbnail yet
    assert f'data-next-url="/app/employees/{world.rahim.pk}/recordings?segment={second.pk}"' in html
    assert f'data-events-url="/app/api/v1/employees/{world.rahim.pk}/recording-events?segment={first.pk}"' in html
    assert "09:00–09:05" in html
    assert f'href="/app/employees/{world.rahim.pk}/recordings?date=2026-11-20" aria-current="page"' in html


def test_speed_buttons_are_rendered(admin_client, world):
    add_video(world.rahim, local(PAST, 9))
    html = admin_client.get(url(world.rahim, "?date=2026-11-20")).content.decode()
    assert 'class="speed" role="group" aria-label="Playback speed"' in html
    for rate in (1, 2, 4, 8, 16):
        assert f'data-speed="{rate}"' in html and f"{rate}×" in html
    assert 'data-speed="1" aria-pressed="true"' in html
    assert 'data-speed="16" aria-pressed="false"' in html


def test_monitor_switch_appears_with_two_monitors(admin_client, world):
    primary = add_video(world.rahim, local(PAST, 9))
    second = add_video(world.rahim, local(PAST, 9, 1), monitor=1)
    html = admin_client.get(url(world.rahim, "?date=2026-11-20")).content.decode()
    assert '<nav class="monitor-switch" aria-label="Monitor">' in html
    seek = f"/app/employees/{world.rahim.pk}/seek?at={int(primary.start.timestamp())}&amp;monitor="
    assert f'href="{seek}1" data-switch-seek>Monitor 2</a>' in html
    assert f'href="{seek}0" data-switch-seek aria-current="true">Monitor 1</a>' in html
    assert second.pk  # reached through the seek view, see test_seek.py


def test_single_monitor_has_no_switch(admin_client, world):
    add_video(world.rahim, local(PAST, 9))
    assert b'class="monitor-switch"' not in admin_client.get(url(world.rahim, "?date=2026-11-20")).content


def test_deep_link_opens_the_segment_on_its_own_day_at_t(admin_client, world):
    add_video(world.rahim, local(PAST, 9))
    wanted = add_video(world.rahim, local(PAST, 9, 5))
    r = admin_client.get(url(world.rahim, f"?segment={wanted.pk}&t=42"))
    assert r.context["day"] == PAST
    assert r.context["player"].current.pk == wanted.pk and r.context["player"].t == 42.0
    assert 'data-t="42.0"' in r.content.decode()


@pytest.mark.parametrize("t", ["abc", "nan", "inf", ""])
def test_bad_start_times_become_zero(admin_client, world, t):
    wanted = add_video(world.rahim, local(PAST, 9))
    assert admin_client.get(url(world.rahim, f"?segment={wanted.pk}&t={t}")).context["player"].t == 0.0


def test_another_employees_or_companys_segment_is_ignored(admin_client, world):
    own = add_video(world.rahim, local(PAST, 9))
    for other in (add_video(world.karim, local(PAST, 9)), add_video(world.outsider, local(PAST, 9))):
        r = admin_client.get(url(world.rahim, f"?segment={other.pk}&date=2026-11-20"))
        assert r.status_code == 200 and r.context["player"].current.pk == own.pk


def test_missing_note_and_empty_day(admin_client, world):
    r = admin_client.get(url(world.rahim, "?date=2026-11-20&missing=1"))
    html = r.content.decode()
    assert r.context["player"] is None
    assert "No recording covers that moment." in html and "No recordings on this day." in html
