from django.contrib import messages
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from audit.log import audit
from audit.models import AuditLog
from dashboard.access import company_admin_only
from dashboard.services.capture_settings import (
    CaptureForm,
    RetentionForm,
    UninstallPasswordForm,
    effective_json,
    initial_for,
    save_capture,
    set_uninstall_password,
)

RETENTION_FIELDS = ("video_retention_days", "data_retention_days")


def _audit(request, section, **extra):
    company = request.company
    audit(request, AuditLog.Action.SETTINGS_CHANGE, target=f"company:{company.pk}", section=section, **extra)


@company_admin_only
@require_http_methods(["GET", "POST"])
def capture(request):
    company = request.company
    form = CaptureForm(request.POST or None, initial=initial_for(company))
    if request.method == "POST" and form.is_valid():
        before = {"capture_config": company.capture_config, "stealth": company.stealth}
        save_capture(company, form.cleaned_data)
        _audit(request, "capture", before=before, capture_config=company.capture_config, stealth=company.stealth)
        messages.success(request, _("Saved. Each PC picks up the change the next time it fetches its settings."))
        return redirect("dashboard:settings_capture")
    context = {"nav": "settings", "form": form, "effective": effective_json(company)}
    return render(request, "dashboard/settings/capture.html", context)


@company_admin_only
@require_http_methods(["GET", "POST"])
def retention(request):
    company = request.company
    before = {name: getattr(company, name) for name in RETENTION_FIELDS}
    form = RetentionForm(request.POST or None, instance=company)
    if request.method == "POST" and form.is_valid():
        form.save(commit=False)
        company.save(update_fields=list(RETENTION_FIELDS))
        after = {name: getattr(company, name) for name in RETENTION_FIELDS}
        _audit(request, "retention", before=before, **after)
        if any(after[name] < before[name] for name in RETENTION_FIELDS):
            messages.warning(
                request,
                _("Saved. Data older than the new limits is deleted at tonight's clean-up (21:00 UTC) and cannot be recovered."),
            )
        else:
            messages.success(request, _("Saved."))
        return redirect("dashboard:settings_retention")
    return render(request, "dashboard/settings/retention.html", {"nav": "settings", "form": form, "current": before})


@company_admin_only
@require_http_methods(["GET", "POST"])
def uninstall_password(request):
    company = request.company
    form = UninstallPasswordForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        op = set_uninstall_password(company, form.cleaned_data["password1"])
        _audit(request, "uninstall_password", op=op)
        messages.success(request, _("Uninstall password saved. Each PC picks it up the next time it fetches its settings."))
        return redirect("dashboard:settings_uninstall")
    context = {"nav": "settings", "form": form, "is_set": bool(company.uninstall_password_hash)}
    return render(request, "dashboard/settings/uninstall.html", context)
