from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from accounts.models import User
from audit.log import audit
from audit.models import AuditLog
from dashboard.access import company_admin_only
from dashboard.scoping import get_scoped_or_404, scoped
from dashboard.services.users import (
    InviteForm,
    Refused,
    UserForm,
    change_user,
    invite_user,
    reset_two_factor,
    set_active,
)


def _department_ids(member):
    return sorted(member.managed_departments.values_list("pk", flat=True))


def _member(request, pk):
    """A user of the company being worked in (scope_for_user limits User by company like any tenant row)."""
    return get_scoped_or_404(User.objects.all(), request, pk=pk)


@company_admin_only
@require_GET
def user_list(request):
    members = scoped(User.objects.prefetch_related("managed_departments"), request).order_by("-is_active", "email")
    return render(request, "dashboard/settings/users.html", {"nav": "settings", "members": members})


@company_admin_only
@require_http_methods(["GET", "POST"])
def user_invite(request):
    form = InviteForm(request.company, request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            member, emailed = invite_user(
                request.company, data["email"], data["role"], data["name"], data["departments"], invited_by=request.user
            )
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            audit(
                request, AuditLog.Action.USER_INVITE, target=f"user:{member.pk}", email=member.email, role=member.role,
                departments=_department_ids(member), emailed=emailed,
            )
            if emailed:
                messages.success(request, _("Invitation sent to %(email)s.") % {"email": member.email})
            else:
                messages.warning(
                    request,
                    _("%(email)s is added, but the invitation email could not be sent. They can use “Forgot your password?” on the sign-in page.")
                    % {"email": member.email},
                )
            return redirect("dashboard:settings_users")
    return render(request, "dashboard/settings/user_invite.html", {"nav": "settings", "form": form})


@company_admin_only
@require_http_methods(["GET", "POST"])
def user_edit(request, pk):
    member = _member(request, pk)
    initial = {"name": member.name, "role": member.role, "departments": member.managed_departments.all()}
    form = UserForm(request.company, request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        before = {"name": member.name, "role": member.role, "departments": _department_ids(member)}
        data = form.cleaned_data
        try:
            change_user(request.user, member, data["role"], data["name"], data["departments"])
        except Refused as exc:
            form.add_error(None, str(exc))
        else:
            audit(
                request, AuditLog.Action.USER_CHANGE, target=f"user:{member.pk}", op="update", before=before,
                name=member.name, role=member.role, departments=_department_ids(member),
            )
            messages.success(request, _("%(email)s saved.") % {"email": member.email})
            return redirect("dashboard:settings_users")
    context = {"nav": "settings", "form": form, "member": member, "is_self": member.pk == request.user.pk}
    return render(request, "dashboard/settings/user_form.html", context)


@company_admin_only
@require_POST
def user_active(request, pk):
    """`active=1` reactivates; anything else deactivates."""
    member = _member(request, pk)
    active = request.POST.get("active") == "1"
    try:
        set_active(request.user, member, active)
    except Refused as exc:
        messages.error(request, str(exc))
        return redirect("dashboard:settings_user_edit", pk=member.pk)
    audit(
        request, AuditLog.Action.USER_CHANGE, target=f"user:{member.pk}", op="reactivate" if active else "deactivate",
        email=member.email,
    )
    if active:
        messages.success(request, _("%(email)s can sign in again.") % {"email": member.email})
    else:
        messages.success(request, _("%(email)s is deactivated and signed out.") % {"email": member.email})
    return redirect("dashboard:settings_users")


@company_admin_only
@require_POST
def user_reset_2fa(request, pk):
    member = _member(request, pk)
    try:
        counts = reset_two_factor(request.user, member)
    except Refused as exc:
        messages.error(request, str(exc))
        return redirect("dashboard:settings_user_edit", pk=member.pk)
    audit(request, AuditLog.Action.OTP_RESET, target=f"user:{member.pk}", email=member.email, **counts)
    messages.success(
        request,
        _("Two-factor sign-in reset for %(email)s. Admins set it up again at their next sign-in.") % {"email": member.email},
    )
    return redirect("dashboard:settings_user_edit", pk=member.pk)
