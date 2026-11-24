import uuid

import pytest
from django.utils import timezone

from accounts.models import Role, User
from companies.models import Department
from companies.tenancy import scope_for_user
from devices.models import Device
from monitoring.models import ActivityEvent, Employee, Session, WindowsAccount

pytestmark = pytest.mark.django_db


def seed(company, dept_name, emp_name, sid):
    dept = Department.objects.create(company=company, name=dept_name)
    emp = Employee.objects.create(company=company, name=emp_name, department=dept)
    dev = Device.objects.create(company=company, hostname=f"{emp_name}-PC", os_version="Windows 11", agent_version="0.1.0")
    wa = WindowsAccount.objects.create(company=company, sid=sid, username=emp_name.lower(), employee=emp)
    sess = Session.objects.create(
        company=company, device=dev, windows_account=wa, client_session_id=uuid.uuid4(), started_at=timezone.now()
    )
    now = timezone.now()
    ActivityEvent.objects.create(
        company=company, session=sess, employee=emp, event_id=uuid.uuid4(), start=now, end=now, app=f"{emp_name}.exe"
    )
    return dept


def test_company_admin_never_sees_other_company_rows(company, other_company):
    seed(company, "Pharmacy", "Rahim", "S-1")
    seed(other_company, "Ops", "Outsider", "S-2")
    admin = User.objects.create_user("a@este.test", "pw-1234567!", role=Role.COMPANY_ADMIN, company=company)
    for model in (ActivityEvent, Session, WindowsAccount, Employee, Device):
        rows = scope_for_user(model.objects.all(), admin)
        assert rows.count() == 1, model.__name__
        assert all(r.company_id == company.id for r in rows), model.__name__


def test_manager_sees_activity_only_for_managed_department(company):
    pharmacy = seed(company, "Pharmacy", "Rahim", "S-1")
    seed(company, "Sales", "Karim", "S-2")
    mgr = User.objects.create_user("m@este.test", "pw-1234567!", role=Role.MANAGER, company=company)
    mgr.managed_departments.add(pharmacy)
    assert [e.app for e in scope_for_user(ActivityEvent.objects.all(), mgr)] == ["Rahim.exe"]
    assert scope_for_user(Session.objects.all(), mgr).count() == 1
