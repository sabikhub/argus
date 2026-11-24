"""PCs and enrolment tokens on the settings pages."""
from django import forms
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

HEALTH_ITEMS = 4
HEALTH_TEXT = 40
TOKEN_STATES = {
    "active": gettext_lazy("Active"),
    "used_up": gettext_lazy("Used up"),
    "expired": gettext_lazy("Expired"),
    "revoked": gettext_lazy("Revoked"),
}


def health_summary(health):
    """Up to HEALTH_ITEMS "key: value" strings from the agent's last health report.

    Keys are sorted, nested values are skipped, and each part is cut to HEALTH_TEXT characters. The report
    comes from the PC, so it is only ever shown as escaped text.
    """
    if not isinstance(health, dict):
        return []
    items = []
    for key in sorted(health, key=str):
        value = health[key]
        if isinstance(value, bool):
            value = _("yes") if value else _("no")
        elif not isinstance(value, (int, float, str)):
            continue
        items.append(f"{str(key)[:HEALTH_TEXT]}: {str(value)[:HEALTH_TEXT]}")
        if len(items) == HEALTH_ITEMS:
            break
    return items


def token_state(token, now=None):
    """"revoked", "used_up", "expired" or "active", in that order of precedence."""
    now = now or timezone.now()
    if token.revoked:
        return "revoked"
    if token.uses >= token.max_uses:
        return "used_up"
    if token.expires_at <= now:
        return "expired"
    return "active"


class TokenForm(forms.Form):
    days = forms.IntegerField(label=gettext_lazy("Valid for (days)"), min_value=1, max_value=30, initial=7)
    max_uses = forms.IntegerField(label=gettext_lazy("How many PCs it can enrol"), min_value=1, max_value=200, initial=10)
