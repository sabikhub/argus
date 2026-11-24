from base64 import b32encode

import pytest
from django_otp import DEVICE_ID_SESSION_KEY
from django_otp.oath import totp
from django_otp.plugins.otp_static.models import StaticToken
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.models import Role, User
from audit.models import AuditLog
from dashboard.services.twofactor import issue_backup_codes, verify_second_factor
from dashboard.tests.helpers import PASSWORD, login_as

pytestmark = pytest.mark.django_db
LOGIN, SETUP, VERIFY = "/app/login", "/app/2fa/setup", "/app/2fa/verify"


def code(device):
    """The current code an authenticator app would show for this device."""
    value = totp(device.bin_key, step=device.step, t0=device.t0, digits=device.digits, drift=device.drift)
    return f"{value:06d}"


def wrong(device):
    return f"{(int(code(device)) + 1) % 1_000_000:06d}"


def password_login(client, email):
    """Password step only, then the first dashboard request."""
    assert client.post(LOGIN, {"username": email, "password": PASSWORD}).status_code == 302
    return client.get("/app/")


def test_admin_without_device_is_sent_to_setup(client, company_admin):
    r = password_login(client, company_admin.email)
    assert r.status_code == 302 and r.url == SETUP


def test_super_admin_is_forced_too(client, super_admin):
    assert password_login(client, super_admin.email).url == SETUP


def test_setup_shows_qr_and_manual_key_for_one_pending_device(client, company_admin):
    password_login(client, company_admin.email)
    r = client.get(SETUP)
    assert r.status_code == 200 and b"<svg" in r.content
    device = TOTPDevice.objects.get(user=company_admin, confirmed=False)
    assert r.context["manual_key"].replace(" ", "") == b32encode(device.bin_key).decode()
    assert client.get(SETUP).context["manual_key"] == r.context["manual_key"]
    assert TOTPDevice.objects.filter(user=company_admin).count() == 1


def test_setup_confirms_device_and_shows_backup_codes_once(client, company_admin):
    password_login(client, company_admin.email)
    client.get(SETUP)
    device = TOTPDevice.objects.get(user=company_admin, confirmed=False)
    r = client.post(SETUP, {"token": code(device)})
    assert r.status_code == 200
    codes = r.context["codes"]
    assert len(codes) == 10 and len(set(codes)) == 10
    assert all(c.encode() in r.content for c in codes)
    assert StaticToken.objects.filter(device__user=company_admin).count() == 10
    assert "no-store" in r["Cache-Control"]
    device.refresh_from_db()
    company_admin.refresh_from_db()
    assert device.confirmed and company_admin.otp_enabled
    assert client.session[DEVICE_ID_SESSION_KEY] == device.persistent_id
    assert AuditLog.objects.filter(action=AuditLog.Action.OTP_SETUP, user=company_admin).exists()
    assert client.get("/app/").status_code == 200
    again = client.get(SETUP)
    assert again.status_code == 302 and again.url == "/app/"


def test_setup_wrong_code_is_rejected_and_audited(client, company_admin):
    password_login(client, company_admin.email)
    client.get(SETUP)
    device = TOTPDevice.objects.get(user=company_admin, confirmed=False)
    r = client.post(SETUP, {"token": wrong(device)})
    assert r.status_code == 200 and b'role="alert"' in r.content
    assert not TOTPDevice.objects.filter(user=company_admin, confirmed=True).exists()
    assert AuditLog.objects.get(action=AuditLog.Action.OTP_VERIFY_FAILED).extra == {"stage": "setup"}


def test_admin_with_device_must_verify(client, company_admin):
    device = TOTPDevice.objects.create(user=company_admin, name="Phone", confirmed=True)
    r = password_login(client, company_admin.email)
    assert r.status_code == 302 and r.url == VERIFY + "?next=%2Fapp%2F"
    r = client.post(VERIFY, {"token": code(device), "next": "/app/"})
    assert r.status_code == 302 and r.url == "/app/"
    assert client.get("/app/").status_code == 200


def test_verify_wrong_code_is_audited_and_blocks(client, company_admin):
    device = TOTPDevice.objects.create(user=company_admin, name="Phone", confirmed=True)
    password_login(client, company_admin.email)
    r = client.post(VERIFY, {"token": wrong(device)})
    assert r.status_code == 200 and b'role="alert"' in r.content
    assert AuditLog.objects.get(action=AuditLog.Action.OTP_VERIFY_FAILED).extra == {"stage": "verify"}
    assert client.get("/app/").status_code == 302


def test_backup_code_works_once(client, company_admin):
    TOTPDevice.objects.create(user=company_admin, name="Phone", confirmed=True)
    codes = issue_backup_codes(company_admin)
    password_login(client, company_admin.email)
    assert client.post(VERIFY, {"token": codes[0].upper()}).status_code == 302
    assert client.get("/app/").status_code == 200
    assert verify_second_factor(company_admin, codes[1]) is not None
    assert verify_second_factor(company_admin, codes[0]) is None


def test_verify_ignores_unsafe_next(client, company_admin):
    device = TOTPDevice.objects.create(user=company_admin, name="Phone", confirmed=True)
    password_login(client, company_admin.email)
    r = client.post(VERIFY, {"token": code(device), "next": "https://evil.example/"})
    assert r.url == "/app/"


