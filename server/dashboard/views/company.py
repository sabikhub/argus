from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from accounts.models import Role
from audit.log import audit
from audit.models import AuditLog
from companies.models import Company
from dashboard.access import no_company
from dashboard.scoping import SESSION_COMPANY_KEY, set_company


@no_company
@require_http_methods(["GET", "POST"])
def switch_company(request):
    """Super admins choose the company they work in. Everyone else gets a 404."""
    if request.user.role != Role.SUPER_ADMIN:
        raise Http404
    companies = Company.objects.order_by("name")
    if request.method == "POST":
        try:
            company = companies.get(pk=int(request.POST.get("company", "")))
        except (ValueError, Company.DoesNotExist):
            raise Http404
        set_company(request, company)
        audit(request, AuditLog.Action.COMPANY_SWITCH, target=f"company:{company.pk}", name=company.name)
        return redirect("dashboard:overview")
    context = {"companies": companies, "current_id": request.session.get(SESSION_COMPANY_KEY)}
    return render(request, "dashboard/switch_company.html", context)
