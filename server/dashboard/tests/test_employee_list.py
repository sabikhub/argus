import pytest

from accounts.models import Role
from companies.models import Department
from dashboard.services.days import local_today
from dashboard.tests.helpers import add_summary, login_as

pytestmark = pytest.mark.django_db


def names(response):
    return [row.employee.name for row in response.context["rows"]]


def test_list_shows_status_hours_and_productivity(admin_client, world, company):
    add_summary(world.rahim, local_today(company), productive_s=1800, unproductive_s=900, neutral_s=900)
    r = admin_client.get("/app/employees")
    assert r.status_code == 200
    assert names(r) == ["Karim", "Rahim"]
    html = r.content.decode()
    assert "1h 00m" in html and "50%" in html and "—" in html
    assert 'data-label="Productivity"' in html and "Outsider" not in html
    assert f'href="/app/employees/{world.rahim.pk}/"' in html


def test_department_filter(admin_client, world):
    r = admin_client.get(f"/app/employees?department={world.pharmacy.pk}")
    assert names(r) == ["Rahim"]
    assert r.context["selected_department"] == world.pharmacy.pk


def test_unknown_or_foreign_department_shows_everyone(admin_client, world, other_company):
    foreign = Department.objects.create(company=other_company, name="Ops")
    for value in ("abc", str(foreign.pk), "999999"):
        assert names(admin_client.get(f"/app/employees?department={value}")) == ["Karim", "Rahim"]


def test_htmx_filter_returns_only_the_rows(admin_client, world):
    r = admin_client.get(f"/app/employees?department={world.sales.pk}", HTTP_HX_REQUEST="true")
    assert b"<html" not in r.content and b"Karim" in r.content and b"Rahim" not in r.content
    assert "HX-Request" in r["Vary"]
    restore = admin_client.get("/app/employees", HTTP_HX_REQUEST="true", HTTP_HX_HISTORY_RESTORE_REQUEST="true")
    assert b"<html" in restore.content


def test_manager_sees_only_managed_departments(client, make_user, world, company):
    manager = make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy])
    login_as(client, manager)
    r = client.get("/app/employees")
    assert names(r) == ["Rahim"]
    assert [d.name for d in r.context["departments"]] == ["Pharmacy"]
    assert names(client.get(f"/app/employees?department={world.sales.pk}")) == ["Rahim"]


def test_sidebar_links_to_employees(admin_client):
    assert b'href="/app/employees"' in admin_client.get("/app/").content
