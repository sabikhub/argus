from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from accounts.models import Role, User
from audit.log import audit
from audit.models import AuditLog
from companies.models import Company
from dashboard.access import super_admin_only
from dashboard.services.health import server_health
from dashboard.services.recompute import RECOMPUTE_DAYS, mark_recent_days_dirty
from dashboard.services.superadmin import AdminInviteForm, CompanyForm, company_fields, company_rows, seats_used
from dashboard.services.users import invite_user


@super_admin_only
@require_GET
def company_list(request):
    return render(request, "dashboard/superadmin/companies.html", {"nav": "superadmin", "rows": company_rows()})


@super_admin_only
@require_http_methods(["GET", "POST"])
def company_new(request):
    form = CompanyForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        company = form.save()  # alerts.signals adds the default alert rules
        audit(
            request, AuditLog.Action.COMPANY_CHANGE, target=f"company:{company.pk}", company=company, op="create",
            fields=company_fields(company),
        )
        messages.success(request, _("%(name)s created. Invite its first admin below.") % {"name": company.name})
        return redirect("dashboard:superadmin_company", pk=company.pk)
    return render(request, "dashboard/superadmin/company_new.html", {"nav": "superadmin", "form": form})


def _edit_page(request, company, form, invite_form):
    context = {
        "nav": "superadmin",
        "subject": company,
        "form": form,
        "invite_form": invite_form,
        "seats_used": seats_used(company),
        "members": User.objects.filter(company=company).order_by("-is_active", "role", "email"),
    }
    return render(request, "dashboard/superadmin/company_edit.html", context)


@super_admin_only
@require_http_methods(["GET", "POST"])
def company_edit(request, pk):
    company = get_object_or_404(Company, pk=pk)
    before = company_fields(company)
    form = CompanyForm(request.POST or None, instance=company)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit(
            request, AuditLog.Action.COMPANY_CHANGE, target=f"company:{company.pk}", company=company, op="update",
            before=before, fields=company_fields(company),
        )
        if company.timezone != before["timezone"]:
            # Day boundaries moved: recompute the recent days in the new time zone.
            mark_recent_days_dirty(company, every_day=True)
            messages.success(
                request,
                _("Saved. Daily summaries for the last %(days)d days are recalculated within about 10 minutes.")
                % {"days": RECOMPUTE_DAYS},
            )
        else:
            messages.success(request, _("Saved."))
        return redirect("dashboard:superadmin_company", pk=company.pk)
    return _edit_page(request, company, form, AdminInviteForm())


@super_admin_only
@require_POST
def company_invite(request, pk):
    """Invite a company admin (the first one, usually) with the same email link as any other invite."""
    company = get_object_or_404(Company, pk=pk)
    invite = AdminInviteForm(request.POST)
    if invite.is_valid():
        data = invite.cleaned_data
        try:
            member, emailed = invite_user(company, data["email"], Role.COMPANY_ADMIN, data["name"], invited_by=request.user)
        except ValidationError as exc:
            invite.add_error(None, exc)
        else:
            audit(
                request, AuditLog.Action.USER_INVITE, target=f"user:{member.pk}", company=company, email=member.email,
                role=member.role, departments=[], emailed=emailed,
            )
            if emailed:
                messages.success(request, _("Invitation sent to %(email)s.") % {"email": member.email})
            else:
                messages.warning(
                    request, _("%(email)s is added, but the invitation email could not be sent.") % {"email": member.email}
                )
            return redirect("dashboard:superadmin_company", pk=company.pk)
    return _edit_page(request, company, CompanyForm(instance=company), invite)


@super_admin_only
@require_GET
def health(request):
    return render(request, "dashboard/superadmin/health.html", {"nav": "superadmin", "health": server_health()})
