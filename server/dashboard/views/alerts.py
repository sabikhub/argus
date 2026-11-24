from django.contrib import messages
from django.core.paginator import Paginator
from django.http import QueryDict
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import ngettext
from django.views.decorators.http import require_GET, require_POST

from alerts.models import Alert, AlertRule, Severity
from audit.log import audit
from audit.models import AuditLog
from dashboard.access import is_company_admin
from dashboard.scoping import get_scoped_or_404, scoped
from dashboard.services.alerts import (
    PAGE_SIZE,
    acknowledge,
    alert_facts,
    filter_alerts,
    parse_alert_filters,
    recording_for,
)
from monitoring.models import Employee


def _alerts(request):
    return scoped(Alert.objects.all(), request)


@require_GET
def alert_list(request):
    employees = list(scoped(Employee.objects.all(), request).order_by("name"))
    filters = parse_alert_filters(request.GET, {e.pk for e in employees})
    page = Paginator(filter_alerts(_alerts(request), filters), PAGE_SIZE).get_page(request.GET.get("page"))
    context = {
        "nav": "alerts",
        "page": page,
        "filters": filters,
        "employees": employees,
        "types": AlertRule.Type.choices,
        "severities": Severity.choices,
        "can_edit_rules": is_company_admin(request.user),
    }
    return render(request, "dashboard/alerts/list.html", context)


def _positive_ids(values):
    """The values that parse as positive integers; anything else is dropped."""
    ids = []
    for value in values:
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number > 0:
            ids.append(number)
    return ids


@require_POST
def alerts_bulk_ack(request):
    """Acknowledge the ticked alerts. Ids outside the viewer's scope are ignored."""
    ids = _positive_ids(request.POST.getlist("ids")[:PAGE_SIZE])
    done = acknowledge(_alerts(request).filter(pk__in=ids), request.user)
    for pk in done:
        audit(request, AuditLog.Action.ALERT_ACK, target=f"alert:{pk}", bulk=True)
    if done:
        messages.success(
            request, ngettext("%(n)d alert acknowledged.", "%(n)d alerts acknowledged.", len(done)) % {"n": len(done)}
        )
    query = QueryDict(request.POST.get("query", "")).urlencode()
    url = reverse("dashboard:alerts")
    return redirect(f"{url}?{query}" if query else url)


# Alert types whose details hold captured text (a snippet of what was typed or on screen).
CAPTURED_TEXT_TYPES = (AlertRule.Type.KEYWORD_KEYS, AlertRule.Type.KEYWORD_SCREEN)


@require_GET
def alert_detail(request, pk):
    """One alert. Opening a keyword alert shows captured text, so it writes an ALERT_VIEW audit row."""
    alert = get_scoped_or_404(
        Alert.objects.select_related("employee", "device", "rule", "acknowledged_by"), request, pk=pk
    )
    if alert.type in CAPTURED_TEXT_TYPES:
        audit(request, AuditLog.Action.ALERT_VIEW, target=f"alert:{alert.pk}", employee=alert.employee_id)
    context = {"nav": "alerts", "alert": alert, "facts": alert_facts(alert), "recording": recording_for(alert)}
    return render(request, "dashboard/alerts/detail.html", context)


@require_POST
def alert_ack(request, pk):
    """Acknowledge one alert. htmx gets the status fragment; a plain form post goes back to the detail."""
    alerts = _alerts(request)
    alert = get_scoped_or_404(Alert.objects.all(), request, pk=pk)
    if acknowledge(alerts.filter(pk=alert.pk), request.user):
        audit(request, AuditLog.Action.ALERT_ACK, target=f"alert:{alert.pk}")
    if request.headers.get("HX-Request"):
        alert = alerts.select_related("acknowledged_by").get(pk=alert.pk)
        # oob: the sidebar's open-alert count comes along as an out-of-band swap.
        return render(request, "dashboard/alerts/_ack.html", {"alert": alert, "oob": True})
    return redirect("dashboard:alert_detail", pk=alert.pk)
