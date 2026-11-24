import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from accounts.models import Role, User
from alerts.models import Alert

log = logging.getLogger(__name__)


def recipients_for(alert):
    """The rule's notify_emails, or else every active admin of the alert's company."""
    if alert.rule is not None and alert.rule.notify_emails:
        return sorted(set(alert.rule.notify_emails))
    return sorted(
        User.objects.filter(company_id=alert.company_id, role=Role.COMPANY_ADMIN, is_active=True).values_list(
            "email", flat=True
        )
    )


def _local_time(value, tz):
    """Format a datetime (or ISO string) in the company timezone, like the "When" line."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return value
    if not isinstance(value, datetime):
        return ""
    return f"{value.astimezone(tz):%Y-%m-%d %H:%M} ({tz.key})"


def _detail_lines(alert, tz):
    d = alert.details
    if alert.type in ("keyword_screen", "keyword_keys"):
        lines = [f"Keywords: {', '.join(d.get('keywords', []))}", f"Text: {d.get('snippet', '')}"]
        if alert.type == "keyword_keys":
            lines.append(f"Typed in: {d.get('app', '')} — {d.get('title', '')} {d.get('url', '')}".rstrip())
        return lines
    if alert.type == "tamper":
        return [f"What happened: {d.get('kind', '')}"]
    if alert.type == "device_offline":
        state = "a user was logged in" if d.get("user_logged_in") else "no open session"
        # details["last_seen"] stays ISO UTC; only the email shows it in the company's timezone.
        return [f"Last seen: {_local_time(d.get('last_seen'), tz)} ({state})"]
    if alert.type == "unproductive_over":
        return [f"Unproductive today: {d.get('unproductive_minutes')} min (limit {d.get('limit_minutes')} min)"]
    return []


def render(alert):
    tz = ZoneInfo(alert.company.timezone)
    who = alert.employee.name if alert.employee else "Unmapped user"
    title = alert.get_type_display()
    subject = f"[Argus][{alert.severity.upper()}] {title} — {who}"
    body = "\n".join(
        [
            f"{title}",
            f"Rule: {alert.rule.name if alert.rule else '(deleted rule)'}",
            f"Employee: {who}",
            f"PC: {alert.device.hostname if alert.device else '-'}",
            f"When: {_local_time(alert.occurred_at, tz)}",
            *_detail_lines(alert, tz),
            "",
            f"Open in Argus: {settings.ARGUS_PUBLIC_BASE_URL}/app/alerts/{alert.pk}",
        ]
    )
    return subject, body


def _locked_unsent(alert_id):
    """The unsent alert, row-locked, or None if it was already sent or another caller holds the lock."""
    return (
        Alert.objects.select_for_update(skip_locked=True, of=("self",))
        .select_related("company", "rule", "employee", "device")
        .filter(pk=alert_id, notified_at__isnull=True)
        .first()
    )


def send_alert_email(alert_id, connection=None):
    """Email one alert. Returns True if sent, False if it was already handled, is being sent, or had no recipients.

    SMTP errors propagate (the caller retries). Two short transactions, each taking the row lock with
    SKIP LOCKED, so a concurrent caller never waits on the lock and never sends a second email:

    1. Lock the unsent row and count the attempt, then commit. Counting in its own committed transaction
       means a failed send still counts; an UPDATE inside a savepoint of the sending transaction would be
       rolled back with it. Nothing is touched when the alert is already sent or locked by someone else.
    2. Lock again, re-check notified_at (another caller may have sent it between the two steps), send and
       set notified_at.

    Call it outside any transaction (as the Celery tasks do); inside an outer atomic block step 1 is only a
    savepoint and is lost if the outer block rolls back. A caller racing between the steps can count one
    extra attempt; it cannot send twice.
    """
    with transaction.atomic():
        alert = _locked_unsent(alert_id)
        if alert is None:
            return False
        Alert.objects.filter(pk=alert_id).update(notify_attempts=F("notify_attempts") + 1)
        attempts = alert.notify_attempts + 1

    with transaction.atomic():
        alert = _locked_unsent(alert_id)
        if alert is None:
            return False
        recipients = recipients_for(alert)
        if recipients:
            subject, body = render(alert)
            try:
                send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, recipients, connection=connection)
            except Exception:
                if attempts == settings.ARGUS_ALERT_EMAIL_MAX_ATTEMPTS:
                    log.error(
                        "alert %s email failed %s times; the unsent sweep gives up on it", alert_id, attempts
                    )
                raise
        else:
            log.warning("alert %s has no recipients; marking handled", alert_id)
        alert.notified_at = timezone.now()
        alert.save(update_fields=["notified_at"])
        return bool(recipients)
