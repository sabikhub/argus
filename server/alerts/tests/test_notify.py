import smtplib
from datetime import timedelta
from unittest import mock

import pytest
from django.utils import timezone

from accounts.models import Role, User
from alerts import notify
from alerts.models import Alert, AlertRule
from alerts.tasks import send_alert_notifications, sweep_unsent_notifications
from monitoring.models import Employee

pytestmark = pytest.mark.django_db


@pytest.fixture
def admins(company, other_company):
    User.objects.create_user("admin@este.test", "pw-1234567!", role=Role.COMPANY_ADMIN, company=company)
    User.objects.create_user("off@este.test", "pw-1234567!", role=Role.COMPANY_ADMIN, company=company, is_active=False)
    User.objects.create_user("mgr@este.test", "pw-1234567!", role=Role.MANAGER, company=company)
    User.objects.create_user("x@other.test", "pw-1234567!", role=Role.COMPANY_ADMIN, company=other_company)


def make_alert(company, rule=None, **kw):
    rule = rule or AlertRule.objects.get(company=company, type="tamper")
    defaults = dict(company=company, rule=rule, type=rule.type, severity=rule.severity, dedupe_key=str(kw.pop("key", "k")))
    defaults.update(kw)
    return Alert.objects.create(**defaults)


def test_sends_to_active_company_admins_by_default(company, device, admins, mailoutbox):
    rahim = Employee.objects.create(company=company, name="Rahim")
    alert = make_alert(company, employee=rahim, device=device, details={"kind": "helper_killed", "info": {}})
    assert notify.send_alert_email(alert.pk) is True
    (mail,) = mailoutbox
    assert mail.to == ["admin@este.test"]
    assert "[Argus]" in mail.subject and "HIGH" in mail.subject and "Rahim" in mail.subject
    assert "PC-01" in mail.body and f"/app/alerts/{alert.pk}" in mail.body
    alert.refresh_from_db()
    assert alert.notified_at is not None and alert.notify_attempts == 1


def test_rule_emails_override_admins(company, admins, mailoutbox):
    rule = AlertRule.objects.create(
        company=company, name="kw", type="keyword_screen", params={"keywords": ["salary"]}, notify_emails=["boss@este.test"]
    )
    alert = make_alert(company, rule=rule, details={"keywords": ["salary"], "snippet": "the salary list"})
    notify.send_alert_email(alert.pk)
    assert mailoutbox[0].to == ["boss@este.test"]
    assert "the salary list" in mailoutbox[0].body


def test_never_sends_twice(company, admins, mailoutbox):
    alert = make_alert(company)
    assert notify.send_alert_email(alert.pk) is True
    assert notify.send_alert_email(alert.pk) is False
    assert len(mailoutbox) == 1


def test_no_recipients_marks_done_without_sending(company, mailoutbox):
    alert = make_alert(company)
    assert notify.send_alert_email(alert.pk) is False
    alert.refresh_from_db()
    assert alert.notified_at is not None and mailoutbox == []


def test_smtp_failure_leaves_alert_unsent_and_counts_attempt(company, admins):
    alert = make_alert(company)
    with mock.patch("alerts.notify.send_mail", side_effect=smtplib.SMTPServerDisconnected("down")):
        with pytest.raises(smtplib.SMTPException):
            notify.send_alert_email(alert.pk)
    alert.refresh_from_db()
    assert alert.notified_at is None and alert.notify_attempts == 1


def test_task_retries_on_smtp_error(company, admins):
    alert = make_alert(company)
    with mock.patch("alerts.notify.send_mail", side_effect=smtplib.SMTPServerDisconnected("down")), mock.patch.object(
        send_alert_notifications, "retry", side_effect=RuntimeError("retry called")
    ) as retry:
        with pytest.raises(RuntimeError, match="retry called"):
            send_alert_notifications.run(alert.pk)
    retry.assert_called_once()


def test_sweep_sends_old_unsent_and_skips_others(company, admins, mailoutbox):
    now = timezone.now()
    due = make_alert(company, key="due", created_at=now - timedelta(minutes=10))
    make_alert(company, key="fresh", created_at=now - timedelta(minutes=1))
    make_alert(company, key="stale", created_at=now - timedelta(days=2))
    make_alert(company, key="gaveup", created_at=now - timedelta(minutes=10), notify_attempts=5)
    assert sweep_unsent_notifications() == 1
    assert len(mailoutbox) == 1 and f"/app/alerts/{due.pk}" in mailoutbox[0].body


def test_sweep_continues_after_one_failure(company, admins, mailoutbox):
    now = timezone.now()
    a = make_alert(company, key="a", created_at=now - timedelta(minutes=10))
    b = make_alert(company, key="b", created_at=now - timedelta(minutes=9))
    real = notify.send_mail
    calls = []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise smtplib.SMTPServerDisconnected("down")
        return real(*args, **kwargs)

    with mock.patch("alerts.notify.send_mail", side_effect=flaky):
        assert sweep_unsent_notifications() == 1
    assert len(mailoutbox) == 1
