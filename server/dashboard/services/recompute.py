"""Recomputing daily summaries after a change in how time is classified (productivity rules, an employee's
department) or in how it is cut into days (the company's time zone)."""
from datetime import timedelta

from analytics.dirty import mark_pairs
from analytics.models import DailySummary
from dashboard.services.days import local_today

RECOMPUTE_DAYS = 31


def mark_recent_days_dirty(company, employee_ids=None, department_ids=None, every_day=False, now=None):
    """Mark every (employee, day) that has a DailySummary in the company's last RECOMPUTE_DAYS local days.

    analytics.rollup.rollup_dirty_days (run by rollup_recent every 10 minutes) then recomputes them with the
    current rules. A day without a summary had no activity, so there is nothing to recompute. `employee_ids`
    or `department_ids` (the employees' current departments) narrow it down. All markers go in one query.

    `every_day` is for a time zone change, which moves the day boundaries: a day without a summary may now
    have activity, and one with a summary may now have none. It marks every day of the window for each
    employee with a summary in it. Returns the number of days marked.
    """
    today = local_today(company, now)
    first = today - timedelta(days=RECOMPUTE_DAYS - 1)
    summaries = DailySummary.objects.filter(company=company, date__gte=first, date__lte=today)
    if employee_ids is not None:
        summaries = summaries.filter(employee_id__in=employee_ids)
    if department_ids is not None:
        summaries = summaries.filter(employee__department_id__in=department_ids)
    if every_day:
        window = [first + timedelta(days=n) for n in range(RECOMPUTE_DAYS)]
        employees = summaries.order_by().values_list("employee_id", flat=True).distinct()
        pairs = [(employee_id, day) for employee_id in employees for day in window]
    else:
        pairs = list(summaries.values_list("employee_id", "date"))
    mark_pairs(company, pairs)
    return len(pairs)