def test_manager_is_not_forced_but_may_turn_it_on(client, make_user, company):
    manager = make_user(Role.MANAGER, company, email="m@este.test")
    r = password_login(client, manager.email)
    assert r.status_code == 200 and b'href="/app/2fa/setup"' in r.content
    client.get(SETUP)
    device = TOTPDevice.objects.get(user=manager, confirmed=False)
    assert client.post(SETUP, {"token": code(device)}).status_code == 200
    manager.refresh_from_db()
    assert manager.otp_enabled


def test_unverified_htmx_request_gets_hx_redirect(client, company_admin):
    password_login(client, company_admin.email)
    r = client.get("/app/", HTTP_HX_REQUEST="true")
    assert r["HX-Redirect"] == SETUP


def test_otp_enabled_follows_confirmed_devices(company_admin):
    device = TOTPDevice.objects.create(user=company_admin, name="Phone", confirmed=True)
    company_admin.refresh_from_db()
    assert company_admin.otp_enabled
    device.delete()
    company_admin.refresh_from_db()
    assert not company_admin.otp_enabled


def test_admin_site_requires_second_factor(client):
    root = User.objects.create_superuser("root@nexity.test", PASSWORD)
    client.force_login(root)
    assert client.get("/admin/").status_code == 302
    login_as(client, root)
    assert client.get("/admin/").status_code == 200


def test_admin_client_fixture_is_verified(admin_client):
    assert admin_client.get("/app/").status_code == 200


def test_setup_needs_verify_when_only_backup_codes_exist(client, company_admin):
    """A password-only session must not enrol a new authenticator over existing backup codes."""
    issue_backup_codes(company_admin)
    password_login(client, company_admin.email)
    r = client.get(SETUP)
    assert r.status_code == 302 and r.url.startswith(VERIFY)
    assert not TOTPDevice.objects.filter(user=company_admin).exists()
    r = client.post(SETUP, {"token": "123456"})
    assert r.status_code == 302 and r.url.startswith(VERIFY)
    assert not TOTPDevice.objects.filter(user=company_admin).exists()
    assert not AuditLog.objects.filter(action=AuditLog.Action.OTP_SETUP).exists()


def test_backup_code_session_may_then_enrol(client, company_admin):
    codes = issue_backup_codes(company_admin)
    password_login(client, company_admin.email)
    assert client.post(VERIFY, {"token": codes[0]}).status_code == 302
    assert client.get(SETUP).status_code == 200


def test_pending_secret_is_bound_to_the_session(company_admin):
    from django.test import Client

    a, b = Client(), Client()
    password_login(a, company_admin.email)
    password_login(b, company_admin.email)
    key_a = a.get(SETUP).context["manual_key"]
    device_a = TOTPDevice.objects.get(user=company_admin, confirmed=False)
    key_b = b.get(SETUP).context["manual_key"]
    assert key_a != key_b
    # Session A's code is no good in session B.
    r = b.post(SETUP, {"token": code(device_a)})
    assert "codes" not in (r.context or {})
    assert not TOTPDevice.objects.filter(user=company_admin, confirmed=True).exists()
    # B's own secret stays stable across reloads.
    assert b.get(SETUP).context["manual_key"] == key_b


def test_setup_confirms_only_the_sessions_device(client, company_admin):
    password_login(client, company_admin.email)
    client.get(SETUP)
    mine = TOTPDevice.objects.get(user=company_admin, confirmed=False)
    stray = TOTPDevice.objects.create(user=company_admin, name="Stray", confirmed=False)
    assert client.post(SETUP, {"token": code(stray)}).status_code == 200
    assert not TOTPDevice.objects.filter(user=company_admin, confirmed=True).exists()
    TOTPDevice.objects.filter(pk=mine.pk).update(throttling_failure_count=0)  # skip the 1 s throttle delay
    r = client.post(SETUP, {"token": code(mine)})
    assert len(r.context["codes"]) == 10
    mine.refresh_from_db()
    assert mine.confirmed


def actions(user):
    return list(AuditLog.objects.filter(user=user).order_by("at", "pk").values_list("action", flat=True))


def test_login_is_audited_only_after_the_second_factor(client, company_admin):
    device = TOTPDevice.objects.create(user=company_admin, name="Phone", confirmed=True)
    password_login(client, company_admin.email)
    assert actions(company_admin) == ["password_ok"]
    client.post(VERIFY, {"token": code(device), "next": "/app/"})
    assert actions(company_admin) == ["password_ok", "login"]


def test_login_is_audited_after_forced_setup(client, company_admin):
    password_login(client, company_admin.email)
    assert actions(company_admin) == ["password_ok"]
    client.get(SETUP)
    client.post(SETUP, {"token": code(TOTPDevice.objects.get(user=company_admin, confirmed=False))})
    assert actions(company_admin) == ["password_ok", "otp_setup", "login"]


def test_signed_in_manager_turning_on_2fa_is_not_a_second_login(client, make_user, company):
    manager = make_user(Role.MANAGER, company, email="m@este.test")
    password_login(client, manager.email)
    assert actions(manager) == ["login"]
    client.get(SETUP)
    client.post(SETUP, {"token": code(TOTPDevice.objects.get(user=manager, confirmed=False))})
    assert actions(manager) == ["login", "otp_setup"]


def test_manager_with_a_device_must_finish_the_second_factor_first(client, make_user, company):
    manager = make_user(Role.MANAGER, company, email="m@este.test")
    TOTPDevice.objects.create(user=manager, name="Phone", confirmed=True)
    password_login(client, manager.email)
    assert actions(manager) == ["password_ok"]
    assert str(AuditLog.Action.PASSWORD_OK.label) == "Password accepted; second factor pending"
