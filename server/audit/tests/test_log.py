import pytest
from django.contrib import admin
from django.contrib.auth.models import AnonymousUser

from accounts.models import Role, User
from audit.log import audit
from audit.models import AuditLog

pytestmark = pytest.mark.django_db


def test_audit_records_user_company_ip_target_and_extra(rf, company):
    user = User.objects.create_user("a@este.test", "pw-1234567!", role=Role.COMPANY_ADMIN, company=company)
    request = rf.get("/", REMOTE_ADDR="203.0.113.7")
    request.user = user
    row = audit(request, AuditLog.Action.SCREENSHOT_VIEW, target="screenshot:7", employee=3)
    row.refresh_from_db()
    assert row.user == user
    assert row.company == company
    assert row.ip == "203.0.113.7"
    assert row.target == "screenshot:7"
    assert row.extra == {"employee": 3}
    assert row.at is not None


def test_request_company_wins_over_the_users_company(rf, other_company):
    root = User.objects.create_superuser("root@nexity.test", "pw-1234567!")
    request = rf.get("/")
    request.user = root
    request.company = other_company
    assert audit(request, AuditLog.Action.COMPANY_SWITCH).company == other_company


def test_anonymous_request_has_no_user_or_company(rf):
    request = rf.get("/")
    request.user = AnonymousUser()
    row = audit(request, AuditLog.Action.LOGIN, target="x")
    assert row.user is None and row.company is None


def test_admin_is_append_only(rf):
    model_admin = admin.site._registry[AuditLog]
    request = rf.get("/admin/")
    request.user = User.objects.create_superuser("root@nexity.test", "pw-1234567!")
    assert model_admin.has_view_permission(request)
    assert not model_admin.has_add_permission(request)
    assert not model_admin.has_change_permission(request)
    assert not model_admin.has_delete_permission(request)


def test_actor_names_the_user_when_the_request_has_none(rf, company):
    """Setting a password from an emailed link: nobody is signed in, but we know who it is."""
    member = User.objects.create_user("m@este.test", "pw-1234567!", role=Role.MANAGER, company=company)
    request = rf.get("/")
    request.user = AnonymousUser()
    row = audit(request, AuditLog.Action.PASSWORD_SET, target=f"user:{member.pk}", actor=member)
    assert row.user == member and row.company == company and row.extra == {}


def test_company_argument_names_the_company_when_the_request_has_none(rf, company):
    """The super-admin console runs with no company chosen; a row about one company still belongs to it."""
    root = User.objects.create_superuser("root@nexity.test", "pw-1234567!")
    request = rf.get("/")
    request.user = root
    row = audit(request, AuditLog.Action.COMPANY_CHANGE, target=f"company:{company.pk}", company=company, op="create")
    assert row.user == root and row.company == company and row.extra == {"op": "create"}
