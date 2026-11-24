import pytest

from accounts.models import Role, User
from dashboard.tests.helpers import PASSWORD, login_as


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
    """A company admin who has fully signed in (password and, from Task 5, second factor)."""
    return login_as(client, company_admin)


@pytest.fixture
def super_client(client, super_admin):
    return login_as(client, super_admin)
