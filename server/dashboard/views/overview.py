from django.shortcuts import render
from django.utils import timezone

from alerts.models import Alert
from analytics.models import DailySummary
from analytics.rollup import day_bounds
from dashboard.scoping import scoped
from dashboard.services.days import local_today
from dashboard.services.durations import durations_by
from dashboard.services.overview import day_totals, merged_top_apps, recent_alerts, team_snapshot
from dashboard.services.presence import presence_for
from monitoring.models import ActivityEvent, Employee

TOP = 5


def _context(request):
    company = request.company
    now = timezone.now()
    today = local_today(company, now)
    start, end = day_bounds(today, company.timezone)
    employees = scoped(Employee.objects.filter(active=True), request).select_related("department").order_by("name")
    summaries = scoped(DailySummary.objects.filter(date=today), request)
    tiles = presence_for(employees, now)
    totals = day_totals(summaries)
    return {
        "snapshot": team_snapshot(tiles, totals),
        "nav": "overview",
        "today": today,
        "tiles": tiles,
        "totals": totals,
        "top_apps": merged_top_apps(summaries, limit=TOP),
        "top_domains": durations_by("domain", scoped(ActivityEvent.objects.all(), request), start, end, limit=TOP),
        "alerts": recent_alerts(scoped(Alert.objects.all(), request)),
    }


def overview(request):
    return render(request, "dashboard/overview.html", _context(request))


def overview_partial(request):
    """The live part of the overview. htmx swaps it in every 30 s."""
    return render(request, "dashboard/partials/overview_body.html", _context(request))
