from types import SimpleNamespace

import pytest

from accounts.models import Role, User
from companies.models import Department
from dashboard.tests.helpers import PASSWORD, login_as, make_employee


@pytest.fixture
def make_user(db):
    def make(role, company=None, email=None, departments=()):
        user = User.objects.create_user(email or f"{role}@argus.test", PASSWORD, role=role, company=company)
        if departments:
            user.managed_departments.set(departments)
        return user

    return make


@pytest.fixture
def company_admin(make_user, company):
    return make_user(Role.COMPANY_ADMIN, company, email="admin@este.test")


@pytest.fixture
def super_admin(make_user):
    return make_user(Role.SUPER_ADMIN, email="root@nexity.test")


@pytest.fixture
def admin_client(client, company_admin):
    """A company admin who has fully signed in: password plus a verified second factor."""
    return login_as(client, company_admin)


@pytest.fixture
def super_client(client, super_admin):
    return login_as(client, super_admin)


@pytest.fixture
def world(company, other_company):
    """Este Medical with two departments and an employee in each, plus one employee in another company."""
    pharmacy = Department.objects.create(company=company, name="Pharmacy")
    sales = Department.objects.create(company=company, name="Sales")
    return SimpleNamespace(
        company=company,
        pharmacy=pharmacy,
        sales=sales,
        rahim=make_employee(company, "Rahim", pharmacy),
        karim=make_employee(company, "Karim", sales),
        outsider=make_employee(other_company, "Outsider"),
    )
