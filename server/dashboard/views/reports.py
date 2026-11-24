from urllib.parse import urlencode

from django.http import HttpResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET

from analytics.models import DailySummary
from audit.log import audit
from audit.models import AuditLog
from dashboard.scoping import scoped
from dashboard.services.csv_export import csv_response
from dashboard.services.days import local_today
from dashboard.services.pdf import html_to_pdf
from dashboard.services.reports import (
    GROUPS,
    KINDS,
    MAX_DAYS,
    MAX_PAGE_ROWS,
    MAX_PDF_ROWS,
    TOP_PER_GROUP,
    csv_table,
    cut_rows,
    parse_report,
    report_data,
    row_count,
)
from monitoring.models import ActivityEvent, Employee


def _context(request, query, limit_per_group):
    """The report itself, shared by the page and the exports. Every queryset is scoped to the viewer."""
    data = report_data(
        query,
        scoped(Employee.objects.all(), request),
        scoped(ActivityEvent.objects.all(), request),
        scoped(DailySummary.objects.all(), request),
        request.company.timezone,
        limit_per_group,
    )
    return {
        "query": query,
        "company": request.company,
        "title": KINDS[query.kind],
        "group_label": _("Department") if query.group == "department" else _("Employee"),
        **data,
    }


def _audit_export(request, query, fmt, rows):
    audit(request, AuditLog.Action.REPORT_EXPORT, target=f"report:{query.kind}", format=fmt, rows=rows, **query.params())


@require_GET
def reports_page(request):
    query = parse_report(request.GET, request.company)
    params = query.params()
    context, cut = cut_rows(query, _context(request, query, TOP_PER_GROUP), MAX_PAGE_ROWS)
    context.update(
        {
            "cut": cut,
            "max_page_rows": MAX_PAGE_ROWS,
            "nav": "reports",
            "tabs": [(value, label, urlencode({**params, "kind": value})) for value, label in KINDS.items()],
            "groups": list(GROUPS.items()),
            "today": local_today(request.company),
            "max_days": MAX_DAYS,
            "export_query": urlencode(params),
        }
    )
    return render(request, "dashboard/reports/page.html", context)


@require_GET
def report_csv(request):
    query = parse_report(request.GET, request.company)
    context = _context(request, query, None)
    header, rows = csv_table(query, context, request.company.timezone)
    _audit_export(request, query, "csv", len(rows))
    return csv_response(query.filename("csv"), header, rows)


@require_GET
def report_pdf(request):
    query = parse_report(request.GET, request.company)
    context, cut = cut_rows(query, _context(request, query, TOP_PER_GROUP), MAX_PDF_ROWS)
    context.update({"cut": cut, "max_pdf_rows": MAX_PDF_ROWS, "generated": timezone.now()})
    pdf = html_to_pdf(render_to_string("dashboard/reports/print.html", context, request=request))
    _audit_export(request, query, "pdf", row_count(query, context))
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{query.filename("pdf")}"'
    return response
