from datetime import date, timedelta

import pytest

from analytics.models import DailySummary
from dashboard.services.reports import (
    MAX_DAYS,
    ReportQuery,
    attendance_rows,
    csv_table,
    parse_report,
    productivity_rows,
    report_data,
    row_count,
    total_row,
    usage_rows,
)
from dashboard.tests.helpers import add_event, add_summary, local, make_employee
from monitoring.models import ActivityEvent, Employee

pytestmark = pytest.mark.django_db
NOW = local(date(2026, 11, 24), 12)
DAY = date(2026, 11, 20)
TZ = "Asia/Dhaka"


def query(kind="productivity", group="employee", start=date(2026, 11, 18), end=date(2026, 11, 24)):
    return ReportQuery(kind, start, end, group)


def scoped_sets(world):
    """What the views pass in: the company's rows (an admin's scope)."""
    company = world.company
    return (
        Employee.objects.filter(company=company),
        ActivityEvent.objects.filter(company=company),
        DailySummary.objects.filter(company=company),
    )


def test_default_range_is_the_last_seven_local_days(company):
    q = parse_report({}, company, now=NOW)
    assert (q.kind, q.group, q.start, q.end, q.clamped, q.days) == (
        "productivity", "employee", date(2026, 11, 18), date(2026, 11, 24), False, 7,
    )
    assert q.filename("csv") == "argus-productivity-20261118-20261124.csv"


def test_a_range_longer_than_92_days_is_cut_from_the_start(company):
    q = parse_report({"from": "2026-01-01", "to": "2026-11-24"}, company, now=NOW)
    assert (q.start, q.end, q.days, q.clamped) == (date(2026, 8, 25), date(2026, 11, 24), MAX_DAYS, True)


def test_reversed_future_and_malformed_dates(company):
    q = parse_report({"from": "2026-11-22", "to": "2026-11-20"}, company, now=NOW)
    assert (q.start, q.end) == (date(2026, 11, 20), date(2026, 11, 22))
    q = parse_report({"from": "2026-11-20", "to": "2027-01-01"}, company, now=NOW)
    assert (q.start, q.end) == (date(2026, 11, 20), date(2026, 11, 24))
    q = parse_report({"from": "yesterday", "to": "nope"}, company, now=NOW)
    assert (q.start, q.end) == (date(2026, 11, 18), date(2026, 11, 24))


def test_unknown_kind_and_group_fall_back(company):
    q = parse_report({"kind": "salaries", "group": "team"}, company, now=NOW)
    assert (q.kind, q.group) == ("productivity", "employee")
    assert parse_report({"kind": "attendance", "group": "department"}, company, now=NOW).params() == {
        "kind": "attendance", "from": "2026-11-18", "to": "2026-11-24", "group": "department",
    }


def test_productivity_by_employee_sums_the_range(world):
    add_summary(world.rahim, DAY, productive_s=3600, unproductive_s=1200, neutral_s=1200, idle_s=600)
    add_summary(world.rahim, DAY + timedelta(days=1), productive_s=1800)
    add_summary(world.rahim, date(2026, 11, 10), productive_s=99999)  # before the range
    add_summary(world.outsider, DAY, productive_s=5000)  # another company
    employees, _, _ = scoped_sets(world)
    karim, rahim = productivity_rows(employees, query())
    assert (karim.label, karim.productive_s, karim.active_s, karim.productivity) == ("Karim", 0, 0, None)
    assert (rahim.label, rahim.productive_s, rahim.unproductive_s, rahim.neutral_s, rahim.idle_s) == (
        "Rahim", 5400, 1200, 1200, 600,
    )
    assert rahim.active_s == 7800 and round(rahim.productivity, 1) == 69.2


def test_productivity_by_department_with_a_total(world):
    nasrin = make_employee(world.company, "Nasrin", world.pharmacy)
    lina = make_employee(world.company, "Lina")
    add_summary(world.rahim, DAY, productive_s=3600)
    add_summary(nasrin, DAY, productive_s=1800, unproductive_s=1800)
    add_summary(lina, DAY, neutral_s=600)
    employees, _, _ = scoped_sets(world)
    rows = productivity_rows(employees, query(group="department"))
    assert [(r.label, r.employees, r.productive_s, r.unproductive_s, r.neutral_s) for r in rows] == [
        ("Pharmacy", 2, 5400, 1800, 0), ("Sales", 1, 0, 0, 0), ("No department", 1, 0, 0, 600),
    ]
    total = total_row(rows)
    assert (total.label, total.employees, total.productive_s, total.active_s) == ("Total", 4, 5400, 7800)


def test_inactive_employees_appear_only_with_time_in_the_range(world):
    gone = make_employee(world.company, "Gone")
    left = make_employee(world.company, "Left")
    Employee.objects.filter(pk__in=[gone.pk, left.pk]).update(active=False)
    add_summary(left, DAY, productive_s=60)
    add_summary(gone, date(2026, 10, 1), productive_s=60)
    employees, _, _ = scoped_sets(world)
    assert [r.label for r in productivity_rows(employees, query())] == ["Karim", "Left", "Rahim"]


