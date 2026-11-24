from datetime import date

import pytest
from django.contrib.staticfiles import finders

from dashboard.tests.helpers import add_video, local

PAST = date(2026, 11, 20)
# DOM APIs that parse HTML strings. Captured titles must never reach one of them.
HTML_SINKS = ("innerHTML", "outerHTML", "insertAdjacentHTML")


def _static(name):
    with open(finders.find(name), encoding="utf-8") as fh:
        return fh.read()


@pytest.mark.django_db
def test_player_script_is_served_and_loaded_only_on_recordings(admin_client, world):
    assert finders.find("dashboard/player.js")
    add_video(world.rahim, local(PAST, 9))
    recordings = admin_client.get(f"/app/employees/{world.rahim.pk}/recordings?date=2026-11-20").content
    assert b'<script src="/static/dashboard/player.js" defer></script>' in recordings
    assert b"player.js" not in admin_client.get(f"/app/employees/{world.rahim.pk}/").content


def test_player_script_never_builds_html_from_strings():
    js = _static("dashboard/player.js")
    for sink in HTML_SINKS:
        assert sink not in js
    assert "textContent" in js and "createElement" in js


def test_player_script_handles_speed_seek_switch_and_auto_advance():
    js = _static("dashboard/player.js")
    for needle in (
        "[data-speed]", "playbackRate", "sessionStorage", "currentTime", '"timeupdate"', '"ended"', "data-next-url",
        "autoplay=1", "data-switch-start", "scrollLeft", '"error"', "data-events-url",
    ):
        assert needle in js, needle
