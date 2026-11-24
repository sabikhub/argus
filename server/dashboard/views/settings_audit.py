from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.shortcuts import render
from django.views.decorators.http import require_GET

from accounts.models import User
from audit.log import audit
from audit.models import AuditLog
from dashboard.access import company_admin_only
from dashboard.services.audit_log import (
    AUDIT_CSV_HEADER,
    PAGE_SIZE,
    audit_csv_rows,
    filter_audit,
    parse_audit_filters,
)
from dashboard.services.csv_export import csv_response
from dashboard.services.days import local_today


def _filtered(request):
    """(filtered rows, users to filter by, filters). AuditLog is not a tenant model: this company's rows only."""
    company_rows = AuditLog.objects.filter(company=request.company)
    users = list(User.objects.filter(pk__in=company_rows.exclude(user=None).values("user_id")).order_by("email"))
    filters = parse_audit_filters(request.GET, {u.pk for u in users}, request.company)
    return filter_audit(company_rows, filters, request.company.timezone), users, filters


@company_admin_only
@require_GET
def audit_list(request):
    rows, users, filters = _filtered(request)
    context = {
        "nav": "settings",
        "page": Paginator(rows, PAGE_SIZE).get_page(request.GET.get("page")),
        "filters": filters,
        "users": users,
        "actions": AuditLog.Action.choices,
        "today": local_today(request.company),
        "export_query": urlencode(filters.params()),
    }
    return render(request, "dashboard/settings/audit.html", context)


@company_admin_only
@require_GET
def audit_csv(request):
    rows, _users, filters = _filtered(request)
    # Stop at the newest row now, so the export's own audit row (written next) is not in it.
    newest = AuditLog.objects.order_by("-pk").values_list("pk", flat=True).first() or 0
    rows = rows.filter(pk__lte=newest)
    audit(
        request, AuditLog.Action.REPORT_EXPORT, target="report:audit", format="csv", rows=rows.count(),
        filters=filters.params(),
    )
    filename = f"argus-audit-{local_today(request.company):%Y%m%d}.csv"
    return csv_response(filename, AUDIT_CSV_HEADER, audit_csv_rows(rows, request.company.timezone))
