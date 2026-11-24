import re

import pytest
from django.core import mail
from django.core.exceptions import ValidationError
from django_otp.plugins.otp_static.models import StaticDevice, StaticToken
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.models import Role, User
from dashboard.services.twofactor import issue_backup_codes
from dashboard.services.users import Refused, change_user, invite_user, reset_two_factor, set_active
from dashboard.tests.helpers import login_as, make_staff

pytestmark = pytest.mark.django_db
NEW = "Shapla-river-boat-2026"


def test_an_invite_creates_a_user_without_a_password_and_emails_a_link(world, company_admin):
    user, emailed = invite_user(
        world.company, " Nasrin@Este.test ", Role.MANAGER, name="Nasrin", departments=[world.pharmacy],
        invited_by=company_admin,
    )
    assert emailed and user.email == "nasrin@este.test" and user.company == world.company and user.name == "Nasrin"
    assert user.role == Role.MANAGER and user.is_active and not user.has_usable_password()
    assert list(user.managed_departments.all()) == [world.pharmacy]
    (message,) = mail.outbox
    assert message.to == ["nasrin@este.test"] and message.subject == "Your Argus account for Este Medical"
    assert "/app/password/reset/" in message.body and "admin@este.test" in message.body and "3 days" in message.body


def test_the_invite_link_lets_the_user_set_a_password_and_sign_in(client, world, company_admin, settings):
    invite_user(world.company, "nasrin@este.test", Role.MANAGER, invited_by=company_admin)
    link = re.search(r"https?://\S+/app/password/reset/\S+", mail.outbox[0].body).group(0)
    set_url = client.get(link.removeprefix(settings.ARGUS_PUBLIC_BASE_URL)).url
    assert client.post(set_url, {"new_password1": NEW, "new_password2": NEW}).status_code == 302
    r = client.post("/app/login", {"username": "nasrin@este.test", "password": NEW})
    assert r.status_code == 302 and r.url == "/app/"


def test_an_email_already_in_use_is_refused_whatever_its_case(world, other_company):
    make_staff(other_company, email="taken@other.test")
    with pytest.raises(ValidationError) as exc:
        invite_user(world.company, "TAKEN@other.test", Role.MANAGER)
    assert "email" in exc.value.error_dict
    assert mail.outbox == []


def test_a_failed_email_still_creates_the_account(world, monkeypatch):
    def refuse(*args, **kwargs):
        raise ConnectionRefusedError

    monkeypatch.setattr("dashboard.services.passwords.send_mail", refuse)
    user, emailed = invite_user(world.company, "n@este.test", Role.COMPANY_ADMIN)
    assert not emailed and User.objects.filter(pk=user.pk, role=Role.COMPANY_ADMIN).exists()


def test_admins_have_no_departments_and_managers_keep_theirs(world, company_admin):
    member = make_staff(world.company, departments=[world.sales])
    change_user(company_admin, member, Role.MANAGER, "Mina", [world.pharmacy])
    member.refresh_from_db()
    assert member.name == "Mina" and list(member.managed_departments.all()) == [world.pharmacy]
    change_user(company_admin, member, Role.COMPANY_ADMIN, "Mina", [world.pharmacy])
    member.refresh_from_db()
    assert member.role == Role.COMPANY_ADMIN and not member.managed_departments.exists()


def test_you_cannot_demote_yourself(world, company_admin):
    make_staff(world.company, Role.COMPANY_ADMIN)  # another admin exists, so only the self rule applies
    with pytest.raises(Refused, match="your own admin role"):
        change_user(company_admin, company_admin, Role.MANAGER, "", [])
    company_admin.refresh_from_db()
    assert company_admin.role == Role.COMPANY_ADMIN


def test_the_last_active_admin_cannot_be_demoted(world, company_admin, super_admin):
    with pytest.raises(Refused, match="last active admin"):
        change_user(super_admin, company_admin, Role.MANAGER, "", [])
    company_admin.refresh_from_db()
    assert company_admin.role == Role.COMPANY_ADMIN


def test_an_admin_can_be_demoted_while_another_remains(world, company_admin):
    other = make_staff(world.company, Role.COMPANY_ADMIN)
    change_user(company_admin, other, Role.MANAGER, "", [])
    other.refresh_from_db()
    assert other.role == Role.MANAGER


def test_you_cannot_deactivate_yourself(world, company_admin):
    make_staff(world.company, Role.COMPANY_ADMIN)
    with pytest.raises(Refused, match="deactivate yourself"):
        set_active(company_admin, company_admin, False)


def test_the_last_active_admin_cannot_be_deactivated(world, company_admin, super_admin):
    with pytest.raises(Refused, match="last active admin"):
        set_active(super_admin, company_admin, False)
    company_admin.refresh_from_db()
    assert company_admin.is_active


def test_inactive_admins_do_not_count_until_reactivated(world, company_admin, super_admin):
    other = make_staff(world.company, Role.COMPANY_ADMIN)
    other.is_active = False
    other.save()
    with pytest.raises(Refused):
        set_active(super_admin, company_admin, False)
    set_active(super_admin, other, True)
    set_active(super_admin, company_admin, False)
    company_admin.refresh_from_db()
    assert not company_admin.is_active


def test_reset_two_factor_removes_authenticators_and_backup_codes(world, company_admin):
    member = make_staff(world.company, Role.COMPANY_ADMIN)
    TOTPDevice.objects.create(user=member, name="Phone", confirmed=True)
    TOTPDevice.objects.create(user=member, name="Pending", confirmed=False)
    issue_backup_codes(member)
    member.refresh_from_db()
    assert member.otp_enabled
    assert reset_two_factor(company_admin, member) == {"totp": 2, "static": 1}
    member.refresh_from_db()
    assert not TOTPDevice.objects.filter(user=member).exists()
    assert not StaticDevice.objects.filter(user=member).exists()
    assert not StaticToken.objects.filter(device__user=member).exists()
    assert not member.otp_enabled


def test_you_cannot_reset_your_own_two_factor(world, company_admin):
    with pytest.raises(Refused):
        reset_two_factor(company_admin, company_admin)


def test_a_deactivated_user_is_signed_out(client, world, super_admin):
    member = make_staff(world.company)
    login_as(client, member)
    assert client.get("/app/").status_code == 200
    set_active(super_admin, member, False)
    r = client.get("/app/")
    assert r.status_code == 302 and r.url.startswith("/app/login")
