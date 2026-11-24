import uuid
from datetime import timedelta
from zoneinfo import ZoneInfo

from analytics.models import DirtyDay

# Activity events last seconds to minutes. A longer range is bogus agent data; don't let it
# create thousands of markers.
MAX_DAYS_PER_RANGE = 31


def local_dates(tz_name, starts_ends):
    """Company-local calendar dates touched by each [start, end) range."""
    tz = ZoneInfo(tz_name)
    dates = set()
    for start, end in starts_ends:
        first = start.astimezone(tz).date()
        last = (end - timedelta(microseconds=1)).astimezone(tz).date() if end > start else first
        last = min(last, first + timedelta(days=MAX_DAYS_PER_RANGE))
        day = first
        while day <= last:
            dates.add(day)
            day += timedelta(days=1)
    return dates


def mark_dates(employee_id, company, dates):
    """Upsert markers. On conflict the token is rotated, which tells a running rollup the day changed again."""
    if employee_id is None or not dates:
        return
    DirtyDay.objects.bulk_create(
        [DirtyDay(company_id=company.pk, employee_id=employee_id, date=d, token=uuid.uuid4()) for d in sorted(dates)],
        update_conflicts=True,
        unique_fields=["employee", "date"],
        update_fields=["token"],
    )


def mark_dirty(employee_id, company, starts_ends):
    """Mark the company-local dates touched by each (start, end) range as needing a rollup."""
    mark_dates(employee_id, company, local_dates(company.timezone, starts_ends))
