"""Dashboard users of one company: invites, role changes, deactivation and two-factor resets.

Guard rails: nobody changes their own role, active state or second factor here, and a company always keeps
at least one active company admin. The company's active admin rows are locked while a change is checked.
"""
from django import forms
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django_otp.plugins.otp_static.models import StaticDevice
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.models import Role, User
from accounts.usernames import canonical_email
from companies.models import Department
from dashboard.services.passwords import send_password_email

COMPANY_ROLES = (Role.COMPANY_ADMIN, Role.MANAGER)
ROLE_CHOICES = [(Role.COMPANY_ADMIN, gettext_lazy("Company admin")), (Role.MANAGER, gettext_lazy("Manager"))]


class Refused(Exception):
    """A change the guard rails do not allow. str(exc) is the message for the person who tried."""


def _email_taken():
    return ValidationError({"email": _("This email address already has an Argus account.")})


def invite_user(company, email, role, name="", departments=(), invited_by=None):
    """Create a company user with no usable password and email them a link to set one.

    Returns (user, emailed). A failed email leaves the account in place ("Forgot your password?" works too).
    Emails are unique across all companies, ignoring case.
    """
    if role not in COMPANY_ROLES:
        raise ValueError(f"role must be one of {COMPANY_ROLES}")
    email = canonical_email(email)
    if User.objects.filter(email__iexact=email).exists():
        raise _email_taken()
    try:
        with transaction.atomic():
            user = User.objects.create_user(email, None, role=role, company=company, name=name.strip())
            user.managed_departments.set(departments if role == Role.MANAGER else [])
    except IntegrityError:  # the same address invited a moment ago
        raise _email_taken()
    return user, send_password_email(user, "invite", invited_by=invited_by)


def _lock_active_admins(company):
    """Lock and return the pks of the company's active company admins."""
    return set(
        User.objects.select_for_update()
        .filter(company=company, role=Role.COMPANY_ADMIN, is_active=True)
        .values_list("pk", flat=True)
    )


def _keep_an_admin(user, admins):
    if admins == {user.pk}:
        raise Refused(_("This is the company's last active admin. Make someone else an admin first."))


def change_user(actor, user, role, name, departments=()):
    """Set `user`'s name, role and (for managers) departments. Admins see every department, so theirs are cleared."""
    if role not in COMPANY_ROLES:
        raise ValueError(f"role must be one of {COMPANY_ROLES}")
    with transaction.atomic():
        admins = _lock_active_admins(user.company)
        user.refresh_from_db(fields=["role", "is_active"])
        if user.role == Role.COMPANY_ADMIN and role != Role.COMPANY_ADMIN:
            if user.pk == actor.pk:
                raise Refused(_("You cannot remove your own admin role. Ask another admin."))
            _keep_an_admin(user, admins)
        user.name = name.strip()
        user.role = role
        user.save(update_fields=["name", "role"])
        user.managed_departments.set(departments if role == Role.MANAGER else [])
    return user


def set_active(actor, user, active):
    """Deactivate or reactivate `user`. A deactivated user's sessions stop working at once (Django's auth
    backend refuses inactive users)."""
    with transaction.atomic():
        admins = _lock_active_admins(user.company)
        user.refresh_from_db(fields=["role", "is_active"])
        if not active:
            if user.pk == actor.pk:
                raise Refused(_("You cannot deactivate yourself."))
            _keep_an_admin(user, admins)
        user.is_active = active
        user.save(update_fields=["is_active"])
    return user


def reset_two_factor(actor, user):
    """Delete every TOTP and static (backup-code) device of `user`. Returns how many of each went."""
    if user.pk == actor.pk:
        raise Refused(_("You cannot reset your own two-factor sign-in here. Ask another admin."))
    with transaction.atomic():
        totp = TOTPDevice.objects.filter(user=user)
        static = StaticDevice.objects.filter(user=user)
        counts = {"totp": totp.count(), "static": static.count()}
        totp.delete()
        static.delete()
    return counts


class UserForm(forms.Form):
    name = forms.CharField(label=gettext_lazy("Name"), max_length=200, required=False)
    role = forms.ChoiceField(label=gettext_lazy("Role"), choices=ROLE_CHOICES, initial=Role.MANAGER)
    departments = forms.ModelMultipleChoiceField(
        label=gettext_lazy("Departments"), queryset=Department.objects.none(), required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=gettext_lazy("Managers see only employees in these departments. Admins see everyone."),
    )

    def __init__(self, company, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["departments"].queryset = Department.objects.filter(company=company).order_by("name")


class InviteForm(UserForm):
    email = forms.EmailField(label=gettext_lazy("Email"), max_length=254)
    field_order = ["email", "name", "role", "departments"]
