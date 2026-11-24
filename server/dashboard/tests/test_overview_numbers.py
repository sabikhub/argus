from datetime import date, datetime, timedelta, timezone as dt_tz

import pytest
from django.utils import timezone

from alerts.models import Alert
from analytics.models import DailySummary
from analytics.rollup import day_bounds
from dashboard.services.days import local_today, parse_day
from dashboard.services.durations import Row, durations_by, with_shares
from dashboard.services.overview import day_totals, merged_top_apps, recent_alerts
from dashboard.tests.helpers import add_event, add_summary
from monitoring.models import ActivityEvent

pytestmark = pytest.mark.django_db
DAY = date(2026, 11, 20)


def test_day_totals(world):
    add_summary(world.rahim, DAY, productive_s=3600, unproductive_s=600, neutral_s=300, idle_s=120)
    add_summary(world.karim, DAY, productive_s=1800, idle_s=60)
    add_summary(world.karim, DAY - timedelta(days=1), productive_s=9999)
    assert day_totals(DailySummary.objects.filter(date=DAY)) == {
        "productive_s": 5400, "unproductive_s": 600, "neutral_s": 300, "idle_s": 180,
    }
    assert day_totals(DailySummary.objects.none()) == {
        "productive_s": 0, "unproductive_s": 0, "neutral_s": 0, "idle_s": 0,
    }


def test_merged_top_apps(world):
    add_summary(world.rahim, DAY, top_apps=[{"app": "chrome.exe", "seconds": 600}, {"app": "excel.exe", "seconds": 300}])
    add_summary(world.karim, DAY, top_apps=[{"app": "chrome.exe", "seconds": 100}, {"app": "word.exe", "seconds": 900}])
    rows = merged_top_apps(DailySummary.objects.filter(date=DAY), limit=2)
    assert rows == [Row("word.exe", 900, 100.0), Row("chrome.exe", 700, 77.8)]


def test_durations_clip_to_the_day_and_skip_idle_and_blank(world):
    start, end = day_bounds(DAY, "Asia/Dhaka")
    # Began before the day (events are at most 15 min long), so only 5 minutes count.
    add_event(world.rahim, start - timedelta(minutes=10), start + timedelta(minutes=5), domain="youtube.com")
    add_event(world.rahim, start + timedelta(hours=9), start + timedelta(hours=10), domain="daraz.com.bd")
    add_event(world.karim, start + timedelta(hours=9), start + timedelta(hours=9, minutes=20), domain="youtube.com")
    add_event(world.karim, start + timedelta(hours=11), start + timedelta(hours=12), domain="youtube.com", idle=True)
    add_event(world.karim, start + timedelta(hours=12), start + timedelta(hours=13), app="excel.exe")
    add_event(world.karim, end - timedelta(minutes=10), end + timedelta(hours=2), domain="facebook.com")
    events = ActivityEvent.objects.all()

    domains = durations_by("domain", events, start, end)
    assert [(r.label, r.seconds) for r in domains] == [
        ("daraz.com.bd", 3600), ("youtube.com", 1500), ("facebook.com", 600),
    ]
    assert [r.label for r in durations_by("domain", events, start, end, limit=1)] == ["daraz.com.bd"]
    apps = durations_by("app", events, start, end)
    assert [(r.label, r.seconds) for r in apps] == [("chrome.exe", 5700), ("excel.exe", 3600)]
    with pytest.raises(ValueError):
        durations_by("title", events, start, end)


def test_recent_alerts_newest_first_and_limited(world, company):
    now = timezone.now()
    for i in range(12):
        Alert.objects.create(
            company=company, type="tamper", severity="high", dedupe_key=f"k{i}",
            employee=world.rahim, created_at=now - timedelta(minutes=i),
        )
    alerts = recent_alerts(Alert.objects.all())
    assert len(alerts) == 10
    assert alerts[0].dedupe_key == "k0" and alerts[-1].dedupe_key == "k9"


def test_with_shares_drops_zero_and_scales_to_the_largest():
    assert with_shares([("a", 50), ("b", 0), ("c", 200)]) == [Row("a", 50, 25.0), Row("c", 200, 100.0)]
    assert with_shares([]) == []


def test_local_today_and_parse_day(company):
    now = datetime(2026, 11, 24, 19, 0, tzinfo=dt_tz.utc)  # 01:00 on the 25th in Dhaka
    assert local_today(company, now) == date(2026, 11, 25)
    assert parse_day("2026-11-20", company, now) == date(2026, 11, 20)
    assert parse_day("", company, now) == date(2026, 11, 25)
    assert parse_day(None, company, now) == date(2026, 11, 25)
    assert parse_day("nonsense", company, now) == date(2026, 11, 25)
    assert parse_day("2027-01-01", company, now) == date(2026, 11, 25)
