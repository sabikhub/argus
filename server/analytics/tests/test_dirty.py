import uuid
from datetime import date, datetime, timedelta, timezone as dt_tz
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone

from analytics.dirty import mark_dirty
from analytics.models import DailySummary, DirtyDay
from analytics.rollup import rollup_employee_day, rollup_recent
from monitoring.models import ActivityEvent, Employee, WindowsAccount
from monitoring.services import ingest_batch, map_windows_account

pytestmark = pytest.mark.django_db
UTC = dt_tz.utc
DHAKA = ZoneInfo("Asia/Dhaka")
SID = "S-1-5-21-9-9-9-1001"


def session_data(client_session_id=None):
    return {
        "client_session_id": client_session_id or uuid.uuid4(),
        "sid": SID,
        "username": "rahim",
        "domain": "ESTE",
        "started_at": timezone.now() - timedelta(days=6),
    }


def activity(start, seconds=3600, app="excel.exe"):
    return ("activity", {
        "event_id": uuid.uuid4(), "start": start, "end": start + timedelta(seconds=seconds),
        "app": app, "title": "", "url": "", "idle": False,
    })


def local_noon(days_ago):
    """Noon, company-local (Asia/Dhaka), `days_ago` local days before today."""
    today = timezone.now().astimezone(DHAKA).date()
    return datetime.combine(today - timedelta(days=days_ago), datetime.min.time(), tzinfo=DHAKA) + timedelta(hours=12)


@pytest.fixture
def rahim(company):
    return Employee.objects.create(company=company, name="Rahim")


@pytest.fixture
def mapped(company, rahim):
    return WindowsAccount.objects.create(company=company, sid=SID, username="rahim", domain="ESTE", employee=rahim)


def test_mark_dirty_uses_company_local_dates(company, rahim):
    # 17:00-19:00 UTC on Nov 24 is 23:00 Nov 24 - 01:00 Nov 25 in Dhaka
    mark_dirty(rahim.pk, company, [(datetime(2026, 11, 24, 17, tzinfo=UTC), datetime(2026, 11, 24, 19, tzinfo=UTC))])
    assert set(DirtyDay.objects.values_list("date", flat=True)) == {date(2026, 11, 24), date(2026, 11, 25)}


def test_mark_dirty_end_at_local_midnight_is_exclusive(company, rahim):
    # 17:00-18:00 UTC ends exactly at Dhaka midnight: only Nov 24 is touched
    mark_dirty(rahim.pk, company, [(datetime(2026, 11, 24, 17, tzinfo=UTC), datetime(2026, 11, 24, 18, tzinfo=UTC))])
    assert list(DirtyDay.objects.values_list("date", flat=True)) == [date(2026, 11, 24)]


def test_mark_dirty_is_idempotent_and_rotates_token(company, rahim):
    rng = [(datetime(2026, 11, 24, 3, tzinfo=UTC), datetime(2026, 11, 24, 4, tzinfo=UTC))]
    mark_dirty(rahim.pk, company, rng + rng)
    first = DirtyDay.objects.get().token
    mark_dirty(rahim.pk, company, rng)
    assert DirtyDay.objects.count() == 1
    assert DirtyDay.objects.get().token != first


def test_mark_dirty_caps_absurd_ranges(company, rahim):
    start = datetime(2026, 1, 1, tzinfo=UTC)
    mark_dirty(rahim.pk, company, [(start, start + timedelta(days=3650))])
    assert DirtyDay.objects.count() <= 32


def test_ingest_marks_dirty_days(device, mapped, rahim):
    ingest_batch(device, session_data(), [activity(local_noon(5))])
    assert list(DirtyDay.objects.values_list("employee_id", "date")) == [(rahim.pk, local_noon(5).date())]


def test_ingest_without_employee_marks_nothing(device, company):
    ingest_batch(device, session_data(), [activity(local_noon(5))])
    assert DirtyDay.objects.count() == 0


def test_backlog_day_gets_summary_after_rollup_recent(device, mapped, rahim):
    day = local_noon(5)
    ingest_batch(device, session_data(), [activity(day)])
    rollup_recent()
    summary = DailySummary.objects.get(employee=rahim, date=day.date())
    assert summary.neutral_s == 3600
    assert DirtyDay.objects.count() == 0


def test_rollup_recent_returns_total_including_dirty_days(device, mapped, rahim):
    ingest_batch(device, session_data(), [activity(local_noon(5)), activity(local_noon(4))])
    assert rollup_recent() == 2


def test_dirty_day_re_marked_during_rollup_survives(device, mapped, rahim, monkeypatch):
    """A marker that lands while a day is being rolled up must not be lost."""
    ingest_batch(device, session_data(), [activity(local_noon(5))])
    import analytics.rollup as rollup_mod

    real = rollup_mod.rollup_employee_day

    def rollup_then_remark(employee, day):
        summary = real(employee, day)
        mark_dirty(employee.pk, employee.company, [(local_noon(5), local_noon(5) + timedelta(minutes=1))])
        return summary

    monkeypatch.setattr(rollup_mod, "rollup_employee_day", rollup_then_remark)
    rollup_recent()
    assert DirtyDay.objects.filter(employee=rahim, date=local_noon(5).date()).exists()


def test_remap_updates_old_and_new_employees_past_summaries(device, company, mapped, rahim):
    day = local_noon(5)
    ingest_batch(device, session_data(), [activity(day)])
    rollup_recent()
    assert DailySummary.objects.get(employee=rahim, date=day.date()).neutral_s == 3600

    karim = Employee.objects.create(company=company, name="Karim")
    map_windows_account(mapped, karim)
    assert set(DirtyDay.objects.values_list("employee_id", "date")) == {
        (rahim.pk, day.date()), (karim.pk, day.date())
    }
    rollup_recent()
    assert DailySummary.objects.get(employee=rahim, date=day.date()).neutral_s == 0
    assert DailySummary.objects.get(employee=karim, date=day.date()).neutral_s == 3600
    assert DirtyDay.objects.count() == 0


def test_unmap_marks_old_employee(device, mapped, rahim):
    ingest_batch(device, session_data(), [activity(local_noon(3))])
    DirtyDay.objects.all().delete()
    map_windows_account(mapped, None)
    assert list(DirtyDay.objects.values_list("employee_id", flat=True)) == [rahim.pk]
