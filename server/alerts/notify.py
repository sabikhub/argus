import logging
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


def _detail_lines(alert):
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
        return [f"Last seen: {d.get('last_seen', '')} ({state})"]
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
            f"When: {alert.occurred_at.astimezone(tz):%Y-%m-%d %H:%M} ({alert.company.timezone})",
            *_detail_lines(alert),
            "",
            f"Open in Argus: {settings.ARGUS_PUBLIC_BASE_URL}/app/alerts/{alert.pk}",
        ]
    )
    return subject, body


def send_alert_email(alert_id):
    """Email one alert. Returns True if sent, False if it was already handled or had no recipients.

    SMTP errors propagate (the caller retries). The row lock means concurrent callers never send twice.
    """
    Alert.objects.filter(pk=alert_id, notified_at__isnull=True).update(notify_attempts=F("notify_attempts") + 1)
    with transaction.atomic():
        alert = (
            Alert.objects.select_for_update(skip_locked=True, of=("self",))
            .select_related("company", "rule", "employee", "device")
            .filter(pk=alert_id, notified_at__isnull=True)
            .first()
        )
        if alert is None:
            return False
        recipients = recipients_for(alert)
        if recipients:
            subject, body = render(alert)
            send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, recipients)
        else:
            log.warning("alert %s has no recipients; marking handled", alert_id)
        alert.notified_at = timezone.now()
        alert.save(update_fields=["notified_at"])
        return bool(recipients)
