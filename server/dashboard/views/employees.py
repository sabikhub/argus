from datetime import timedelta

from django.shortcuts import render
from django.utils import timezone
from django.utils.cache import patch_vary_headers

from analytics.models import DailySummary
from analytics.rollup import day_bounds
from audit.log import audit
from audit.models import AuditLog
from capture.models import Screenshot
from dashboard.scoping import departments_for, get_scoped_or_404, scoped
from dashboard.services.days import local_today, parse_day
from dashboard.services.durations import durations_by
from dashboard.services.employees import employee_rows
from dashboard.services.keystrokes import MAX_BLOCKS, day_blocks, group_by_window
from dashboard.services.presence import presence_for
from dashboard.services.timeline import day_timeline
from monitoring.models import ActivityEvent, Employee, KeystrokeBlock


def employee_or_404(request, pk):
    """The employee, or a 404 when they are outside the viewer's scope."""
    return get_scoped_or_404(Employee.objects.select_related("department", "company"), request, pk=pk)


def tab_context(request, employee, tab, day=None):
    """(day, context) shared by every employee tab. `day` defaults to `?date` (see parse_day)."""
    now = timezone.now()
    today = local_today(request.company, now)
    if day is None:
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
    return day, context


def _detail(request, pk, tab):
    """The employee (404 outside the viewer's scope), the chosen local day, and the shared tab context."""
    employee = employee_or_404(request, pk)
    day, context = tab_context(request, employee, tab)
    return employee, day, context


def employee_timeline(request, pk):
    employee, day, context = _detail(request, pk, "timeline")
    context["timeline"] = day_timeline(employee, scoped(ActivityEvent.objects.all(), request), day)
    context["day_start"], context["day_end"] = day_bounds(day, request.company.timezone)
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


def _department_id(value, departments):
    """The chosen department id if the viewer may see it, else None (all departments)."""
    try:
        wanted = int(value)
    except (TypeError, ValueError):
        return None
    return wanted if any(d.pk == wanted for d in departments) else None


def employee_list(request):
    now = timezone.now()
    today = local_today(request.company, now)
    departments = list(departments_for(request))
    selected = _department_id(request.GET.get("department"), departments)
    employees = scoped(Employee.objects.filter(active=True), request).select_related("department").order_by("name")
    if selected is not None:
        employees = employees.filter(department_id=selected)
    context = {
        "nav": "employees",
        "departments": departments,
        "selected_department": selected,
        "rows": employee_rows(employees, scoped(DailySummary.objects.filter(date=today), request), now),
    }
    # htmx filter requests get only the rows; a history restore needs the whole page.
    fragment = request.headers.get("HX-Request") and not request.headers.get("HX-History-Restore-Request")
    template = "dashboard/employees/_rows.html" if fragment else "dashboard/employees/list.html"
    response = render(request, template, context)
    patch_vary_headers(response, ["HX-Request"])
    return response


MAX_QUERY = 200


def employee_keystrokes(request, pk):
    """The day's typed text by window, optionally filtered by `q`. Every view is audited."""
    employee, day, context = _detail(request, pk, "keystrokes")
    start, end = day_bounds(day, request.company.timezone)
    q = (request.GET.get("q") or "").strip()[:MAX_QUERY]
    blocks, truncated = day_blocks(scoped(KeystrokeBlock.objects.filter(employee=employee), request), start, end, q)
    context.update(q=q, groups=group_by_window(blocks), truncated=truncated, max_blocks=MAX_BLOCKS)
    audit(
        request,
        AuditLog.Action.KEYSTROKES_VIEW,
        target=f"employee:{employee.pk}",
        date=day.isoformat(),
        q=q,
        count=len(blocks),
    )
    return render(request, "dashboard/employees/keystrokes.html", context)
