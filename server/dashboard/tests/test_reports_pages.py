from datetime import timedelta

import pytest

from accounts.models import Role
from audit.models import AuditLog
from dashboard.services.days import local_today
from dashboard.tests.helpers import add_event, add_summary, local, login_as

pytestmark = pytest.mark.django_db
PAGE = "/app/reports"
CSV = "/app/reports/export.csv"


def csv_text(response):
    assert response.status_code == 200
    return b"".join(response.streaming_content).decode("utf-8-sig")


def test_reports_default_to_the_last_seven_local_days(admin_client, world):
    today = local_today(world.company)
    html = admin_client.get(PAGE).content.decode()
    assert f'name="from" value="{today - timedelta(days=6):%Y-%m-%d}"' in html
    assert f'name="to" value="{today:%Y-%m-%d}"' in html
    assert 'aria-current="page">Productivity</a>' in html


def test_productivity_numbers_on_the_page(admin_client, world):
    day = local_today(world.company) - timedelta(days=1)
    add_summary(world.rahim, day, productive_s=7200, unproductive_s=1800, idle_s=600)
    html = admin_client.get(PAGE).content.decode()
    assert "2h 00m" in html and "30m" in html and "80%" in html
    assert "<tfoot>" in html and "Total" in html


def test_department_grouping_on_the_page(admin_client, world):
    html = admin_client.get(PAGE + "?group=department").content.decode()
    assert "Pharmacy" in html and "Sales" in html and ">Employees</th>" in html


def test_apps_report_lists_apps_and_websites_per_employee(admin_client, world):
    day = local_today(world.company) - timedelta(days=1)
    add_event(world.rahim, local(day, 10), local(day, 10, 15), app="excel.exe", domain="")
    add_event(world.rahim, local(day, 11), local(day, 11, 10), app="chrome.exe", domain="daraz.com.bd")
    html = admin_client.get(PAGE + "?kind=apps").content.decode()
    assert "excel.exe" in html and "daraz.com.bd" in html and '<h3 class="group-head">Rahim</h3>' in html


def test_attendance_shows_company_local_first_and_last_activity(admin_client, world):
    day = local_today(world.company) - timedelta(days=1)
    add_summary(world.rahim, day, productive_s=3600, first_activity=local(day, 9, 5), last_activity=local(day, 17, 40))
    html = admin_client.get(PAGE + "?kind=attendance").content.decode()
    assert "09:05" in html and "17:40" in html and "1h 00m" in html


def test_long_ranges_are_cut_with_a_note(admin_client, world):
    today = local_today(world.company)
    html = admin_client.get(f"{PAGE}?from={today - timedelta(days=200):%Y-%m-%d}&to={today:%Y-%m-%d}").content.decode()
    assert "at most 92 days" in html
    assert f'name="from" value="{today - timedelta(days=91):%Y-%m-%d}"' in html


def test_csv_export_has_a_bom_a_header_and_is_audited(admin_client, world, company_admin):
    day = local_today(world.company) - timedelta(days=1)
    add_summary(world.rahim, day, productive_s=5400)
    r = admin_client.get(CSV + f"?from={day:%Y-%m-%d}&to={day:%Y-%m-%d}")
    assert r["Content-Disposition"] == f'attachment; filename="argus-productivity-{day:%Y%m%d}-{day:%Y%m%d}.csv"'
    lines = csv_text(r).splitlines()
    assert lines[0].startswith('"Employee","Employee ID","Productive (h)"')
    assert f'"Rahim","{world.rahim.pk}","1.5","0.0","0.0","0.0","1.5","100.0"' in lines
    row = AuditLog.objects.get(action=AuditLog.Action.REPORT_EXPORT)
    assert row.user == company_admin and row.company == world.company and row.target == "report:productivity"
    assert row.extra == {
        "format": "csv", "rows": 3, "kind": "productivity", "from": day.isoformat(), "to": day.isoformat(), "group": "employee",
    }


def test_csv_export_escapes_formulas_from_captured_app_names(admin_client, world):
    day = local_today(world.company) - timedelta(days=1)
    add_event(world.rahim, local(day, 10), local(day, 10, 15), app="=cmd|' /C calc'!A0", domain="")
    text = csv_text(admin_client.get(CSV + "?kind=apps"))
    assert "\"'=cmd|' /C calc'!A0\"" in text
    assert '"=cmd' not in text


def test_reports_are_in_the_sidebar_for_managers_too(client, make_user, world, company):
    login_as(client, make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy]))
    html = client.get("/app/").content.decode()
    assert 'href="/app/reports"' in html
    assert client.get(PAGE).status_code == 200


def test_a_long_attendance_page_shows_the_first_rows_and_points_to_the_csv(admin_client, world, monkeypatch):
    monkeypatch.setattr("dashboard.views.reports.MAX_PAGE_ROWS", 1)
    day = local_today(world.company) - timedelta(days=1)
    add_summary(world.rahim, day, productive_s=60, first_activity=local(day, 9, 5), last_activity=local(day, 9, 6))
    add_summary(world.karim, day, productive_s=60, first_activity=local(day, 8, 1), last_activity=local(day, 8, 2))
    html = admin_client.get(PAGE + "?kind=attendance").content.decode()
    assert "08:01" in html and "09:05" not in html
    assert "Only the first 1 rows are shown" in html and "Download the CSV" in html


def test_a_long_apps_page_is_cut_across_apps_and_websites(admin_client, world, monkeypatch):
    monkeypatch.setattr("dashboard.views.reports.MAX_PAGE_ROWS", 2)
    day = local_today(world.company) - timedelta(days=1)
    add_event(world.rahim, local(day, 10), local(day, 10, 15), app="excel.exe", domain="")
    add_event(world.rahim, local(day, 11), local(day, 11, 10), app="chrome.exe", domain="daraz.com.bd")
    add_event(world.rahim, local(day, 12), local(day, 12, 5), app="chrome.exe", domain="bdnews24.com")
    html = admin_client.get(PAGE + "?kind=apps").content.decode()
    assert html.count('<td data-label="Application">') + html.count('<td data-label="Website">') == 2
    assert "Only the first 2 rows are shown" in html


def test_a_short_report_has_no_cut_note(admin_client, world):
    assert "Only the first" not in admin_client.get(PAGE + "?kind=attendance").content.decode()


def test_same_named_employees_get_separate_groups_on_the_apps_page(admin_client, world):
    from dashboard.tests.helpers import make_employee

    sales_rahim = make_employee(world.company, "Rahim", world.sales)
    day = local_today(world.company) - timedelta(days=1)
    add_event(world.rahim, local(day, 10), local(day, 10, 15), app="excel.exe", domain="")
    add_event(sales_rahim, local(day, 11), local(day, 11, 10), app="excel.exe", domain="")
    html = admin_client.get(PAGE + "?kind=apps").content.decode()
    assert '<h3 class="group-head">Rahim (Pharmacy)</h3>' in html
    assert '<h3 class="group-head">Rahim (Sales)</h3>' in html


def test_csv_has_the_group_id(admin_client, world):
    day = local_today(world.company) - timedelta(days=1)
    add_summary(world.rahim, day, productive_s=5400)
    import csv

    text = csv_text(admin_client.get(CSV + f"?from={day:%Y-%m-%d}&to={day:%Y-%m-%d}"))
    header, karim, rahim, total = csv.reader(text.splitlines())
    assert header[:3] == ["Employee", "Employee ID", "Productive (h)"]
    assert rahim[:3] == ["Rahim", str(world.rahim.pk), "1.5"] and total[:2] == ["Total", ""]
