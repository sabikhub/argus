from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django_otp import user_has_device

from dashboard.scoping import resolve_company
from dashboard.services.twofactor import otp_required


def _is_htmx(request):
    return bool(request.headers.get("HX-Request"))


def _go(request, url):
    """Redirect. For HTMX requests, ask htmx for a full-page redirect so a page never lands inside a fragment."""
    if _is_htmx(request):
        response = HttpResponse(status=200)
        response["HX-Redirect"] = url
        return response
    return redirect(url)


def _with_next(request, url):
    if _is_htmx(request):
        return url
    return f"{url}?{urlencode({'next': request.get_full_path()})}"


class DashboardAccessMiddleware:
    """Gate for every view in the `dashboard` URL namespace.

    1. Signed in, or go to the sign-in page.
    2. Second factor: someone with a confirmed device must verify. Admins and super admins without
       one must set one up. Managers without one pass.
    3. A company: request.company is set, and the company time zone is active for the rest of the request.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            return self.get_response(request)
        finally:
            timezone.deactivate()

    def process_view(self, request, view_func, view_args, view_kwargs):
        match = request.resolver_match
        if match is None or match.namespace != "dashboard" or getattr(view_func, "dashboard_public", False):
            return None
        user = request.user
        if not user.is_authenticated:
            return _go(request, _with_next(request, reverse("dashboard:login")))
        if not user.is_verified() and not getattr(view_func, "dashboard_otp_step", False):
            if user_has_device(user, confirmed=True):
                return _go(request, _with_next(request, reverse("dashboard:otp_verify")))
            if otp_required(user):
                return _go(request, reverse("dashboard:otp_setup"))
        if getattr(view_func, "dashboard_no_company", False):
            return None
        company = resolve_company(request)
        if company is None:
            return _go(request, reverse("dashboard:switch_company"))
        request.company = company
        timezone.activate(ZoneInfo(company.timezone))
        return None
