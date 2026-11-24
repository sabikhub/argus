import logging

from celery import shared_task
from django.db import OperationalError

from alerts import engine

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


@shared_task(name="alerts.tasks.send_alert_notifications")
def send_alert_notifications(alert_id):
    """Placeholder until Task 7 adds email; kept so engine.create_alert can enqueue it."""
    return alert_id


@shared_task(name="alerts.tasks.check_offline")
def check_offline():
    return engine.check_offline()


@shared_task(name="alerts.tasks.check_unproductive")
def check_unproductive():
    return engine.check_unproductive()
