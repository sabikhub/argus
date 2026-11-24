import logging
from collections import Counter
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.core.cache import cache
from django.utils import timezone

from analytics.classify import Classifier
from analytics.models import DailySummary, DirtyDay
from companies.models import Company
from monitoring.activity import overlapping
from monitoring.models import ActivityEvent, Employee

TOP_APPS = 10
# When rollup_recent last finished, for the health page (no MAX over DailySummary there). Kept until replaced.
LAST_ROLLUP_CACHE_KEY = "argus:last-rollup"
log = logging.getLogger(__name__)


def day_bounds(day, tz_name):
    """[start, end) of a local calendar day, as UTC datetimes.

    Adding a day to the local midnight is wall-clock arithmetic (the next local midnight, which is what we
    want). Subtracting two datetimes that share a tzinfo is wall-clock too, so a 23 h or 25 h DST day would
    measure 24 h. Returning UTC makes every later subtraction and clip real time.
    """
    start = datetime.combine(day, time.min, tzinfo=ZoneInfo(tz_name))
    return start.astimezone(UTC), (start + timedelta(days=1)).astimezone(UTC)


def rollup_employee_day(employee, day):
    """Recompute one employee's summary for one local calendar day (company time zone). Idempotent."""
    start, end = day_bounds(day, employee.company.timezone)
    classifier = Classifier(employee.company_id, employee.department_id)
    totals = {"productive": 0, "unproductive": 0, "neutral": 0, "idle": 0}
    apps = Counter()
    first = last = None
    events = overlapping(ActivityEvent.objects.filter(employee=employee), start, end).only(
        "start", "end", "app", "domain", "idle"
    )
    for e in events.iterator():
        s, f = max(e.start, start).astimezone(UTC), min(e.end, end).astimezone(UTC)
        seconds = int((f - s).total_seconds())
        if seconds <= 0:
            continue
        if e.idle:
            totals["idle"] += seconds
            continue
        totals[classifier.classify(e.app, e.domain)] += seconds
        apps[e.app] += seconds
        first = s if first is None or s < first else first
        last = f if last is None or f > last else last
    summary, _ = DailySummary.objects.update_or_create(
        employee=employee,
        date=day,
        defaults={
            "company_id": employee.company_id,
            "productive_s": totals["productive"],
            "unproductive_s": totals["unproductive"],
            "neutral_s": totals["neutral"],
            "idle_s": totals["idle"],
            "first_activity": first,
            "last_activity": last,
            "top_apps": [{"app": a, "seconds": n} for a, n in apps.most_common(TOP_APPS)],
        },
    )
    return summary


def rollup_dirty_days():
    """Recompute every day marked dirty (backlog uploads, re-mapped accounts). Returns summaries written.

    A marker is deleted only if its token is unchanged: if new data for that day arrived while we
    were rolling it up, the marker stays and the next run picks it up.
    """
    written = 0
    for dirty in DirtyDay.objects.select_related("employee__company").order_by("pk").iterator():
        try:
            rollup_employee_day(dirty.employee, dirty.date)
        except Exception:
            log.exception("rollup failed employee=%s date=%s", dirty.employee_id, dirty.date)
            continue
        DirtyDay.objects.filter(pk=dirty.pk, token=dirty.token).delete()
        written += 1
    return written


def rollup_recent(now=None):
    """Recompute yesterday and today (local time) for every employee with activity, then every dirty day.

    Returns the number of summaries written. Records its finish time under LAST_ROLLUP_CACHE_KEY.
    """
    now = now or timezone.now()
    written = 0
    for company in Company.objects.all():
        today = now.astimezone(ZoneInfo(company.timezone)).date()
        for day in (today - timedelta(days=1), today):
            start, end = day_bounds(day, company.timezone)
            employee_ids = (
                overlapping(ActivityEvent.objects.filter(company=company, employee__isnull=False), start, end)
                .values_list("employee_id", flat=True)
                .distinct()
            )
            for employee in Employee.objects.filter(pk__in=list(employee_ids)).select_related("company"):
                rollup_employee_day(employee, day)
                written += 1
    written += rollup_dirty_days()
    cache.set(LAST_ROLLUP_CACHE_KEY, timezone.now(), None)
    return written
