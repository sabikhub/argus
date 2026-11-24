from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from accounts.usernames import canonical_email
from alerts.models import AlertRule, Severity
from alerts.params import normalize_params
from dashboard.services.alert_rules import ALL_PARAM_FIELDS, PARAM_FIELDS, email_list, params_from_form
from monitoring.models import TamperEvent


class TokenForm(forms.Form):
    token = forms.CharField(label=_("Code"), max_length=32, strip=True)


class LoginForm(AuthenticationForm):
    """Email + password. The email is trimmed and lower-cased before authenticate(), so django-axes and the
    backend both see the canonical address."""

    def clean_username(self):
        return canonical_email(self.cleaned_data.get("username"))


MINUTES_LABELS = {
    "device_offline": _("Alert when the PC has been offline for (minutes)"),
    "unproductive_over": _("Alert when today's unproductive time passes (minutes)"),
}


class AlertRuleForm(forms.Form):
    """The fields of one rule type. Params are validated by alerts.params.normalize_params and emails by
    AlertRule._clean_emails, the same checks AlertRule.save() runs; their messages land on the fields."""

    name = forms.CharField(label=_("Name"), max_length=120)
    severity = forms.ChoiceField(label=_("Severity"), choices=Severity.choices, initial=Severity.MEDIUM)
    minutes = forms.IntegerField(label=_("Minutes"), required=False, widget=forms.NumberInput(attrs={"inputmode": "numeric"}))
    only_open_session = forms.BooleanField(label=_("Only while someone is signed in to the PC"), required=False)
    kinds = forms.MultipleChoiceField(
        label=_("Which tampering"), required=False, choices=TamperEvent.Kind.choices,
        widget=forms.CheckboxSelectMultiple, help_text=_("None ticked means every kind."),
    )
    keywords = forms.CharField(
        label=_("Keywords"), required=False, widget=forms.Textarea(attrs={"rows": 6}),
        help_text=_("One per line. Matching ignores upper and lower case."),
    )
    notify_emails = forms.CharField(
        label=_("Email alerts to"), required=False, widget=forms.Textarea(attrs={"rows": 3}),
        help_text=_("Separate addresses with commas or new lines. Leave empty to email every company admin."),
    )
    active = forms.BooleanField(label=_("Active"), required=False, initial=True)

    def __init__(self, rule_type, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.rule_type = rule_type
        for name in set(ALL_PARAM_FIELDS) - set(PARAM_FIELDS[rule_type]):
            del self.fields[name]
        if "minutes" in self.fields:
            self.fields["minutes"].label = MINUTES_LABELS[rule_type]

    def clean(self):
        cleaned = super().clean()
        if self.errors:
            return cleaned
        try:
            cleaned["params"] = normalize_params(self.rule_type, params_from_form(self.rule_type, cleaned))
        except ValidationError as exc:
            self._attach(exc)
        try:
            cleaned["emails"] = AlertRule._clean_emails(email_list(cleaned.get("notify_emails")))
        except ValidationError as exc:
            self.add_error("notify_emails", exc)
        return cleaned

    def _attach(self, exc):
        """normalize_params raises {param: message}. Show each message on its field, or above the form."""
        if not hasattr(exc, "error_dict"):
            self.add_error(None, exc)
            return
        for key, errors in exc.error_dict.items():
            self.add_error(key if key in self.fields else None, errors)
