import os

from celery import Celery
from celery.schedules import crontab

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "argus.settings")

app = Celery("argus")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

app.conf.beat_schedule = {
    "rollup-recent": {"task": "analytics.tasks.rollup_recent", "schedule": 600.0},
    # 21:00 UTC = 03:00 Asia/Dhaka, the quietest hour for the first customer
    "retention-purge": {"task": "ops.tasks.retention_purge", "schedule": crontab(hour=21, minute=0)},
    "storage-watch": {"task": "ops.tasks.storage_watch", "schedule": crontab(minute=5)},
    # 22:00 UTC, an hour after the purge, so the purge's own deletes are not raced
    "sweep-orphans": {"task": "ops.tasks.sweep_orphans", "schedule": crontab(hour=22, minute=0)},
    "sweep-missing-thumbs": {"task": "capture.tasks.sweep_missing_thumbs", "schedule": crontab(minute=35)},
    "check-offline": {"task": "alerts.tasks.check_offline", "schedule": 120.0},
    "check-unproductive": {"task": "alerts.tasks.check_unproductive", "schedule": 300.0},
    "evaluate-recent": {"task": "alerts.tasks.evaluate_recent", "schedule": 600.0},
    "sweep-unsent-alert-emails": {"task": "alerts.tasks.sweep_unsent_notifications", "schedule": 600.0},
}
