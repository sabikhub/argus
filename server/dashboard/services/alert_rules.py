"""Alert rules editor: the form fields of each rule type, and turning a form into AlertRule params.

alerts.params.normalize_params stays the only validator of params; this module only shapes the input.
"""
import re

from django.core.exceptions import ValidationError

from alerts.params import normalize_params

# Form fields per rule type. Each name is a key of that type's params in alerts/params.py.
PARAM_FIELDS = {
    "device_offline": ("minutes", "only_open_session"),
    "tamper": ("kinds",),
    "unproductive_over": ("minutes",),
    "keyword_screen": ("keywords",),
    "keyword_keys": ("keywords",),
}
ALL_PARAM_FIELDS = ("minutes", "only_open_session", "kinds", "keywords")


def lines(text):
    """The non-blank lines of a textarea, trimmed."""
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


def email_list(text):
    """The addresses in a textarea, separated by commas, semicolons or new lines, trimmed."""
    return [part.strip() for part in re.split(r"[,;\r\n]+", text or "") if part.strip()]


def params_from_form(rule_type, cleaned):
    """The params to give normalize_params(). A blank `minutes` is left out, so the type's default applies."""
    params = {}
    for name in PARAM_FIELDS[rule_type]:
        value = cleaned.get(name)
        if name == "minutes":
            if value is not None:
                params[name] = value
        elif name == "keywords":
            params[name] = lines(value)
        elif name == "kinds":
            params[name] = list(value or [])
        else:
            params[name] = bool(value)
    return params


def default_params(rule_type):
    try:
        return normalize_params(rule_type, {})
    except ValidationError:
        return {}  # keyword rules have no default keywords


def initial_for(rule_type, rule=None):
    """Form initial values: the rule's own, or the type's defaults for a new rule."""
    params = rule.params if rule is not None else default_params(rule_type)
    initial = {name: params[name] for name in PARAM_FIELDS[rule_type] if name in params}
    if "keywords" in initial:
        initial["keywords"] = "\n".join(initial["keywords"])
    if rule is not None:
        initial.update(
            name=rule.name, severity=rule.severity, active=rule.active, notify_emails="\n".join(rule.notify_emails)
        )
    return initial


def save_rule(rule, cleaned):
    """Copy a valid AlertRuleForm onto `rule` (its company and type already set) and save it."""
    rule.name = cleaned["name"]
    rule.severity = cleaned["severity"]
    rule.active = cleaned["active"]
    rule.params = cleaned["params"]
    rule.notify_emails = cleaned["emails"]
    rule.save()
    return rule
