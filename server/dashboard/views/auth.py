from django.contrib.auth import logout
from django.contrib.auth.views import LoginView
from django.shortcuts import redirect
from django.views.decorators.http import require_POST

from audit.log import audit
from audit.models import AuditLog
from dashboard.access import otp_step, public


class DashboardLoginView(LoginView):
    """Email + password. django-axes counts failures through the auth backend and signals."""

    template_name = "dashboard/auth/login.html"
    redirect_authenticated_user = True

    def form_valid(self, form):
        response = super().form_valid(form)
        audit(self.request, AuditLog.Action.LOGIN, target=f"user:{self.request.user.pk}")
        return response


login_view = public(DashboardLoginView.as_view())


@otp_step
@require_POST
def logout_view(request):
    audit(request, AuditLog.Action.LOGOUT, target=f"user:{request.user.pk}")
    logout(request)
    return redirect("dashboard:login")
