from django.shortcuts import render
from django.utils.translation import gettext_lazy as _

from audit.log import audit
from audit.models import AuditLog
from dashboard.scoping import scoped
from dashboard.services.days import local_today
from dashboard.services.search import LIMIT, parse_search, run_search
from monitoring.models import Employee

KIND_CHOICES = [("", _("Everything")), ("screen", _("On screen")), ("keys", _("Typed"))]


def search_page(request):
    """Full-text search over what was typed and what was on screen, in the current company."""
    employees = list(scoped(Employee.objects.all(), request).order_by("name"))
    names = {e.pk: e.name for e in employees}
    today = local_today(request.company)
    form = parse_search(request.GET, set(names), today)
    results = run_search(request.user, request.company, form, names)
    if form.q:
        audit(request, AuditLog.Action.SEARCH, target="search", **form.audit_extra(), results=len(results))
    context = {
        "nav": "search",
        "form": form,
        "employees": employees,
        "results": results,
        "limit": LIMIT,
        "kinds": KIND_CHOICES,
        "today": today,
    }
    return render(request, "dashboard/search.html", context)
