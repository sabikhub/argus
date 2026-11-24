"""Server health for the super-admin console. Cheap queries only: big tables use the planner's estimate, and
media usage and the last rollup are what the storage watch and the rollup task left in the cache."""
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.utils import timezone

from accounts.models import User
from alerts.models import Alert
from analytics.models import DailySummary
from analytics.rollup import LAST_ROLLUP_CACHE_KEY
from audit.models import AuditLog
from capture.models import Screenshot, VideoSegment
from companies.models import Company
from devices.models import Device
from monitoring.models import ActivityEvent, Employee, KeystrokeBlock, ScreenText, Session
from ops.storage_watch import USAGE_CACHE_KEY

COUNTED = (
    Company, User, Employee, Device, Session, ActivityEvent, Screenshot, VideoSegment, KeystrokeBlock, ScreenText,
    DailySummary, Alert, AuditLog,
)
# Tables the planner estimates at this many rows or more show the estimate instead of a count(*).
EXACT_BELOW = 100_000
# An alert email normally goes out within a minute; the sweep retries every 10 minutes.
UNSENT_AFTER = timedelta(minutes=10)


@dataclass(frozen=True)
class TableCount:
    label: str
    table: str
    rows: int
    estimated: bool


def table_counts():
    """Rows per main table. pg_class.reltuples is -1 for a table never analysed; those are counted exactly."""
    tables = [model._meta.db_table for model in COUNTED]
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT relname, reltuples::bigint FROM pg_class WHERE relkind IN ('r', 'p') AND relname = ANY(%s)",
            [tables],
        )
        estimates = dict(cursor.fetchall())
    counts = []
    for model in COUNTED:
        table = model._meta.db_table
        estimate = estimates.get(table, -1)
        label = str(model._meta.verbose_name_plural)
        if estimate >= EXACT_BELOW:
            counts.append(TableCount(label, table, estimate, True))
        else:
            counts.append(TableCount(label, table, model._default_manager.count(), False))
    return counts


def db_size_bytes():
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_database_size(current_database())")
        return cursor.fetchone()[0]


def server_health(now=None):
    """storage_used, storage_ratio, storage_percent and storage_measured_at are None until the hourly storage
    watch has run (and again if it has not run for a day)."""
    now = now or timezone.now()
    usage = cache.get(USAGE_CACHE_KEY)
    ratio = usage["ratio"] if usage else None
    return {
        "storage_used": usage["used_bytes"] if usage else None,
        "storage_measured_at": usage["at"] if usage else None,
        "storage_capacity": settings.ARGUS_STORAGE_CAPACITY_BYTES,
        "storage_ratio": ratio,
        "storage_percent": None if ratio is None else min(round(ratio * 100, 1), 100.0),
        "storage_alert_ratio": settings.ARGUS_STORAGE_ALERT_RATIO,
        "db_size": db_size_bytes(),
        "tables": table_counts(),
        "last_rollup": cache.get(LAST_ROLLUP_CACHE_KEY),
        "devices_online": Device.objects.filter(revoked=False, status=Device.Status.ONLINE).count(),
        "devices_total": Device.objects.filter(revoked=False).count(),
        "alerts_unsent": Alert.objects.filter(notified_at__isnull=True, created_at__lt=now - UNSENT_AFTER).count(),
    }
