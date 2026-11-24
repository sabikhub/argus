from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from audit.log import audit
from audit.models import AuditLog
from companies.models import Company
from dashboard.access import company_admin_only
from dashboard.scoping import get_scoped_or_404, scoped
from dashboard.services.devices import TOKEN_STATES, TokenForm, health_summary, token_state
from devices.models import Device, EnrollmentToken


@company_admin_only
@require_GET
def devices(request):
    pcs = list(scoped(Device.objects.all(), request).order_by("revoked", "hostname"))
    context = {
        "nav": "settings",
        "rows": [(pc, health_summary(pc.health)) for pc in pcs],
        "in_use": sum(1 for pc in pcs if not pc.revoked),
        "seat_limit": request.company.seat_limit,
    }
    return render(request, "dashboard/settings/devices.html", context)


@company_admin_only
@require_POST
def device_revoke(request, pk):
    """`revoked=1` revokes (the default), `revoked=0` restores while a seat is free."""
    pc = get_scoped_or_404(Device.objects.all(), request, pk=pk)
    revoke = request.POST.get("revoked", "1") != "0"
    if revoke == pc.revoked:
        return redirect("dashboard:settings_devices")
    with transaction.atomic():
        if not revoke:
            # The same lock enrolment takes, so a restore and an enrolment (or two restores) cannot both take
            # the last seat.
            company = Company.objects.select_for_update().get(pk=pc.company_id)
            if Device.objects.filter(company=company, revoked=False).count() >= company.seat_limit:
                messages.error(
                    request,
                    _("No seat is free (%(n)d of %(n)d in use). Revoke another PC first.") % {"n": company.seat_limit},
                )
                return redirect("dashboard:settings_devices")
        pc.revoked = revoke
        pc.save(update_fields=["revoked"])
    audit(request, AuditLog.Action.DEVICE_REVOKE, target=f"device:{pc.pk}", hostname=pc.hostname, revoked=revoke)
    if revoke:
        messages.success(request, _("%(pc)s is revoked. It can no longer send data.") % {"pc": pc.hostname})
    else:
        messages.success(request, _("%(pc)s is restored.") % {"pc": pc.hostname})
    return redirect("dashboard:settings_devices")


@company_admin_only
@require_http_methods(["GET", "POST"])
def tokens(request):
    """The tokens, and a form for a new one. A new token's raw value is on the response page and nowhere else."""
    form = TokenForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        days, max_uses = form.cleaned_data["days"], form.cleaned_data["max_uses"]
        token, raw = EnrollmentToken.issue(request.company, days=days, max_uses=max_uses)
        audit(
            request, AuditLog.Action.TOKEN_ISSUE, target=f"enrollment_token:{token.pk}", days=days, max_uses=max_uses,
            expires_at=token.expires_at.isoformat(),
        )
        context = {"nav": "settings", "token": token, "raw": raw, "server_url": settings.ARGUS_PUBLIC_BASE_URL}
        return render(request, "dashboard/settings/token_issued.html", context)
    now = timezone.now()
    rows = []
    for token in scoped(EnrollmentToken.objects.all(), request).order_by("-created_at", "-pk"):
        state = token_state(token, now)
        rows.append((token, state, TOKEN_STATES[state]))
    return render(request, "dashboard/settings/tokens.html", {"nav": "settings", "form": form, "rows": rows})


@company_admin_only
@require_POST
def token_revoke(request, pk):
    token = get_scoped_or_404(EnrollmentToken.objects.all(), request, pk=pk)
    if not token.revoked:
        token.revoked = True
        token.save(update_fields=["revoked"])
        audit(request, AuditLog.Action.TOKEN_REVOKE, target=f"enrollment_token:{token.pk}")
        messages.success(request, _("Token revoked. PCs already enrolled with it keep working."))
    return redirect("dashboard:settings_tokens")
