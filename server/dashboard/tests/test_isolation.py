import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts.models import Role
from dashboard.scoping import SESSION_COMPANY_KEY
from dashboard.tests.helpers import add_shot, login_as

pytestmark = pytest.mark.django_db

# URLs about one object (an employee, or a screenshot of that employee).
OBJECT_URLS = [
    "dashboard:employee_timeline",
    "dashboard:employee_activity",
    "dashboard:employee_screenshots",
    "dashboard:screenshot_media",
]
# Pages listing many employees.
LIST_URLS = ["dashboard:overview", "dashboard:overview_partial", "dashboard:employees"]
# Sign-in, 2FA and company switching are covered by test_auth, test_twofactor and test_tenant.
ACCOUNT_URLS = {
    "dashboard:login", "dashboard:logout", "dashboard:otp_setup", "dashboard:otp_verify", "dashboard:switch_company",
}


@pytest.fixture(autouse=True)
def fake_presign(monkeypatch):
    monkeypatch.setattr("capture.storage.presign_get", lambda key, ttl=300: "https://s3.test/signed")


def url_for(name, employee):
    if name == "dashboard:screenshot_media":
        return reverse(name, args=[add_shot(employee, timezone.now()).pk])
    return reverse(name, args=[employee.pk])


def ok_status(name):
    return 302 if name == "dashboard:screenshot_media" else 200


def test_every_dashboard_url_is_in_this_suite():
    from dashboard.urls import urlpatterns

    assert {f"dashboard:{p.name}" for p in urlpatterns} == set(OBJECT_URLS) | set(LIST_URLS) | ACCOUNT_URLS


@pytest.mark.parametrize("name", OBJECT_URLS)
def test_other_company_object_is_404(admin_client, world, name):
    assert admin_client.get(url_for(name, world.rahim)).status_code == ok_status(name)
    assert admin_client.get(url_for(name, world.outsider)).status_code == 404


@pytest.mark.parametrize("name", OBJECT_URLS)
def test_manager_outside_their_departments_gets_404(client, make_user, world, company, name):
    manager = make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy])
    login_as(client, manager)
    assert client.get(url_for(name, world.rahim)).status_code == ok_status(name)
    assert client.get(url_for(name, world.karim)).status_code == 404


@pytest.mark.parametrize("name", OBJECT_URLS)
def test_super_admin_sees_only_the_chosen_company(super_client, world, other_company, name):
    session = super_client.session
    session[SESSION_COMPANY_KEY] = world.company.pk
    session.save()
    assert super_client.get(url_for(name, world.outsider)).status_code == 404
    session[SESSION_COMPANY_KEY] = other_company.pk
    session.save()
    assert super_client.get(url_for(name, world.outsider)).status_code == ok_status(name)


@pytest.mark.parametrize("name", LIST_URLS)
def test_list_pages_show_only_scoped_employees(admin_client, make_user, world, company, name):
    admin_html = admin_client.get(reverse(name)).content.decode()
    assert "Rahim" in admin_html and "Karim" in admin_html and "Outsider" not in admin_html
    manager_client = Client()
    login_as(manager_client, make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy]))
    manager_html = manager_client.get(reverse(name)).content.decode()
    assert "Rahim" in manager_html and "Karim" not in manager_html and "Outsider" not in manager_html


@pytest.mark.parametrize("name", OBJECT_URLS + LIST_URLS + ["dashboard:switch_company"])
def test_anonymous_is_sent_to_sign_in(client, world, name):
    url = url_for(name, world.rahim) if name in OBJECT_URLS else reverse(name)
    r = client.get(url)
    assert r.status_code == 302 and r.url.startswith("/app/login?next=")


def test_media_open_form_is_scoped_too(admin_client, client, make_user, world, company):
    """The lightbox form (?open=1) writes an audit row, so it must be as tightly scoped as the plain form."""
    from audit.models import AuditLog

    own = reverse("dashboard:screenshot_media", args=[add_shot(world.rahim, timezone.now()).pk])
    foreign = reverse("dashboard:screenshot_media", args=[add_shot(world.outsider, timezone.now()).pk])
    assert admin_client.get(foreign + "?open=1").status_code == 404
    assert not AuditLog.objects.filter(action=AuditLog.Action.SCREENSHOT_VIEW).exists()
    assert admin_client.get(own + "?open=1").status_code == 302
    assert AuditLog.objects.filter(action=AuditLog.Action.SCREENSHOT_VIEW).count() == 1

    login_as(client, make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy]))
    karim_shot = reverse("dashboard:screenshot_media", args=[add_shot(world.karim, timezone.now()).pk])
    assert client.get(karim_shot + "?open=1").status_code == 404
    assert AuditLog.objects.filter(action=AuditLog.Action.SCREENSHOT_VIEW).count() == 1


def test_media_thumb_form_is_scoped_too(admin_client, client, make_user, world, company):
    foreign = add_shot(world.outsider, timezone.now())
    foreign.thumb_key = "x/thumb.webp"
    foreign.save()
    assert admin_client.get(reverse("dashboard:screenshot_media", args=[foreign.pk]) + "?size=thumb").status_code == 404
    login_as(client, make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy]))
    karim_shot = reverse("dashboard:screenshot_media", args=[add_shot(world.karim, timezone.now()).pk])
    assert client.get(karim_shot + "?size=thumb").status_code == 404
    rahim_shot = reverse("dashboard:screenshot_media", args=[add_shot(world.rahim, timezone.now()).pk])
    assert client.get(rahim_shot + "?size=thumb").status_code == 302


@pytest.mark.parametrize("query", ["?open=1", "?size=thumb"])
def test_anonymous_media_forms_redirect_to_sign_in(client, world, query):
    pk = add_shot(world.rahim, timezone.now()).pk
    r = client.get(reverse("dashboard:screenshot_media", args=[pk]) + query)
    assert r.status_code == 302 and r.url.startswith("/app/login?next=")


def test_anonymous_media_open_form_redirects_to_sign_in(client, world):
    pk = add_shot(world.rahim, timezone.now()).pk
    r = client.get(reverse("dashboard:screenshot_media", args=[pk]) + "?open=1")
    assert r.status_code == 302 and r.url.startswith("/app/login?next=")
