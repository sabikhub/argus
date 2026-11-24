import uuid
from datetime import date, datetime, timedelta, timezone as dt_tz
from unittest import mock

import pytest
from django.utils import timezone

from alerts import engine
from alerts.models import Alert, AlertRule
from analytics.models import DailySummary
from devices.models import Device
from monitoring.models import Employee, Session

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def no_email():
    with mock.patch("alerts.engine._queue_notification"):
        yield


def go_quiet(device, minutes_ago, now):
    Device.objects.filter(pk=device.pk).update(status=Device.Status.ONLINE, last_seen=now - timedelta(minutes=minutes_ago))


def test_offline_with_open_session_alerts_once_per_outage(agent_session, device, company):
    rahim = Employee.objects.create(company=company, name="Rahim")
    agent_session.windows_account.employee = rahim
    agent_session.windows_account.save()
    now = timezone.now()
    go_quiet(device, 15, now)

    assert engine.check_offline(now) == 1
    assert engine.check_offline(now + timedelta(minutes=2)) == 0
    alert = Alert.objects.get()
    assert (alert.type, alert.device_id, alert.employee) == ("device_offline", device.pk, rahim)
    device.refresh_from_db()
    assert device.status == Device.Status.OFFLINE

    go_quiet(device, 12, now + timedelta(hours=1))  # came back, then went quiet again: a new outage
    assert engine.check_offline(now + timedelta(hours=1)) == 1


def test_not_offline_yet(agent_session, device):
    now = timezone.now()
    go_quiet(device, 5, now)
    assert engine.check_offline(now) == 0


def test_clean_shutdown_does_not_alert(agent_session, device):
    now = timezone.now()
    Session.objects.filter(pk=agent_session.pk).update(ended_at=now - timedelta(minutes=16))
    go_quiet(device, 15, now)
    assert engine.check_offline(now) == 0


def test_rule_without_session_requirement_alerts(device, company):
    AlertRule.objects.filter(company=company, type="device_offline").update(params={"minutes": 10, "only_open_session": False})
    now = timezone.now()
    go_quiet(device, 15, now)
    assert engine.check_offline(now) == 1


def test_long_dead_and_revoked_devices_ignored(agent_session, device):
    now = timezone.now()
    go_quiet(device, 60 * 48, now)
    assert engine.check_offline(now) == 0
    go_quiet(device, 15, now)
    Device.objects.filter(pk=device.pk).update(revoked=True)
    assert engine.check_offline(now) == 0


def test_status_flips_offline_even_without_rules(device, company):
    AlertRule.objects.filter(company=company).delete()
    now = timezone.now()
    go_quiet(device, 6, now)
    engine.check_offline(now)
    device.refresh_from_db()
    assert device.status == Device.Status.OFFLINE


def summary(employee, day, unproductive_s):
    return DailySummary.objects.create(
        company=employee.company, employee=employee, date=day, unproductive_s=unproductive_s
    )


def test_unproductive_over_alerts_once_per_day(company):
    rahim = Employee.objects.create(company=company, name="Rahim")
    AlertRule.objects.create(company=company, name="slack", type="unproductive_over", params={"minutes": 60})
    now = datetime(2026, 11, 24, 8, 0, tzinfo=dt_tz.utc)  # 14:00 in Dhaka
    summary(rahim, date(2026, 11, 24), 59 * 60)
    assert engine.check_unproductive(now) == 0
    DailySummary.objects.filter(employee=rahim).update(unproductive_s=61 * 60)
    assert engine.check_unproductive(now) == 1
    assert engine.check_unproductive(now) == 0
    alert = Alert.objects.get()
    assert alert.employee == rahim and alert.details == {"date": "2026-11-24", "unproductive_minutes": 61, "limit_minutes": 60}


def test_unproductive_uses_company_local_day(company):
    rahim = Employee.objects.create(company=company, name="Rahim")
    AlertRule.objects.create(company=company, name="slack", type="unproductive_over", params={"minutes": 60})
    summary(rahim, date(2026, 11, 24), 2 * 3600)
    # 19:30 UTC on the 23rd is already 01:30 on the 24th in Dhaka
    assert engine.check_unproductive(datetime(2026, 11, 23, 19, 30, tzinfo=dt_tz.utc)) == 1


def test_beat_schedule_has_alert_jobs():
    from argus.celery import app

    tasks = {e["task"] for e in app.conf.beat_schedule.values()}
    assert {"alerts.tasks.check_offline", "alerts.tasks.check_unproductive", "alerts.tasks.evaluate_recent"} <= tasks


def test_offline_alert_records_open_session_and_follows_remap(agent_session, device, company):
    from monitoring.services import map_windows_account

    now = timezone.now()
    go_quiet(device, 15, now)
    engine.check_offline(now)
    alert = Alert.objects.get()
    assert alert.session_id == agent_session.pk and alert.employee is None
    rahim = Employee.objects.create(company=company, name="Rahim")
    map_windows_account(agent_session.windows_account, rahim)
    alert.refresh_from_db()
    assert alert.employee == rahim


def test_offline_alert_without_open_session_has_no_session(device, company):
    AlertRule.objects.filter(company=company, type="device_offline").update(params={"minutes": 10, "only_open_session": False})
    now = timezone.now()
    go_quiet(device, 15, now)
    engine.check_offline(now)
    assert Alert.objects.get().session_id is None


def test_corrupted_offline_rule_does_not_stop_other_companies(agent_session, device, company, other_company, caplog):
    AlertRule.objects.filter(company=company, type="device_offline").update(params={})
    other_device = Device.objects.create(company=other_company, hostname="PC-02", os_version="w", agent_version="0")
    AlertRule.objects.filter(company=other_company, type="device_offline").update(params={"minutes": 10, "only_open_session": False})
    now = timezone.now()
    go_quiet(device, 15, now)
    go_quiet(other_device, 15, now)
    assert engine.check_offline(now) == 1
    assert Alert.objects.get().device_id == other_device.pk
    assert "device_offline rule" in caplog.text


def test_corrupted_unproductive_rule_does_not_stop_others(company, other_company, caplog):
    now = datetime(2026, 11, 24, 8, 0, tzinfo=dt_tz.utc)
    broken = AlertRule.objects.create(company=company, name="a", type="unproductive_over", params={"minutes": 60})
    AlertRule.objects.filter(pk=broken.pk).update(params={})
    AlertRule.objects.create(company=other_company, name="b", type="unproductive_over", params={"minutes": 60})
    summary(Employee.objects.create(company=company, name="A"), date(2026, 11, 24), 2 * 3600)
    karim = Employee.objects.create(company=other_company, name="K")
    summary(karim, date(2026, 11, 24), 2 * 3600)
    assert engine.check_unproductive(now) == 1
    assert Alert.objects.get().employee == karim
    assert "unproductive_over rule" in caplog.text
