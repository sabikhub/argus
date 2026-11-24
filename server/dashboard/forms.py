from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.utils.translation import gettext_lazy as _

from accounts.usernames import canonical_email


class TokenForm(forms.Form):
    token = forms.CharField(label=_("Code"), max_length=32, strip=True)


class LoginForm(AuthenticationForm):
    """Email + password. The email is trimmed and lower-cased before authenticate(), so django-axes and the
    backend both see the canonical address."""

    def clean_username(self):
        return canonical_email(self.cleaned_data.get("username"))
