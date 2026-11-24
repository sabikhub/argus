from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone

from dashboard.scoping import resolve_company


def _is_htmx(request):
    return bool(request.headers.get("HX-Request"))


def _go(request, url):
    """Redirect. For HTMX requests, ask htmx for a full-page redirect so a page never lands inside a fragment."""
    if _is_htmx(request):
        response = HttpResponse(status=200)
        response["HX-Redirect"] = url
        return response
    return redirect(url)


class DashboardAccessMiddleware:
    """Gate for every view in the `dashboard` URL namespace.

    In order: signed in, then a company context. Task 5 adds the second-factor step between them.
    Sets request.company and activates the company time zone for the rest of the request.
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
            url = reverse("dashboard:login")
            if not _is_htmx(request):
                url = f"{url}?{urlencode({'next': request.get_full_path()})}"
            return _go(request, url)
        if getattr(view_func, "dashboard_no_company", False):
            return None
        company = resolve_company(request)
        if company is None:
            return _go(request, reverse("dashboard:switch_company"))
        request.company = company
        timezone.activate(ZoneInfo(company.timezone))
        return None
