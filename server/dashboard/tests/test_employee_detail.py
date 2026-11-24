from datetime import date

import pytest

from analytics.models import ProductivityRule
from dashboard.services.days import local_today
from dashboard.tests.helpers import add_event, local

pytestmark = pytest.mark.django_db
PAST = date(2026, 11, 20)


def test_timeline_tab_positions_segments_in_local_time(admin_client, world, company):
    ProductivityRule.objects.create(company=company, match_type="app", pattern="excel.exe", category="productive")
    add_event(world.rahim, local(PAST, 6), local(PAST, 12), app="excel.exe", title="Stock.xlsx")
    add_event(world.rahim, local(PAST, 12), local(PAST, 13), idle=True)
    r = admin_client.get(f"/app/employees/{world.rahim.pk}/?date=2026-11-20")
    assert r.status_code == 200
    html = r.content.decode()
    assert 'class="seg cat-productive" style="left: 25.0%; width: 25.0%"' in html
    assert 'class="seg cat-idle" style="left: 50.0%; width: 4.167%"' in html
    assert "06:00–12:00" in html and "Stock.xlsx" in html
    for label in ("Productive", "Unproductive", "Neutral", "Idle"):
        assert label in html
    assert r.context["prev_day"] == date(2026, 11, 19)
    assert r.context["next_day"] == date(2026, 11, 21)
    assert 'href="?date=2026-11-19"' in html and 'href="?date=2026-11-21"' in html


def test_date_defaults_to_local_today_and_ignores_bad_or_future_dates(admin_client, world, company):
    today = local_today(company)
    for query in ("", "?date=garbage", "?date=2999-01-01"):
        r = admin_client.get(f"/app/employees/{world.rahim.pk}/{query}")
        assert r.context["day"] == today and r.context["next_day"] is None
        assert b'aria-disabled="true"' in r.content


def test_activity_tab_lists_apps_and_domains_for_the_day(admin_client, world):
    add_event(world.rahim, local(PAST, 9), local(PAST, 10), app="chrome.exe", domain="daraz.com.bd")
    add_event(world.rahim, local(PAST, 10), local(PAST, 10, 30), app="excel.exe")
    add_event(world.karim, local(PAST, 9), local(PAST, 12), app="word.exe")
    r = admin_client.get(f"/app/employees/{world.rahim.pk}/activity?date=2026-11-20")
    assert [(row.label, row.seconds) for row in r.context["apps"]] == [("chrome.exe", 3600), ("excel.exe", 1800)]
    assert [(row.label, row.seconds) for row in r.context["domains"]] == [("daraz.com.bd", 3600)]
    html = r.content.decode()
    assert 'data-label="Time"' in html and "1h 00m" in html and "30m" in html
    assert f'href="/app/employees/{world.rahim.pk}/activity?date=2026-11-20" aria-current="page"' in html


def test_other_company_employee_is_404(admin_client, world):
    assert admin_client.get(f"/app/employees/{world.outsider.pk}/").status_code == 404
    assert admin_client.get(f"/app/employees/{world.outsider.pk}/activity").status_code == 404


@pytest.mark.parametrize("value", ["0001-01-01", "2019-12-31", "9999-12-31"])
@pytest.mark.parametrize("tab", ["", "activity", "screenshots"])
def test_dates_outside_the_supported_range_fall_back_to_today(admin_client, world, company, value, tab):
    r = admin_client.get(f"/app/employees/{world.rahim.pk}/{tab}?date={value}")
    assert r.status_code == 200
    assert r.context["day"] == local_today(company)


def test_parse_day_keeps_dates_inside_the_range(company):
    from dashboard.services.days import parse_day

    assert parse_day("2020-01-01", company) == date(2020, 1, 1)
    assert parse_day("0001-01-01", company) == local_today(company)
