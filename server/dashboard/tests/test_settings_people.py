import pytest

from analytics.models import DirtyDay
from audit.models import AuditLog
from companies.models import Department
from dashboard.services.days import local_today
from dashboard.services.people import EmployeeForm
from dashboard.tests.helpers import (
    add_department,
    add_event,
    add_summary,
    add_windows_account,
    local,
    make_staff,
)
from monitoring.models import Employee

pytestmark = pytest.mark.django_db
WA = "/app/settings/windows-accounts"
EMPLOYEES = "/app/settings/employees"
DEPARTMENTS = "/app/settings/departments"


def changes():
    return list(AuditLog.objects.filter(action=AuditLog.Action.SETTINGS_CHANGE).order_by("pk"))


def test_unmapped_windows_accounts_come_first(admin_client, world, other_company):
    add_windows_account(world.company, "aaa-mapped", employee=world.rahim)
    add_windows_account(world.company, "zzz-new")
    add_windows_account(other_company, "foreign-account")
    html = admin_client.get(WA).content.decode()
    assert html.index("zzz-new") < html.index("aaa-mapped")
    assert "foreign-account" not in html


def test_mapping_moves_the_accounts_activity_and_is_audited(admin_client, world, company_admin):
    account = world.rahim.session.windows_account
    day = local_today(world.company)
    event = add_event(world.rahim, local(day, 9), local(day, 9, 5))
    r = admin_client.post(f"{WA}/{account.pk}", {"employee": world.karim.pk})
    assert r.status_code == 302 and r.url == WA
    event.refresh_from_db()
    account.refresh_from_db()
    assert account.employee == world.karim and event.employee == world.karim
    assert DirtyDay.objects.filter(employee=world.karim, date=day).exists()
    row = AuditLog.objects.get(action=AuditLog.Action.WINDOWS_ACCOUNT_MAP)
    assert row.user == company_admin and row.company == world.company and row.target == f"windows_account:{account.pk}"
    assert row.extra == {
        "sid": account.sid, "account": "rahim", "before": {"employee": world.rahim.pk, "name": "Rahim"},
        "employee": world.karim.pk, "name": "Karim",
    }


def test_unmapping(admin_client, world):
    account = world.rahim.session.windows_account
    assert admin_client.post(f"{WA}/{account.pk}", {"employee": ""}).status_code == 302
    account.refresh_from_db()
    assert account.employee is None
    assert AuditLog.objects.get(action=AuditLog.Action.WINDOWS_ACCOUNT_MAP).extra["employee"] is None


def test_mapping_to_another_companys_employee_is_404(admin_client, world):
    account = add_windows_account(world.company, "newcomer")
    assert admin_client.post(f"{WA}/{account.pk}", {"employee": world.outsider.pk}).status_code == 404
    assert admin_client.post(f"{WA}/{account.pk}", {"employee": "²"}).status_code == 302  # names nobody
    account.refresh_from_db()
    assert account.employee is None
    assert not AuditLog.objects.filter(action=AuditLog.Action.WINDOWS_ACCOUNT_MAP).exists()


def test_saving_the_same_mapping_changes_nothing(admin_client, world):
    account = world.rahim.session.windows_account
    assert admin_client.post(f"{WA}/{account.pk}", {"employee": world.rahim.pk}).status_code == 302
    assert not AuditLog.objects.filter(action=AuditLog.Action.WINDOWS_ACCOUNT_MAP).exists()


def test_creating_an_employee_is_audited(admin_client, world):
    boss = make_staff(world.company, email="boss@este.test")
    data = {"name": "  Nasrin   Akter ", "department": world.pharmacy.pk, "manager": boss.pk, "active": "on"}
    r = admin_client.post(f"{EMPLOYEES}/new", data)
    assert r.status_code == 302 and r.url == EMPLOYEES
    nasrin = Employee.objects.get(company=world.company, name="Nasrin Akter")
    assert (nasrin.department, nasrin.manager, nasrin.active) == (world.pharmacy, boss, True)
    (row,) = changes()
    assert row.target == f"employee:{nasrin.pk}"
    assert row.extra == {
        "section": "employees", "op": "create", "name": "Nasrin Akter", "department": world.pharmacy.pk,
        "manager": boss.pk, "active": True,
    }
    assert "Nasrin Akter" in admin_client.get(EMPLOYEES).content.decode()


def test_employee_form_offers_only_this_companys_departments_and_active_users(world, other_company, company_admin):
    gone = make_staff(world.company, email="gone@este.test")
    gone.is_active = False
    gone.save()
    foreign_user = make_staff(other_company, email="x@other.test")
    form = EmployeeForm(world.company)
    assert set(form.fields["department"].queryset) == {world.pharmacy, world.sales}
    assert set(form.fields["manager"].queryset) == {company_admin}
    data = {"name": "X", "department": add_department(other_company).pk, "manager": foreign_user.pk, "active": "on"}
    bad = EmployeeForm(world.company, data)
    assert not bad.is_valid() and {"department", "manager"} <= set(bad.errors)


