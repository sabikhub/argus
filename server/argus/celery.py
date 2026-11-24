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
    "sweep-missing-thumbs": {"task": "capture.tasks.sweep_missing_thumbs", "schedule": crontab(minute=35)},
}
