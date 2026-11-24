import pytest
from django.contrib.sessions.backends.db import SessionStore
from django.http import HttpResponse
from django.urls import resolve
from django.utils import timezone

from accounts.models import Role
from audit.models import AuditLog
from dashboard.middleware import DashboardAccessMiddleware
from dashboard.scoping import SESSION_COMPANY_KEY

pytestmark = pytest.mark.django_db


def test_super_admin_must_choose_a_company(super_client):
    r = super_client.get("/app/")
    assert r.status_code == 302 and r.url == "/app/switch-company"


def test_super_admin_switches_company_and_it_is_audited(super_client, super_admin, company, other_company):
    r = super_client.get("/app/switch-company")
    assert r.status_code == 200 and b"Este Medical" in r.content and b"Other Co" in r.content
    r = super_client.post("/app/switch-company", {"company": other_company.pk})
    assert r.status_code == 302 and r.url == "/app/"
    assert super_client.session[SESSION_COMPANY_KEY] == other_company.pk
    row = AuditLog.objects.get(action=AuditLog.Action.COMPANY_SWITCH)
    assert row.user == super_admin and row.company == other_company
    assert row.target == f"company:{other_company.pk}" and row.extra == {"name": "Other Co"}
    r = super_client.get("/app/")
    assert r.status_code == 200 and b"Other Co" in r.content


def test_switch_to_unknown_company_is_404(super_client):
    assert super_client.post("/app/switch-company", {"company": "999999"}).status_code == 404
    assert super_client.post("/app/switch-company", {"company": "abc"}).status_code == 404


def test_company_users_cannot_switch(admin_client, other_company):
    assert admin_client.get("/app/switch-company").status_code == 404
    assert admin_client.post("/app/switch-company", {"company": other_company.pk}).status_code == 404


def test_company_admin_works_in_own_company(admin_client):
    assert b"Este Medical" in admin_client.get("/app/").content


def test_middleware_sets_company_and_local_timezone(rf, make_user, company):
    user = make_user(Role.MANAGER, company, email="m@este.test")
    user.is_verified = lambda: False  # added by OTPMiddleware; managers without a device are not forced
    request = rf.get("/app/")
    request.user = user
    request.session = SessionStore()
    request.resolver_match = resolve("/app/")
    seen = {}

    def get_response(req):
        assert middleware.process_view(req, req.resolver_match.func, (), {}) is None
        seen["tz"] = timezone.get_current_timezone_name()
        return HttpResponse()

    middleware = DashboardAccessMiddleware(get_response)
    middleware(request)
    assert seen["tz"] == "Asia/Dhaka"
    assert request.company == company
    assert timezone.get_current_timezone_name() == "UTC"