def test_usage_clips_events_to_the_range_and_skips_idle(world):
    first = date(2026, 11, 18)
    add_event(world.rahim, local(first - timedelta(days=1), 23, 55), local(first, 0, 5), app="excel.exe")
    add_event(world.rahim, local(DAY, 10), local(DAY, 10, 15), app="chrome.exe", domain="facebook.com")
    add_event(world.rahim, local(DAY, 11), local(DAY, 11, 10), app="chrome.exe", idle=True)
    add_event(world.outsider, local(DAY, 10), local(DAY, 10, 15), app="excel.exe")
    _, events, _ = scoped_sets(world)
    apps = usage_rows(events, "app", query(kind="apps"), TZ)
    assert [(r.group, r.label, r.seconds) for r in apps] == [("Rahim", "chrome.exe", 900), ("Rahim", "excel.exe", 300)]
    domains = usage_rows(events, "domain", query(kind="apps"), TZ)
    assert [(r.group, r.label, r.seconds) for r in domains] == [("Rahim", "facebook.com", 900)]
    with pytest.raises(ValueError):
        usage_rows(events, "title", query(kind="apps"), TZ)


def test_usage_by_department_keeps_the_largest_per_group(world):
    for i, app in enumerate(["a.exe", "b.exe", "c.exe"]):
        add_event(world.rahim, local(DAY, 9, i * 10), local(DAY, 9, i * 10 + 5 + i), app=app)
    add_event(world.karim, local(DAY, 9), local(DAY, 9, 5), app="a.exe")
    _, events, _ = scoped_sets(world)
    rows = usage_rows(events, "app", query(kind="apps", group="department"), TZ, limit_per_group=2)
    assert [(r.group, r.label, r.seconds) for r in rows] == [
        ("Pharmacy", "c.exe", 420), ("Pharmacy", "b.exe", 360), ("Sales", "a.exe", 300),
    ]


def test_attendance_has_one_row_per_employee_day_with_activity(world):
    before = DAY - timedelta(days=1)
    add_summary(
        world.rahim, DAY, productive_s=3000, neutral_s=600, idle_s=300,
        first_activity=local(DAY, 9, 2), last_activity=local(DAY, 17, 45),
    )
    add_summary(world.rahim, DAY + timedelta(days=1))  # rolled up, nothing done
    add_summary(world.karim, before, unproductive_s=60, first_activity=local(before, 10), last_activity=local(before, 10, 1))
    _, _, summaries = scoped_sets(world)
    rows = attendance_rows(summaries, query(kind="attendance"))
    assert [(r.employee, r.department, r.date) for r in rows] == [("Karim", "Sales", before), ("Rahim", "Pharmacy", DAY)]
    assert (rows[1].first, rows[1].last, rows[1].active_s, rows[1].idle_s) == (
        local(DAY, 9, 2), local(DAY, 17, 45), 3600, 300,
    )
    by_department = attendance_rows(summaries, query(kind="attendance", group="department"))
    assert [r.employee for r in by_department] == ["Rahim", "Karim"]


def test_csv_productivity_table(world):
    add_summary(world.rahim, DAY, productive_s=5400, idle_s=1800)
    q = query()
    header, rows = csv_table(q, report_data(q, *scoped_sets(world), TZ), TZ)
    assert header == [
        "Employee", "Productive (h)", "Unproductive (h)", "Neutral (h)", "Idle (h)", "Active (h)", "Productivity %",
    ]
    assert rows == [
        ["Karim", 0.0, 0.0, 0.0, 0.0, 0.0, ""],
        ["Rahim", 1.5, 0.0, 0.0, 0.5, 1.5, 100.0],
        ["Total", 1.5, 0.0, 0.0, 0.5, 1.5, 100.0],
    ]
    q = query(group="department")
    header, rows = csv_table(q, report_data(q, *scoped_sets(world), TZ), TZ)
    assert header[:2] == ["Department", "Employees"] and rows[0][:3] == ["Pharmacy", 1, 1.5]


def test_csv_apps_table(world):
    add_event(world.rahim, local(DAY, 10), local(DAY, 10, 15), app="chrome.exe", domain="facebook.com")
    q = query(kind="apps")
    data = report_data(q, *scoped_sets(world), TZ)
    header, rows = csv_table(q, data, TZ)
    assert header == ["Employee", "Type", "Name", "Hours"]
    assert rows == [["Rahim", "Application", "chrome.exe", 0.25], ["Rahim", "Website", "facebook.com", 0.25]]
    assert row_count(q, data) == 2


def test_csv_attendance_table_uses_local_times(world):
    add_summary(
        world.rahim, DAY, productive_s=7200, idle_s=900,
        first_activity=local(DAY, 9, 5), last_activity=local(DAY, 18, 30),
    )
    q = query(kind="attendance")
    header, rows = csv_table(q, report_data(q, *scoped_sets(world), TZ), TZ)
    assert header == ["Employee", "Department", "Date", "First activity", "Last activity", "Active (h)", "Idle (h)"]
    assert rows == [["Rahim", "Pharmacy", "2026-11-20", "09:05", "18:30", 2.0, 0.25]]
