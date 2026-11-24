from django.contrib.auth import logout
from django.contrib.auth.views import LoginView
from django.shortcuts import redirect
from django.views.decorators.http import require_POST
from django_otp import user_has_device

from audit.log import audit
from audit.models import AuditLog
from dashboard.access import otp_step, public
from dashboard.forms import LoginForm
from dashboard.services.twofactor import otp_required


class DashboardLoginView(LoginView):
    """Email + password. django-axes counts failures through the auth backend and signals."""

    template_name = "dashboard/auth/login.html"
    form_class = LoginForm
    redirect_authenticated_user = True

    def form_valid(self, form):
        response = super().form_valid(form)
        user = self.request.user
        # LOGIN means fully signed in. Anyone who still owes a second factor (a confirmed device to verify,
        # or a role that must set one up) gets PASSWORD_OK now and LOGIN from the 2FA views.
        needs_otp = user_has_device(user, confirmed=True) or otp_required(user)
        audit(self.request, AuditLog.Action.PASSWORD_OK if needs_otp else AuditLog.Action.LOGIN, target=f"user:{user.pk}")
        return response


login_view = public(DashboardLoginView.as_view())


@otp_step
@require_POST
def logout_view(request):
    audit(request, AuditLog.Action.LOGOUT, target=f"user:{request.user.pk}")
    logout(request)
    return redirect("dashboard:login")
