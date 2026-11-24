import pytest
from django.test import Client

from accounts.models import Role
from audit.models import AuditLog
from dashboard.tests.helpers import PASSWORD, login_as

pytestmark = pytest.mark.django_db
LOGIN = "/app/login"


@pytest.fixture
def manager(make_user, company):
    # Managers are not forced into 2FA, so these tests stay valid after Task 5.
    return make_user(Role.MANAGER, company, email="m@este.test")


def test_login_page_renders(client):
    r = client.get(LOGIN)
    assert r.status_code == 200
    assert b'name="username"' in r.content and b'autocomplete="current-password"' in r.content


def test_login_success_redirects_and_is_audited(client, manager, company):
    r = client.post(LOGIN, {"username": "m@este.test", "password": PASSWORD})
    assert r.status_code == 302 and r.url == "/app/"
    row = AuditLog.objects.get(action=AuditLog.Action.LOGIN)
    assert row.user == manager and row.company == company and row.ip == "127.0.0.1"


def test_login_failure_shows_an_error(client, manager):
    r = client.post(LOGIN, {"username": "m@este.test", "password": "wrong-password"})
    assert r.status_code == 200 and b'role="alert"' in r.content
    assert not AuditLog.objects.filter(action=AuditLog.Action.LOGIN).exists()


def test_lockout_after_five_failures(client, manager):
    for _ in range(4):
        assert client.post(LOGIN, {"username": "m@este.test", "password": "nope"}).status_code == 200
    r = client.post(LOGIN, {"username": "m@este.test", "password": "nope"})
    assert r.status_code == 429
    assert b"Too many attempts" in r.content and b"30" in r.content
    r = client.post(LOGIN, {"username": "m@este.test", "password": PASSWORD})
    assert r.status_code == 429
    assert "_auth_user_id" not in client.session


def test_lockout_is_per_username_and_ip(client, manager, make_user, company):
    make_user(Role.MANAGER, company, email="other@este.test")
    for _ in range(5):
        client.post(LOGIN, {"username": "m@este.test", "password": "nope"})
    assert client.post(LOGIN, {"username": "other@este.test", "password": PASSWORD}).status_code == 302
    elsewhere = Client(REMOTE_ADDR="198.51.100.9")
    assert elsewhere.post(LOGIN, {"username": "m@este.test", "password": PASSWORD}).status_code == 302


def test_dashboard_requires_login(client):
    r = client.get("/app/")
    assert r.status_code == 302 and r.url == "/app/login?next=%2Fapp%2F"


def test_htmx_request_gets_a_full_page_redirect(client):
    r = client.get("/app/", HTTP_HX_REQUEST="true")
    assert r.status_code == 200 and r["HX-Redirect"] == "/app/login"


def test_logout_is_post_only_and_audited(client, manager):
    login_as(client, manager)
    assert client.get("/app/logout").status_code == 405
    r = client.post("/app/logout")
    assert r.status_code == 302 and r.url == "/app/login"
    assert AuditLog.objects.filter(action=AuditLog.Action.LOGOUT, user=manager).exists()
    assert client.get("/app/").status_code == 302


def test_post_without_csrf_token_is_rejected(manager):
    strict = Client(enforce_csrf_checks=True)
    login_as(strict, manager)
    assert strict.post("/app/logout").status_code == 403


def test_signed_in_admin_sees_overview(admin_client):
    r = admin_client.get("/app/")
    assert r.status_code == 200 and b"Overview" in r.content


def test_email_is_case_insensitive_at_sign_in(client, manager):
    r = client.post(LOGIN, {"username": "  M@ESTE.test ", "password": PASSWORD})
    assert r.status_code == 302 and r.url == "/app/"
    assert int(client.session["_auth_user_id"]) == manager.pk


def test_lockout_counts_across_case_variants(client, manager):
    for variant in ("m@este.test", "M@este.test", "m@ESTE.TEST", " M@Este.Test", "m@este.TEST "):
        client.post(LOGIN, {"username": variant, "password": "nope"})
    r = client.post(LOGIN, {"username": "m@este.test", "password": PASSWORD})
    assert r.status_code == 429
    assert "_auth_user_id" not in client.session
