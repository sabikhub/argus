import logging
import smtplib
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.core.mail import get_connection
from django.db import OperationalError
from django.utils import timezone

from alerts import engine, notify
from alerts.models import Alert

log = logging.getLogger(__name__)


@shared_task(
    name="alerts.tasks.evaluate_ingested", autoretry_for=(OperationalError,), retry_backoff=10, max_retries=3
)
def evaluate_ingested(event_ids_by_kind):
    """Queued by ingest_batch after commit: {'keystrokes': [...], 'screen_text': [...], 'tamper': [...]}."""
    created = 0
    for kind, ids in event_ids_by_kind.items():
        if kind in engine.CAPTURED:
            created += engine.evaluate_captured(kind, ids)
    return created


@shared_task(name="alerts.tasks.evaluate_recent")
def evaluate_recent():
    return engine.evaluate_recent()


UNSENT_MIN_AGE = timedelta(minutes=5)
UNSENT_MAX_AGE = timedelta(hours=24)


@shared_task(bind=True, name="alerts.tasks.send_alert_notifications", max_retries=3)
def send_alert_notifications(self, alert_id):
    try:
        return notify.send_alert_email(alert_id)
    except (smtplib.SMTPException, OSError) as exc:
        raise self.retry(exc=exc, countdown=60 * 2**self.request.retries)


def _is_connection_error(exc):
    """True if the mail server itself is unreachable or refusing us, so every later send would fail too.

    smtplib.SMTPException subclasses OSError, so a bare OSError check would also match per-message errors
    such as SMTPRecipientsRefused; only non-SMTP OSErrors (socket errors, timeouts) count here.
    """
    if isinstance(exc, (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError, smtplib.SMTPAuthenticationError)):
        return True
    return isinstance(exc, OSError) and not isinstance(exc, smtplib.SMTPException)


@shared_task(name="alerts.tasks.sweep_unsent_notifications")
def sweep_unsent_notifications():
    """Send alerts whose email was never queued or ran out of task retries. Returns emails sent.

    Bounded by UNSENT_MAX_AGE and ARGUS_ALERT_EMAIL_MAX_ATTEMPTS. One SMTP connection serves the whole
    sweep; it stops at the first connection-level error and skips past any per-alert error.
    """
    now = timezone.now()
    pending = Alert.objects.filter(
        notified_at__isnull=True,
        notify_attempts__lt=settings.ARGUS_ALERT_EMAIL_MAX_ATTEMPTS,
        created_at__lt=now - UNSENT_MIN_AGE,
        created_at__gte=now - UNSENT_MAX_AGE,
    ).order_by("created_at").values_list("pk", flat=True)
    sent = 0
    connection = get_connection()
    try:
        for pk in list(pending[:500]):
            try:
                sent += notify.send_alert_email(pk, connection=connection)
            except Exception as exc:
                if _is_connection_error(exc):
                    log.exception("mail server unavailable; sweep stopped at alert=%s", pk)
                    break
                log.exception("alert email failed alert=%s", pk)
    finally:
        connection.close()
    return sent


@shared_task(name="alerts.tasks.check_offline")
def check_offline():
    return engine.check_offline()


@shared_task(name="alerts.tasks.check_unproductive")
def check_unproductive():
    return engine.check_unproductive()
