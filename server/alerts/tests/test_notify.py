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


def test_sweep_sends_old_unsent_and_skips_others(company, admins, mailoutbox, settings):
    now = timezone.now()
    due = make_alert(company, key="due", created_at=now - timedelta(minutes=10))
    make_alert(company, key="fresh", created_at=now - timedelta(minutes=1))
    make_alert(company, key="stale", created_at=now - timedelta(days=2))
    make_alert(company, key="gaveup", created_at=now - timedelta(minutes=10), notify_attempts=settings.ARGUS_ALERT_EMAIL_MAX_ATTEMPTS)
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
            raise smtplib.SMTPRecipientsRefused({})  # per-alert error, not the connection
        return real(*args, **kwargs)

    with mock.patch("alerts.notify.send_mail", side_effect=flaky):
        assert sweep_unsent_notifications() == 1
    assert len(mailoutbox) == 1


def test_already_notified_alert_does_not_count_an_attempt(company, admins, mailoutbox):
    alert = make_alert(company, notified_at=timezone.now(), notify_attempts=2)
    assert notify.send_alert_email(alert.pk) is False
    alert.refresh_from_db()
    assert alert.notify_attempts == 2 and mailoutbox == []


def test_log_error_once_when_attempts_reach_the_cap(company, admins, settings, caplog):
    settings.ARGUS_ALERT_EMAIL_MAX_ATTEMPTS = 3
    alert = make_alert(company, notify_attempts=1)
    with mock.patch("alerts.notify.send_mail", side_effect=smtplib.SMTPServerDisconnected("down")):
        for _ in range(3):
            with pytest.raises(smtplib.SMTPException):
                notify.send_alert_email(alert.pk)
    errors = [r for r in caplog.records if r.levelname == "ERROR"]
    assert len(errors) == 1 and f"alert {alert.pk}" in errors[0].getMessage()
    alert.refresh_from_db()
    assert alert.notify_attempts == 4


def test_sweep_cap_is_ten_attempts(settings):
    assert settings.ARGUS_ALERT_EMAIL_MAX_ATTEMPTS == 10


def test_sweep_stops_at_connection_error(company, admins, mailoutbox, caplog):
    now = timezone.now()
    a = make_alert(company, key="a", created_at=now - timedelta(minutes=10))
    b = make_alert(company, key="b", created_at=now - timedelta(minutes=9))
    with mock.patch("alerts.notify.send_mail", side_effect=smtplib.SMTPConnectError(421, "no")) as send:
        assert sweep_unsent_notifications() == 0
    assert send.call_count == 1
    a.refresh_from_db()
    b.refresh_from_db()
    assert (a.notify_attempts, b.notify_attempts) == (1, 0)
    assert "sweep stopped" in caplog.text


def test_sweep_reuses_one_mail_connection(company, admins):
    now = timezone.now()
    for key in ("a", "b"):
        make_alert(company, key=key, created_at=now - timedelta(minutes=10))
    conn = mock.MagicMock()
    with mock.patch("alerts.tasks.get_connection", return_value=conn) as get_conn, mock.patch(
        "alerts.notify.send_mail"
    ) as send:
        assert sweep_unsent_notifications() == 2
    get_conn.assert_called_once()
    assert [c.kwargs["connection"] for c in send.call_args_list] == [conn, conn]
    conn.close.assert_called_once()


@pytest.mark.django_db(transaction=True)
def test_locked_alert_is_skipped_without_waiting_or_counting(company, admins, mailoutbox):
    import threading

    from django.db import connection, transaction

    alert = make_alert(company)
    locked, release = threading.Event(), threading.Event()

    def hold_lock():
        try:
            with transaction.atomic():
                Alert.objects.select_for_update().get(pk=alert.pk)
                locked.set()
                release.wait(10)
        finally:
            connection.close()

    t = threading.Thread(target=hold_lock)
    t.start()
    try:
        assert locked.wait(10)
        assert notify.send_alert_email(alert.pk) is False
    finally:
        release.set()
        t.join()
    alert.refresh_from_db()
    assert alert.notify_attempts == 0 and alert.notified_at is None and mailoutbox == []


def test_offline_last_seen_shown_in_company_timezone(company, device, admins, mailoutbox):
    rule = AlertRule.objects.get(company=company, type="device_offline")
    alert = make_alert(
        company, rule=rule, device=device,
        details={"hostname": "PC-01", "last_seen": "2026-11-24T03:05:00+00:00", "user_logged_in": True},
    )
    notify.send_alert_email(alert.pk)
    assert "Last seen: 2026-11-24 09:05 (Asia/Dhaka) (a user was logged in)" in mailoutbox[0].body
