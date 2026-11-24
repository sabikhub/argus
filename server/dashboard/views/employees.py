from datetime import timedelta

from django.shortcuts import render
from django.utils import timezone

from analytics.rollup import day_bounds
from audit.log import audit
from audit.models import AuditLog
from capture.models import Screenshot
from dashboard.scoping import get_scoped_or_404, scoped
from dashboard.services.days import local_today, parse_day
from dashboard.services.durations import durations_by
from dashboard.services.presence import presence_for
from dashboard.services.timeline import day_timeline
from monitoring.models import ActivityEvent, Employee


def _detail(request, pk, tab):
    """The employee (404 outside the viewer's scope), the chosen local day, and the shared tab context."""
    employee = get_scoped_or_404(Employee.objects.select_related("department", "company"), request, pk=pk)
    now = timezone.now()
    today = local_today(request.company, now)
    day = parse_day(request.GET.get("date"), request.company, now)
    context = {
        "nav": "employees",
        "tab": tab,
        "employee": employee,
        "presence": presence_for([employee], now)[0],
        "day": day,
        "today": today,
        "prev_day": day - timedelta(days=1),
        "next_day": day + timedelta(days=1) if day < today else None,
    }
    return employee, day, context


def employee_timeline(request, pk):
    employee, day, context = _detail(request, pk, "timeline")
    context["timeline"] = day_timeline(employee, scoped(ActivityEvent.objects.all(), request), day)
    return render(request, "dashboard/employees/timeline.html", context)


def employee_activity(request, pk):
    employee, day, context = _detail(request, pk, "activity")
    start, end = day_bounds(day, request.company.timezone)
    events = scoped(ActivityEvent.objects.filter(employee=employee), request)
    context["apps"] = durations_by("app", events, start, end)
    context["domains"] = durations_by("domain", events, start, end)
    return render(request, "dashboard/employees/activity.html", context)


def employee_screenshots(request, pk):
    employee, day, context = _detail(request, pk, "screenshots")
    start, end = day_bounds(day, request.company.timezone)
    shots = scoped(Screenshot.objects.filter(employee=employee, taken_at__gte=start, taken_at__lt=end), request)
    context["shots"] = list(shots.order_by("taken_at", "monitor"))
    audit(
        request,
        AuditLog.Action.SCREENSHOTS_VIEW_DAY,
        target=f"employee:{employee.pk}",
        date=day.isoformat(),
        count=len(context["shots"]),
    )
    return render(request, "dashboard/employees/screenshots.html", context)
