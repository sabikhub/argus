import re
from datetime import datetime, timedelta

import pytest
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.core import mail
from django.core.cache import cache
from django.test import Client

from audit.models import AuditLog
from dashboard.services.passwords import password_link
from dashboard.services.throttle import allow
from dashboard.tests.helpers import PASSWORD

pytestmark = pytest.mark.django_db
FORGOT = "/app/password/forgot"
SENT = "/app/password/forgot/sent"
NEW = "Shapla-river-boat-2026"


@pytest.fixture(autouse=True)
def private_cache(settings):
    """A private in-memory cache: the throttle must never touch the shared dev Redis."""
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "pw"}}
    cache.clear()
    yield
    cache.clear()


def emailed_path(message, settings):
    link = re.search(r"https?://\S+/app/password/reset/\S+", message.body).group(0)
    assert link.startswith(settings.ARGUS_PUBLIC_BASE_URL)
    return link.removeprefix(settings.ARGUS_PUBLIC_BASE_URL)


def test_links_last_three_days(settings):
    assert settings.PASSWORD_RESET_TIMEOUT == 3 * 24 * 3600


def test_links_use_the_public_base_url(settings, company_admin):
    settings.ARGUS_PUBLIC_BASE_URL = "https://argus.example"
    assert password_link(company_admin).startswith("https://argus.example/app/password/reset/")


def test_the_throttle_allows_five_per_window():
    assert [allow("t:x", 5, 3600) for _ in range(6)] == [True] * 5 + [False]
    assert allow("t:y", 5, 3600)


def test_changing_your_password_keeps_you_signed_in_and_is_audited(admin_client, company_admin):
    r = admin_client.post("/app/account/password", {"old_password": PASSWORD, "new_password1": NEW, "new_password2": NEW})
    assert r.status_code == 302 and r.url == "/app/account/password"
    company_admin.refresh_from_db()
    assert company_admin.check_password(NEW)
    assert admin_client.get("/app/").status_code == 200
    row = AuditLog.objects.get(action=AuditLog.Action.PASSWORD_CHANGE)
    assert row.user == company_admin and row.target == f"user:{company_admin.pk}"


def test_a_wrong_current_password_changes_nothing(admin_client, company_admin):
    r = admin_client.post("/app/account/password", {"old_password": "nope", "new_password1": NEW, "new_password2": NEW})
    assert r.status_code == 200 and "old_password" in r.context["form"].errors
    company_admin.refresh_from_db()
    assert company_admin.check_password(PASSWORD)


def test_a_super_admin_without_a_company_can_change_their_password(super_client):
    assert super_client.get("/app/account/password").status_code == 200


def test_the_sign_in_page_links_to_forgot_password(client):
    assert 'href="/app/password/forgot"' in client.get("/app/login").content.decode()


def test_a_known_email_gets_a_link(client, company_admin):
    r = client.post(FORGOT, {"email": "  ADMIN@este.test "})
    assert r.status_code == 302 and r.url == SENT
    (message,) = mail.outbox
    assert message.to == ["admin@este.test"] and "/app/password/reset/" in message.body
    row = AuditLog.objects.get(action=AuditLog.Action.PASSWORD_RESET_REQUEST)
    assert row.target == f"user:{company_admin.pk}" and row.user is None
    assert row.company == company_admin.company and row.extra == {"sent": True}


def test_an_unknown_email_looks_exactly_the_same(client, company_admin):
    known = client.post(FORGOT, {"email": "admin@este.test"})
    unknown = client.post(FORGOT, {"email": "nobody@este.test"})
    assert (known.status_code, known.url) == (unknown.status_code, unknown.url) == (302, SENT)
    assert len(mail.outbox) == 1
    assert b"nobody" not in client.get(SENT).content


def test_forgot_password_is_limited_per_ip(client, company_admin):
    for _ in range(5):
        assert client.post(FORGOT, {"email": "someone@else.test"}).status_code == 302
    r = client.post(FORGOT, {"email": "admin@este.test"})
    assert r.status_code == 429 and "Try again in an hour" in r.content.decode()
    assert mail.outbox == []
    assert Client(REMOTE_ADDR="198.51.100.9").post(FORGOT, {"email": "admin@este.test"}).status_code == 302
    assert len(mail.outbox) == 1


def test_forgot_password_is_limited_per_email(company_admin):
    for i in range(6):
        r = Client(REMOTE_ADDR=f"198.51.100.{i + 1}").post(FORGOT, {"email": "admin@este.test"})
        assert r.status_code == 302 and r.url == SENT
    assert len(mail.outbox) == 5


def test_inactive_users_get_no_link(client, company_admin):
    company_admin.is_active = False
    company_admin.save()
    assert client.post(FORGOT, {"email": "admin@este.test"}).url == SENT
    assert mail.outbox == []


def test_the_link_sets_a_new_password_and_is_audited(client, company_admin, settings):
    client.post(FORGOT, {"email": "admin@este.test"})
    r = client.get(emailed_path(mail.outbox[0], settings))
    assert r.status_code == 302 and r.url.endswith("/set-password")
    set_url = r.url
    r = client.get(set_url)
    assert r.status_code == 200 and r.context["validlink"]
    r = client.post(set_url, {"new_password1": NEW, "new_password2": NEW})
    assert r.status_code == 302 and r.url == "/app/login"
    company_admin.refresh_from_db()
    assert company_admin.check_password(NEW)
    row = AuditLog.objects.get(action=AuditLog.Action.PASSWORD_SET)
    assert row.user == company_admin and row.company == company_admin.company
    assert "Your password is set" in client.get("/app/login").content.decode()


def test_a_link_works_only_once(client, company_admin, settings):
    path = password_link(company_admin).removeprefix(settings.ARGUS_PUBLIC_BASE_URL)
    set_url = client.get(path).url
    client.post(set_url, {"new_password1": NEW, "new_password2": NEW})
    r = Client().get(path)
    assert r.status_code == 200 and r.context["validlink"] is False
    assert "This link has expired" in r.content.decode()


def test_an_expired_link_is_refused(client, company_admin, settings, monkeypatch):
    monkeypatch.setattr(PasswordResetTokenGenerator, "_now", lambda self: datetime.now() - timedelta(days=4))
    path = password_link(company_admin).removeprefix(settings.ARGUS_PUBLIC_BASE_URL)
    monkeypatch.undo()
    assert client.get(path).context["validlink"] is False


def test_a_link_stops_working_when_the_user_is_deactivated(client, company_admin, settings):
    path = password_link(company_admin).removeprefix(settings.ARGUS_PUBLIC_BASE_URL)
    company_admin.is_active = False
    company_admin.save(update_fields=["is_active"])
    r = client.get(path)
    assert r.status_code == 200 and r.context["validlink"] is False


def test_an_opened_link_cannot_set_a_password_after_deactivation(client, company_admin, settings):
    path = password_link(company_admin).removeprefix(settings.ARGUS_PUBLIC_BASE_URL)
    set_url = client.get(path).url
    company_admin.is_active = False
    company_admin.save(update_fields=["is_active"])
    r = client.post(set_url, {"new_password1": NEW, "new_password2": NEW})
    assert r.status_code == 200 and r.context["validlink"] is False
    company_admin.refresh_from_db()
    assert company_admin.check_password(PASSWORD)
    assert not AuditLog.objects.filter(action=AuditLog.Action.PASSWORD_SET).exists()
