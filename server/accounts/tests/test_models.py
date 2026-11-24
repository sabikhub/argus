import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from accounts.models import Role, User

pytestmark = pytest.mark.django_db


def test_create_company_admin(company):
    u = User.objects.create_user("admin@este.test", "pw-1234567!", role=Role.COMPANY_ADMIN, company=company)
    assert u.check_password("pw-1234567!")
    assert u.company == company
    assert u.role == Role.COMPANY_ADMIN
    assert u.is_staff is False


def test_company_user_requires_company():
    with pytest.raises(ValidationError):
        User.objects.create_user("m@este.test", "pw-1234567!", role=Role.MANAGER)


def test_super_admin_cannot_belong_to_company(company):
    with pytest.raises(ValidationError):
        User.objects.create_user("root@nexity.test", "pw-1234567!", role=Role.SUPER_ADMIN, company=company)


def test_create_superuser():
    u = User.objects.create_superuser("root@nexity.test", "pw-1234567!")
    assert u.role == Role.SUPER_ADMIN
    assert u.is_staff and u.is_superuser
    assert u.company is None


def test_email_is_stored_lower_case(company):
    u = User.objects.create_user(" Admin@ESTE.TEST ", "pw-1234567!", role=Role.COMPANY_ADMIN, company=company)
    assert u.email == "admin@este.test"


def test_case_variant_emails_cannot_both_exist(company):
    User.objects.create_user("alice@este.test", "pw-1234567!", company=company)
    # Bypass create_user's normalisation: the database constraint is what stops the duplicate.
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.bulk_create([User(email="ALICE@este.test", company=company)])


def test_natural_key_lookup_ignores_case(company):
    u = User.objects.create_user("alice@este.test", "pw-1234567!", company=company)
    assert User.objects.get_by_natural_key("ALICE@Este.Test") == u
