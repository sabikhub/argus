from django.contrib import messages
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from alerts.models import AlertRule
from audit.log import audit
from audit.models import AuditLog
from dashboard.access import company_admin_only
from dashboard.forms import AlertRuleForm
from dashboard.scoping import get_scoped_or_404, scoped
from dashboard.services.alert_rules import initial_for, save_rule


def _audit(request, rule, op, **extra):
    audit(
        request, AuditLog.Action.ALERT_RULE_CHANGE, target=f"alert_rule:{rule.pk}", op=op, name=rule.name,
        type=rule.type, **extra,
    )


def _saved(rule):
    return {"params": rule.params, "severity": rule.severity, "active": rule.active, "notify_emails": rule.notify_emails}


def _form_page(request, form, rule, rule_type):
    context = {"nav": "alerts", "form": form, "rule": rule, "type_label": AlertRule.Type(rule_type).label}
    return render(request, "dashboard/alerts/rule_form.html", context)


@company_admin_only
@require_GET
def rule_list(request):
    rules = scoped(AlertRule.objects.all(), request).order_by("type", "name", "pk")
    return render(request, "dashboard/alerts/rules.html", {"nav": "alerts", "rules": rules})


@company_admin_only
@require_http_methods(["GET", "POST"])
def rule_new(request):
    """`?type=` picks the rule type; without a valid one, the page asks for it."""
    rule_type = request.GET.get("type", "")
    if rule_type not in AlertRule.Type.values:
        return render(request, "dashboard/alerts/rule_type.html", {"nav": "alerts", "types": AlertRule.Type.choices})
    form = AlertRuleForm(rule_type, request.POST or None, initial=initial_for(rule_type))
    if request.method == "POST" and form.is_valid():
        rule = save_rule(AlertRule(company=request.company, type=rule_type), form.cleaned_data)
        _audit(request, rule, "create", **_saved(rule))
        messages.success(request, _("Rule created."))
        return redirect("dashboard:alert_rules")
    return _form_page(request, form, None, rule_type)


@company_admin_only
@require_http_methods(["GET", "POST"])
def rule_edit(request, pk):
    rule = get_scoped_or_404(AlertRule.objects.all(), request, pk=pk)
    form = AlertRuleForm(rule.type, request.POST or None, initial=initial_for(rule.type, rule))
    if request.method == "POST" and form.is_valid():
        before = {"name": rule.name, **_saved(rule)}
        save_rule(rule, form.cleaned_data)
        _audit(request, rule, "update", before=before, **_saved(rule))
        messages.success(request, _("Rule saved."))
        return redirect("dashboard:alert_rules")
    return _form_page(request, form, rule, rule.type)


@company_admin_only
@require_POST
def rule_toggle(request, pk):
    rule = get_scoped_or_404(AlertRule.objects.all(), request, pk=pk)
    rule.active = not rule.active
    rule.save(update_fields=["active"])
    _audit(request, rule, "toggle", active=rule.active)
    messages.success(request, _("Rule turned on.") if rule.active else _("Rule turned off."))
    return redirect("dashboard:alert_rules")


@company_admin_only
@require_POST
def rule_delete(request, pk):
    """Alerts the rule raised are kept (Alert.rule is SET_NULL)."""
    rule = get_scoped_or_404(AlertRule.objects.all(), request, pk=pk)
    _audit(request, rule, "delete")
    rule.delete()
    messages.success(request, _("Rule deleted."))
    return redirect("dashboard:alert_rules")
