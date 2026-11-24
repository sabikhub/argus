"""Recomputing daily summaries after a change in how time is classified (productivity rules, an employee's
department)."""
from collections import defaultdict
from datetime import timedelta

from analytics.dirty import mark_dates
from analytics.models import DailySummary
from dashboard.services.days import local_today

RECOMPUTE_DAYS = 31


def mark_recent_days_dirty(company, employee_ids=None, now=None):
    """Mark every (employee, day) that has a DailySummary in the company's last RECOMPUTE_DAYS local days.

    analytics.rollup.rollup_dirty_days (run by rollup_recent every 10 minutes) then recomputes them with the
    current rules. A day without a summary had no activity, so there is nothing to recompute. Returns the
    number of days marked.
    """
    today = local_today(company, now)
    summaries = DailySummary.objects.filter(
        company=company, date__gte=today - timedelta(days=RECOMPUTE_DAYS - 1), date__lte=today
    )
    if employee_ids is not None:
        summaries = summaries.filter(employee_id__in=employee_ids)
    dates = defaultdict(set)
    for employee_id, day in summaries.values_list("employee_id", "date"):
        dates[employee_id].add(day)
    for employee_id, days in dates.items():
        mark_dates(employee_id, company, days)
    return sum(len(days) for days in dates.values())
