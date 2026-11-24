import pytest
from django.core import mail
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.models import Role, User
from audit.models import AuditLog
from dashboard.scoping import SESSION_COMPANY_KEY
from dashboard.tests.helpers import add_department, make_staff

pytestmark = pytest.mark.django_db
USERS = "/app/settings/users"


def rows(action):
    return list(AuditLog.objects.filter(action=action).order_by("pk"))


def test_the_users_page_lists_only_this_companys_users(admin_client, world, other_company):
    make_staff(world.company, email="mina@este.test", departments=[world.pharmacy])
    make_staff(other_company, email="foreign@other.test")
    html = admin_client.get(USERS).content.decode()
    assert "mina@este.test" in html and "admin@este.test" in html and "foreign@other.test" not in html
    assert "Pharmacy" in html and "Invite pending" not in html


def test_inviting_sends_the_email_and_is_audited(admin_client, world, company_admin):
    data = {"email": "Nasrin@este.test", "name": "Nasrin", "role": Role.MANAGER, "departments": [world.sales.pk]}
    html = admin_client.post(f"{USERS}/invite", data, follow=True).content.decode()
    assert "Invitation sent to nasrin@este.test" in html and "Invite pending" in html
    nasrin = User.objects.get(email="nasrin@este.test")
    assert len(mail.outbox) == 1
    (row,) = rows(AuditLog.Action.USER_INVITE)
    assert row.user == company_admin and row.company == world.company and row.target == f"user:{nasrin.pk}"
    assert row.extra == {"email": "nasrin@este.test", "role": "manager", "departments": [world.sales.pk], "emailed": True}


def test_inviting_a_used_email_shows_the_error(admin_client, world):
    r = admin_client.post(f"{USERS}/invite", {"email": "ADMIN@este.test", "role": Role.MANAGER})
    assert r.status_code == 200 and "already has an Argus account" in r.content.decode()
    assert mail.outbox == [] and not rows(AuditLog.Action.USER_INVITE)


def test_changing_a_role_and_departments_is_audited(admin_client, world):
    mina = make_staff(world.company, email="mina@este.test", departments=[world.pharmacy])
    data = {"name": "Mina", "role": Role.MANAGER, "departments": [world.pharmacy.pk, world.sales.pk]}
    assert admin_client.post(f"{USERS}/{mina.pk}", data).status_code == 302
    assert set(mina.managed_departments.all()) == {world.pharmacy, world.sales}
    (row,) = rows(AuditLog.Action.USER_CHANGE)
    assert row.extra == {
        "op": "update",
        "before": {"name": "", "role": "manager", "departments": [world.pharmacy.pk]},
        "name": "Mina",
        "role": "manager",
        "departments": sorted([world.pharmacy.pk, world.sales.pk]),
    }


def test_demoting_yourself_shows_why_not(admin_client, world, company_admin):
    make_staff(world.company, Role.COMPANY_ADMIN)
    r = admin_client.post(f"{USERS}/{company_admin.pk}", {"name": "", "role": Role.MANAGER})
    assert r.status_code == 200 and "cannot remove your own admin role" in r.content.decode()
    company_admin.refresh_from_db()
    assert company_admin.role == Role.COMPANY_ADMIN and not rows(AuditLog.Action.USER_CHANGE)


def test_deactivating_and_reactivating_are_audited(admin_client, world):
    mina = make_staff(world.company, email="mina@este.test")
    assert admin_client.post(f"{USERS}/{mina.pk}/active", {"active": "0"}).status_code == 302
    mina.refresh_from_db()
    assert not mina.is_active
    admin_client.post(f"{USERS}/{mina.pk}/active", {"active": "1"})
    mina.refresh_from_db()
    assert mina.is_active
    assert [r.extra for r in rows(AuditLog.Action.USER_CHANGE)] == [
        {"op": "deactivate", "email": "mina@este.test"}, {"op": "reactivate", "email": "mina@este.test"},
    ]


def test_a_super_admin_cannot_deactivate_the_last_admin(super_client, world, company_admin):
    session = super_client.session
    session[SESSION_COMPANY_KEY] = world.company.pk
    session.save()
    r = super_client.post(f"{USERS}/{company_admin.pk}/active", {"active": "0"}, follow=True)
    assert "last active admin" in r.content.decode()
    company_admin.refresh_from_db()
    assert company_admin.is_active and not rows(AuditLog.Action.USER_CHANGE)


def test_resetting_two_factor_is_audited(admin_client, world, company_admin):
    other = make_staff(world.company, Role.COMPANY_ADMIN, email="other@este.test")
    TOTPDevice.objects.create(user=other, name="Phone", confirmed=True)
    r = admin_client.post(f"{USERS}/{other.pk}/reset-2fa", follow=True)
    assert "Two-factor sign-in reset" in r.content.decode()
    assert not TOTPDevice.objects.filter(user=other).exists()
    (row,) = rows(AuditLog.Action.OTP_RESET)
    assert row.target == f"user:{other.pk}" and row.extra == {"email": "other@este.test", "totp": 1, "static": 0}
    r = admin_client.post(f"{USERS}/{company_admin.pk}/reset-2fa", follow=True)
    assert "cannot reset your own" in r.content.decode()
    assert TOTPDevice.objects.filter(user=company_admin).exists()


def test_only_this_companys_departments_are_offered(admin_client, world, other_company):
    foreign = add_department(other_company, "Foreign dept")
    mina = make_staff(world.company)
    html = admin_client.get(f"{USERS}/{mina.pk}").content.decode()
    assert "Pharmacy" in html and "Foreign dept" not in html
    r = admin_client.post(f"{USERS}/{mina.pk}", {"role": Role.MANAGER, "departments": [foreign.pk]})
    assert r.status_code == 200 and "departments" in r.context["form"].errors
