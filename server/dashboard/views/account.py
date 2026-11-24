from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth.views import PasswordResetConfirmView
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods

from accounts.models import User
from accounts.usernames import canonical_email
from audit.ip import client_ip
from audit.log import audit
from audit.models import AuditLog
from dashboard.access import no_company, public
from dashboard.services.passwords import ForgotPasswordForm, email_key, send_password_email
from dashboard.services.throttle import allow

FORGOT_LIMIT = 5
FORGOT_WINDOW = 3600


@no_company
@require_http_methods(["GET", "POST"])
def password_change(request):
    """Anyone signed in changes their own password. Works for a super admin with no company chosen."""
    form = PasswordChangeForm(request.user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        update_session_auth_hash(request, user)  # keeps this session (and its second factor) signed in
        audit(request, AuditLog.Action.PASSWORD_CHANGE, target=f"user:{user.pk}")
        messages.success(request, _("Your password is changed."))
        return redirect("dashboard:account_password")
    return render(request, "dashboard/account/password.html", {"nav": "account", "form": form})


@public
@require_http_methods(["GET", "POST"])
def password_forgot(request):
    """Always ends on the same "check your email" page, whether or not the address has an account."""
    form = ForgotPasswordForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if not allow(f"pwforgot:ip:{client_ip(request)}", FORGOT_LIMIT, FORGOT_WINDOW):
            return render(request, "dashboard/auth/password_throttled.html", status=429)
        email = canonical_email(form.cleaned_data["email"])
        if allow(f"pwforgot:email:{email_key(email)}", FORGOT_LIMIT, FORGOT_WINDOW):
            user = User.objects.filter(email__iexact=email, is_active=True).select_related("company").first()
            if user is not None:
                sent = send_password_email(user, "reset")
                audit(
                    request, AuditLog.Action.PASSWORD_RESET_REQUEST, target=f"user:{user.pk}", company=user.company,
                    sent=sent,
                )
        return redirect("dashboard:password_forgot_sent")
    return render(request, "dashboard/auth/password_forgot.html", {"form": form})


@public
@require_GET
def password_forgot_sent(request):
    return render(request, "dashboard/auth/password_forgot_sent.html")


class ArgusPasswordResetConfirmView(PasswordResetConfirmView):
    """The page an invitation or a reset link opens. Django checks the token and the new password."""

    template_name = "dashboard/auth/password_set.html"
    success_url = reverse_lazy("dashboard:login")
    post_reset_login = False

    def get_user(self, uidb64):
        """A deactivated user's link is invalid. The token alone would stay valid: Django's token hash does not
        include is_active."""
        user = super().get_user(uidb64)
        return user if user is not None and user.is_active else None

    def form_valid(self, form):
        response = super().form_valid(form)
        user = form.user
        audit(self.request, AuditLog.Action.PASSWORD_SET, target=f"user:{user.pk}", actor=user)
        messages.success(self.request, _("Your password is set. Sign in with it now."))
        return response


password_reset_confirm = public(ArgusPasswordResetConfirmView.as_view())
