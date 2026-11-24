import uuid
from datetime import date, datetime, timezone as dt_tz

import pytest

from analytics.models import DailySummary, ProductivityRule
from analytics.rollup import rollup_employee_day, rollup_recent
from monitoring.models import ActivityEvent, Employee, Session, WindowsAccount

pytestmark = pytest.mark.django_db
UTC = dt_tz.utc


@pytest.fixture
def rahim(company, device):
    emp = Employee.objects.create(company=company, name="Rahim")
    wa = WindowsAccount.objects.create(company=company, sid="S-1", username="rahim", employee=emp)
    emp._session = Session.objects.create(
        company=company, device=device, windows_account=wa, client_session_id=uuid.uuid4(),
        started_at=datetime(2026, 11, 23, 0, 0, tzinfo=UTC),
    )
    return emp


def ev(emp, start, end, app="excel.exe", domain="", idle=False):
    return ActivityEvent.objects.create(
        company=emp.company, session=emp._session, employee=emp, event_id=uuid.uuid4(),
        start=start, end=end, app=app, domain=domain, idle=idle,
    )


def utc(h, m=0, d=24):
    return datetime(2026, 11, d, h, m, tzinfo=UTC)


def test_rollup_totals_by_category(rahim, company):
    ProductivityRule.objects.create(company=company, match_type="app", pattern="excel.exe", category="productive")
    ProductivityRule.objects.create(company=company, match_type="domain", pattern="youtube.com", category="unproductive")
    # Asia/Dhaka is UTC+6, so 2026-11-24 local = 2026-11-23 18:00 UTC .. 2026-11-24 18:00 UTC
    ev(rahim, utc(3), utc(4))                                            # 3600 productive
    ev(rahim, utc(4), utc(4, 30), app="chrome.exe", domain="www.youtube.com")  # 1800 unproductive
    ev(rahim, utc(4, 30), utc(4, 40), app="notepad.exe")                 # 600 neutral
    ev(rahim, utc(4, 40), utc(5), idle=True)                             # 1200 idle
    s = rollup_employee_day(rahim, date(2026, 11, 24))
    assert (s.productive_s, s.unproductive_s, s.neutral_s, s.idle_s) == (3600, 1800, 600, 1200)
    assert s.first_activity == utc(3)
    assert s.last_activity == utc(4, 40)
    assert s.top_apps[0] == {"app": "excel.exe", "seconds": 3600}


def test_events_clipped_to_local_day(rahim):
    # 17:50-18:10 UTC straddles local midnight (18:00 UTC) between Nov 24 and Nov 25
    ev(rahim, utc(17, 50), utc(18, 10))
    assert rollup_employee_day(rahim, date(2026, 11, 24)).neutral_s == 600
    assert rollup_employee_day(rahim, date(2026, 11, 25)).neutral_s == 600


def test_rollup_is_upsert(rahim):
    ev(rahim, utc(3), utc(4))
    rollup_employee_day(rahim, date(2026, 11, 24))
    ev(rahim, utc(5), utc(6))
    rollup_employee_day(rahim, date(2026, 11, 24))
    assert DailySummary.objects.count() == 1
    assert DailySummary.objects.get().neutral_s == 7200


def test_empty_day_gives_zero_summary(rahim):
    s = rollup_employee_day(rahim, date(2026, 11, 20))
    assert (s.productive_s, s.neutral_s, s.first_activity) == (0, 0, None)


def test_rollup_recent_covers_today_and_yesterday(rahim):
    ev(rahim, utc(3, d=23), utc(4, d=23))   # local Nov 23
    ev(rahim, utc(3), utc(4))               # local Nov 24
    count = rollup_recent(now=utc(10))      # local Nov 24 16:00
    assert count == 2
    assert set(DailySummary.objects.values_list("date", flat=True)) == {date(2026, 11, 23), date(2026, 11, 24)}


def test_rollup_recent_records_when_it_finished(rahim):
    from django.core.cache import cache

    from analytics.rollup import LAST_ROLLUP_CACHE_KEY

    assert cache.get(LAST_ROLLUP_CACHE_KEY) is None
    finished = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
    rollup_recent(now=finished)
    assert cache.get(LAST_ROLLUP_CACHE_KEY) >= finished
