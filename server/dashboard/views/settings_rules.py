from django.contrib import messages
from django.db.models import F
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from analytics.models import ProductivityRule
from audit.log import audit
from audit.models import AuditLog
from dashboard.access import company_admin_only
from dashboard.scoping import get_scoped_or_404, scoped
from dashboard.services.productivity_rules import DUPLICATE, ProductivityRuleForm, rule_fields
from dashboard.services.recompute import RECOMPUTE_DAYS, mark_recent_days_dirty
from dashboard.services.saving import save_unique


def _recompute(company, *department_ids):
    """A company-wide rule (department None) touches everyone; department rules touch only their employees."""
    if None in department_ids:
        mark_recent_days_dirty(company)
    else:
        mark_recent_days_dirty(company, department_ids=set(department_ids))


def _changed(request, rule, op, before_department=None, **extra):
    """After any change: recompute recent summaries, audit, and say when the numbers update. An edit passes
    the rule's department before the change too, since a rule moved between departments touches both."""
    if op == "update":
        _recompute(request.company, rule.department_id, before_department)
    else:
        _recompute(request.company, rule.department_id)
    audit(
        request, AuditLog.Action.SETTINGS_CHANGE, target=f"productivity_rule:{rule.pk}", section="productivity_rules",
        op=op, **rule_fields(rule), **extra,
    )
    messages.success(
        request,
        _("Saved. Summaries for the last %(days)d days are recalculated within about 10 minutes.") % {"days": RECOMPUTE_DAYS},
    )


@company_admin_only
@require_http_methods(["GET", "POST"])
def rule_list(request):
    """The rules, and a form to add one."""
    form = ProductivityRuleForm(request.company, request.POST or None, instance=ProductivityRule(company=request.company))
    if request.method == "POST" and form.is_valid():
        rule = save_unique(form, "pattern", DUPLICATE)
        if rule is not None:
            _changed(request, rule, "create")
            return redirect("dashboard:settings_rules")
    rules = scoped(ProductivityRule.objects.select_related("department"), request).order_by(
        F("department__name").asc(nulls_first=True), "match_type", "pattern"
    )
    return render(request, "dashboard/settings/rules.html", {"nav": "settings", "form": form, "rules": rules})


@company_admin_only
@require_http_methods(["GET", "POST"])
def rule_edit(request, pk):
    rule = get_scoped_or_404(ProductivityRule.objects.all(), request, pk=pk)
    before = rule_fields(rule)  # before binding: is_valid() copies the posted values onto the instance
    form = ProductivityRuleForm(request.company, request.POST or None, instance=rule)
    if request.method == "POST" and form.is_valid() and save_unique(form, "pattern", DUPLICATE) is not None:
        _changed(request, rule, "update", before_department=before["department"], before=before)
        return redirect("dashboard:settings_rules")
    return render(request, "dashboard/settings/rule_form.html", {"nav": "settings", "form": form, "rule": rule})


@company_admin_only
@require_POST
def rule_delete(request, pk):
    rule = get_scoped_or_404(ProductivityRule.objects.all(), request, pk=pk)
    _changed(request, rule, "delete")
    rule.delete()
    return redirect("dashboard:settings_rules")
