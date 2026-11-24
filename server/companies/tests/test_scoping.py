from types import SimpleNamespace

import pytest
from django.contrib.auth.models import AnonymousUser

from accounts.models import Role, User
from companies.models import Department
from companies.tenancy import scope_for_user
from monitoring.models import Employee

pytestmark = pytest.mark.django_db


@pytest.fixture
def world(company, other_company):
    pharmacy = Department.objects.create(company=company, name="Pharmacy")
    sales = Department.objects.create(company=company, name="Sales")
    return SimpleNamespace(
        pharmacy=pharmacy,
        sales=sales,
        rahim=Employee.objects.create(company=company, name="Rahim", department=pharmacy),
        karim=Employee.objects.create(company=company, name="Karim", department=sales),
        outsider=Employee.objects.create(company=other_company, name="Outsider"),
    )


def names(qs):
    return sorted(e.name for e in qs)


def test_super_admin_sees_everything(world):
    root = User.objects.create_superuser("root@nexity.test", "pw-1234567!")
    assert names(scope_for_user(Employee.objects.all(), root)) == ["Karim", "Outsider", "Rahim"]


def test_company_admin_sees_only_own_company(world, company):
    admin = User.objects.create_user("a@este.test", "pw-1234567!", role=Role.COMPANY_ADMIN, company=company)
    assert names(scope_for_user(Employee.objects.all(), admin)) == ["Karim", "Rahim"]


def test_manager_sees_only_managed_departments(world, company):
    mgr = User.objects.create_user("m@este.test", "pw-1234567!", role=Role.MANAGER, company=company)
    mgr.managed_departments.add(world.pharmacy)
    assert names(scope_for_user(Employee.objects.all(), mgr)) == ["Rahim"]


def test_manager_without_departments_sees_no_employees(world, company):
    mgr = User.objects.create_user("m@este.test", "pw-1234567!", role=Role.MANAGER, company=company)
    assert names(scope_for_user(Employee.objects.all(), mgr)) == []


def test_manager_department_list_is_company_scoped_only(world, company):
    mgr = User.objects.create_user("m@este.test", "pw-1234567!", role=Role.MANAGER, company=company)
    assert sorted(d.name for d in scope_for_user(Department.objects.all(), mgr)) == ["Pharmacy", "Sales"]


def test_anonymous_sees_nothing(world):
    assert names(scope_for_user(Employee.objects.all(), AnonymousUser())) == []
