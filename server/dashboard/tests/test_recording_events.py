from datetime import date

import pytest

from analytics.models import ProductivityRule
from dashboard.tests.helpers import add_event, add_video, local

pytestmark = pytest.mark.django_db
PAST = date(2026, 11, 20)


def events_url(employee, segment):
    return f"/app/api/v1/employees/{employee.pk}/recording-events?segment={segment.pk}"


def test_events_overlapping_the_segment_come_back_clipped_with_offsets(admin_client, world, company):
    ProductivityRule.objects.create(company=company, match_type="domain", pattern="facebook.com", category="unproductive")
    video = add_video(world.rahim, local(PAST, 9))
    add_event(world.rahim, local(PAST, 8, 58), local(PAST, 9, 1), app="chrome.exe", domain="m.facebook.com", title="Feed")
    add_event(world.rahim, local(PAST, 9, 4), local(PAST, 9, 7), idle=True)
    add_event(world.rahim, local(PAST, 9, 10), local(PAST, 9, 11))  # after the segment
    r = admin_client.get(events_url(world.rahim, video))
    assert r.status_code == 200 and r["Content-Type"] == "application/json"
    assert r.json() == {
        "segment": video.pk,
        "duration_s": 300.0,
        "events": [
            {"offset_s": 0.0, "duration_s": 60.0, "app": "chrome.exe", "title": "Feed", "domain": "m.facebook.com",
             "idle": False, "category": "unproductive"},
            {"offset_s": 240.0, "duration_s": 60.0, "app": "chrome.exe", "title": "", "domain": "", "idle": True,
             "category": "idle"},
        ],
    }


@pytest.mark.parametrize("query", ["", "?segment=", "?segment=abc"])
def test_a_missing_or_malformed_segment_is_404(admin_client, world, query):
    assert admin_client.get(f"/app/api/v1/employees/{world.rahim.pk}/recording-events{query}").status_code == 404


def test_another_employees_segment_is_404(admin_client, world):
    assert admin_client.get(events_url(world.rahim, add_video(world.karim, local(PAST, 9)))).status_code == 404


def test_titles_come_back_as_data_for_textcontent(admin_client, world):
    video = add_video(world.rahim, local(PAST, 9))
    add_event(world.rahim, local(PAST, 9), local(PAST, 9, 1), title="<img src=x onerror=alert(1)>")
    assert admin_client.get(events_url(world.rahim, video)).json()["events"][0]["title"] == "<img src=x onerror=alert(1)>"
