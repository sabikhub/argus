"""The super-admin console: companies, their seats and their first admin."""
from dataclasses import dataclass
from zoneinfo import available_timezones

from django import forms
from django.db.models import Count
from django.utils.translation import gettext_lazy as _

from accounts.models import User
from dashboard.services.recompute import RECOMPUTE_DAYS
from companies.models import Company
from devices.models import Device


def timezone_choices():
    """IANA zones such as Asia/Dhaka, sorted. Legacy names without a region (EST5EDT, Factory) are left out."""
    return [(name, name) for name in sorted(tz for tz in available_timezones() if "/" in tz or tz == "UTC")]


class CompanyForm(forms.ModelForm):
    timezone = forms.ChoiceField(label=_("Time zone"), choices=timezone_choices, initial="Asia/Dhaka")
    seat_limit = forms.IntegerField(label=_("Seats (PCs)"), min_value=1, max_value=10000, initial=10)

    class Meta:
        model = Company
        fields = ["name", "timezone", "plan", "seat_limit", "stealth"]
        labels = {"name": _("Name"), "plan": _("Plan"), "stealth": _("Stealth mode")}
        help_texts = {"stealth": _("No tray icon on the PCs. The company admin can change it later.")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["timezone"].help_text = _(
                "If you change it, existing daily summaries will be recomputed for the last %(days)d days."
            ) % {"days": RECOMPUTE_DAYS}


class AdminInviteForm(forms.Form):
    email = forms.EmailField(label=_("Email"), max_length=254)
    name = forms.CharField(label=_("Name"), max_length=200, required=False)


@dataclass(frozen=True)
class CompanyRow:
    company: Company
    seats_used: int
    users: int


def _per_company(queryset):
    return dict(queryset.values("company_id").annotate(n=Count("pk")).values_list("company_id", "n"))


def seats_used(company):
    """PCs that count against the seat limit: every device not revoked (what enrolment checks)."""
    return Device.objects.filter(company=company, revoked=False).count()


def company_rows():
    """Every company with its seats used and its active dashboard users."""
    seats = _per_company(Device.objects.filter(revoked=False))
    users = _per_company(User.objects.filter(company__isnull=False, is_active=True))
    return [CompanyRow(c, seats.get(c.pk, 0), users.get(c.pk, 0)) for c in Company.objects.order_by("name", "pk")]


def company_fields(company):
    """The company as audit `extra`."""
    return {
        "name": company.name,
        "timezone": company.timezone,
        "plan": company.plan,
        "seat_limit": company.seat_limit,
        "stealth": company.stealth,
    }
