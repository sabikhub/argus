"""Links that let someone set their password: invitations and "forgot your password?".

Both use Django's default_token_generator. A link stops working after PASSWORD_RESET_TIMEOUT, once the password
is set, and after the user next signs in. Links use ARGUS_PUBLIC_BASE_URL, never the request's Host header.
"""
import hashlib
import logging
from smtplib import SMTPException

from django import forms
from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.utils.translation import gettext_lazy as _

log = logging.getLogger(__name__)
TEMPLATES = {"invite": "dashboard/emails/invite", "reset": "dashboard/emails/password_reset"}


def password_link(user):
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    return settings.ARGUS_PUBLIC_BASE_URL + reverse("dashboard:password_reset_confirm", args=[uid, token])


def send_password_email(user, kind, invited_by=None):
    """Email `user` a link to set a password ("invite" or "reset"). Returns False, and logs, when the mail
    server refused it."""
    context = {
        "user": user,
        "email": user.email,
        "company": user.company,
        "invited_by": invited_by,
        "link": password_link(user),
        "days": settings.PASSWORD_RESET_TIMEOUT // 86400,
    }
    base = TEMPLATES[kind]
    subject = " ".join(render_to_string(f"{base}_subject.txt", context).split())
    body = render_to_string(f"{base}.txt", context)
    try:
        send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [user.email])
    except (SMTPException, OSError):
        log.exception("password email failed user=%s kind=%s", user.pk, kind)
        return False
    return True


def email_key(email):
    """The throttle key for an address (hashed, so addresses never sit in the cache)."""
    return hashlib.sha256(email.encode()).hexdigest()


class ForgotPasswordForm(forms.Form):
    email = forms.EmailField(label=_("Email"), max_length=254)