def test_moving_an_employee_to_another_department_recomputes_their_days(admin_client, world):
    today = local_today(world.company)
    add_summary(world.rahim, today)
    add_summary(world.karim, today)
    admin_client.post(f"{EMPLOYEES}/{world.rahim.pk}", {"name": "Rahim", "department": world.sales.pk, "active": "on"})
    world.rahim.refresh_from_db()
    assert world.rahim.department == world.sales
    assert set(DirtyDay.objects.values_list("employee_id", flat=True)) == {world.rahim.pk}
    DirtyDay.objects.all().delete()
    admin_client.post(f"{EMPLOYEES}/{world.rahim.pk}", {"name": "Rahim Uddin", "department": world.sales.pk, "active": "on"})
    assert not DirtyDay.objects.exists()


def test_deactivating_an_employee(admin_client, world):
    admin_client.post(f"{EMPLOYEES}/{world.karim.pk}", {"name": "Karim", "department": world.sales.pk})
    world.karim.refresh_from_db()
    assert not world.karim.active
    (row,) = changes()
    assert row.extra["op"] == "update" and row.extra["before"]["active"] is True and row.extra["active"] is False


def test_creating_departments_and_refusing_a_duplicate_name(admin_client, world):
    assert admin_client.post(DEPARTMENTS, {"name": " Front   desk "}).status_code == 302
    assert Department.objects.filter(company=world.company, name="Front desk").exists()
    r = admin_client.post(DEPARTMENTS, {"name": "pharmacy"})
    assert r.status_code == 200 and "There is already a department with this name." in r.content.decode()
    assert len(changes()) == 1


def test_renaming_a_department(admin_client, world):
    assert admin_client.post(f"{DEPARTMENTS}/{world.sales.pk}", {"name": "Sales & Marketing"}).status_code == 302
    world.sales.refresh_from_db()
    assert world.sales.name == "Sales & Marketing"
    (row,) = changes()
    assert row.extra == {"section": "departments", "op": "rename", "before": "Sales", "name": "Sales & Marketing"}


def test_a_department_with_employees_cannot_be_deleted(admin_client, world):
    r = admin_client.post(f"{DEPARTMENTS}/{world.sales.pk}/delete", follow=True)
    assert Department.objects.filter(pk=world.sales.pk).exists()
    assert "still has 1 employee" in r.content.decode()
    assert changes() == []


def test_an_empty_department_is_deleted(admin_client, world):
    empty = add_department(world.company, "Empty")
    assert admin_client.post(f"{DEPARTMENTS}/{empty.pk}/delete").status_code == 302
    assert not Department.objects.filter(pk=empty.pk).exists()
    (row,) = changes()
    assert row.extra == {"section": "departments", "op": "delete", "name": "Empty"}


def many_employees(company, n):
    return Employee.objects.bulk_create([Employee(company=company, name=f"Staff {i:03d}") for i in range(n)])


def test_a_small_company_gets_a_select_per_account(admin_client, world):
    add_windows_account(world.company, "newcomer")
    html = admin_client.get(WA).content.decode()
    assert '<select id="wa-' in html and "<datalist" not in html


def test_the_page_grows_linearly_with_many_employees(admin_client, world):
    many_employees(world.company, 120)
    for i in range(5):
        add_windows_account(world.company, f"small{i}")
    small = admin_client.get(WA).content.decode()
    for i in range(20):
        add_windows_account(world.company, f"big{i}")
    big = admin_client.get(WA).content.decode()
    # The employees are listed once, in one shared datalist, however many accounts there are.
    assert small.count("<option") == big.count("<option") == 122  # 120 + Rahim + Karim
    assert big.count("<datalist") == 1 and '<select id="wa-' not in big
    assert (len(big) - len(small)) / 20 < 2000  # a select per row would add over 120 options per account


def test_a_datalist_pick_maps_the_account(admin_client, world):
    many_employees(world.company, 60)
    account = add_windows_account(world.company, "newcomer")
    html = admin_client.get(WA).content.decode()
    assert f'<option value="Karim #{world.karim.pk}">' in html
    assert admin_client.post(f"{WA}/{account.pk}", {"employee": f"Karim #{world.karim.pk}"}).status_code == 302
    account.refresh_from_db()
    assert account.employee == world.karim
    mapped = world.rahim.session.windows_account
    assert f'value="Rahim #{world.rahim.pk}"' in admin_client.get(WA).content.decode()  # the current mapping
    assert mapped.employee == world.rahim


def test_a_typed_unique_name_maps_and_an_unknown_one_changes_nothing(admin_client, world):
    account = add_windows_account(world.company, "newcomer")
    assert admin_client.post(f"{WA}/{account.pk}", {"employee": "karim"}).status_code == 302
    account.refresh_from_db()
    assert account.employee == world.karim
    other = add_windows_account(world.company, "another")
    r = admin_client.post(f"{WA}/{other.pk}", {"employee": "Nobody Here"}, follow=True)
    assert "Pick an employee from the list" in r.content.decode()
    other.refresh_from_db()
    assert other.employee is None
