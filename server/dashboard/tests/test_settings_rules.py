from datetime import timedelta

import pytest
from django.urls import reverse

from accounts.models import Role
from analytics.models import DirtyDay, ProductivityRule
from audit.models import AuditLog
from dashboard.services.days import local_today
from dashboard.services.productivity_rules import ProductivityRuleForm
from dashboard.services.recompute import mark_recent_days_dirty
from dashboard.tests.helpers import add_department, add_productivity_rule, add_summary, login_as

pytestmark = pytest.mark.django_db
RULES = "/app/settings/productivity"


def dirty(employee):
    return set(DirtyDay.objects.filter(employee=employee).values_list("date", flat=True))


def form(company, **data):
    data = {"match_type": "domain", "pattern": "facebook.com", "category": "unproductive", "department": "", **data}
    return ProductivityRuleForm(company, data, instance=ProductivityRule(company=company))


def post_rule(client, url=RULES, **data):
    data = {"match_type": "app", "pattern": "excel.exe", "category": "productive", "department": "", **data}
    return client.post(url, data)


def test_recent_summaries_of_the_last_31_days_are_marked_dirty(world):
    today = local_today(world.company)
    for back in (0, 30, 31):
        add_summary(world.rahim, today - timedelta(days=back))
    add_summary(world.outsider, today)
    assert mark_recent_days_dirty(world.company) == 2
    assert dirty(world.rahim) == {today, today - timedelta(days=30)}
    assert dirty(world.outsider) == set()


def test_marking_can_be_limited_to_some_employees(world):
    today = local_today(world.company)
    add_summary(world.rahim, today)
    add_summary(world.karim, today)
    assert mark_recent_days_dirty(world.company, employee_ids=[world.karim.pk]) == 1
    assert dirty(world.rahim) == set() and dirty(world.karim) == {today}


def test_form_stores_the_normalised_pattern(world):
    f = form(world.company, pattern="https://www.Facebook.com/feed?x=1")
    assert f.is_valid(), f.errors
    assert f.save().pattern == "www.facebook.com"


def test_a_duplicate_is_a_form_error(world):
    add_productivity_rule(world.company, "facebook.com", match_type="domain")
    f = form(world.company, pattern="FACEBOOK.com")
    assert not f.is_valid()
    assert f.errors["pattern"] == ["There is already a rule for this pattern here."]


def test_the_same_pattern_for_a_department_is_a_separate_rule(world):
    add_productivity_rule(world.company, "facebook.com", match_type="domain")
    assert form(world.company, department=world.pharmacy.pk).is_valid()


def test_only_this_companys_departments_are_offered(world, other_company):
    foreign = add_department(other_company, "Foreign")
    f = form(world.company, department=foreign.pk)
    assert not f.is_valid() and "department" in f.errors
    assert set(f.fields["department"].queryset) == {world.pharmacy, world.sales}


def test_a_pattern_that_normalises_to_nothing_is_rejected(world):
    f = form(world.company, pattern="https://")
    assert not f.is_valid() and f.errors["pattern"] == ["Enter an app name or a website."]


def test_settings_home_links_every_section(admin_client, world):
    from dashboard.views.settings_index import SECTIONS

    html = admin_client.get("/app/settings/").content.decode()
    for name, *_ in SECTIONS:
        assert f'href="{reverse(name)}"' in html


def test_adding_a_rule_marks_recent_days_and_is_audited(admin_client, world, company_admin):
    today = local_today(world.company)
    add_summary(world.rahim, today - timedelta(days=3))
    r = post_rule(admin_client, pattern="Excel.EXE")
    assert r.status_code == 302 and r.url == RULES
    rule = ProductivityRule.objects.get(company=world.company, pattern="excel.exe")
    assert dirty(world.rahim) == {today - timedelta(days=3)}
    row = AuditLog.objects.get(action=AuditLog.Action.SETTINGS_CHANGE)
    assert row.user == company_admin and row.company == world.company and row.target == f"productivity_rule:{rule.pk}"
    assert row.extra == {
        "section": "productivity_rules", "op": "create", "match_type": "app", "pattern": "excel.exe",
        "category": "productive", "department": None,
    }
    html = admin_client.get(RULES).content.decode()
    assert "excel.exe" in html and "Saved." in html


def test_editing_a_rule_audits_before_and_after(admin_client, world):
    rule = add_productivity_rule(world.company, "facebook.com", match_type="domain", category="unproductive")
    r = post_rule(admin_client, f"{RULES}/{rule.pk}", match_type="domain", pattern="facebook.com", category="neutral",
                  department=world.sales.pk)
    assert r.status_code == 302
    rule.refresh_from_db()
    assert (rule.category, rule.department) == ("neutral", world.sales)
    extra = AuditLog.objects.get(action=AuditLog.Action.SETTINGS_CHANGE).extra
    assert extra["op"] == "update" and extra["before"]["category"] == "unproductive" and extra["department"] == world.sales.pk


def test_deleting_a_rule(admin_client, world):
    rule = add_productivity_rule(world.company)
    assert admin_client.post(f"{RULES}/{rule.pk}/delete").status_code == 302
    assert not ProductivityRule.objects.filter(pk=rule.pk).exists()
    assert AuditLog.objects.get(action=AuditLog.Action.SETTINGS_CHANGE).extra["op"] == "delete"


def test_a_duplicate_shows_an_error_on_the_page(admin_client, world):
    add_productivity_rule(world.company, "excel.exe")
    r = post_rule(admin_client)
    assert r.status_code == 200 and "There is already a rule for this pattern here." in r.content.decode()
    assert ProductivityRule.objects.filter(company=world.company).count() == 1


def test_a_race_on_the_unique_constraint_becomes_a_form_error(admin_client, world, monkeypatch):
    """Two admins add the same pattern at once: both pass the form check, the database refuses the second."""
    original = ProductivityRuleForm.clean

    def clean_then_someone_else_saves(self):
        cleaned = original(self)
        add_productivity_rule(world.company, "excel.exe")
        return cleaned

    monkeypatch.setattr(ProductivityRuleForm, "clean", clean_then_someone_else_saves)
    r = post_rule(admin_client)
    assert r.status_code == 200 and "There is already a rule for this pattern here." in r.content.decode()
    assert ProductivityRule.objects.filter(company=world.company).count() == 1


def test_settings_are_in_the_sidebar_for_admins_only(admin_client, client, make_user, world, company):
    assert 'href="/app/settings/"' in admin_client.get("/app/").content.decode()
    login_as(client, make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy]))
    assert 'href="/app/settings/"' not in client.get("/app/").content.decode()


def test_marking_upserts_every_pair_in_one_query(world):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    today = local_today(world.company)
    for employee in (world.rahim, world.karim):
        add_summary(employee, today)
        add_summary(employee, today - timedelta(days=1))
    DirtyDay.objects.create(company=world.company, employee=world.rahim, date=today)  # an existing marker
    old_token = DirtyDay.objects.get(employee=world.rahim, date=today).token
    with CaptureQueriesContext(connection) as queries:
        assert mark_recent_days_dirty(world.company) == 4
    inserts = [q["sql"] for q in queries.captured_queries if q["sql"].startswith('INSERT INTO "analytics_dirtyday"')]
    assert len(inserts) == 1 and len(queries.captured_queries) == 2
    assert dirty(world.rahim) == dirty(world.karim) == {today, today - timedelta(days=1)}
    assert DirtyDay.objects.get(employee=world.rahim, date=today).token != old_token


def test_marking_can_be_limited_to_departments(world):
    from dashboard.tests.helpers import make_employee

    today = local_today(world.company)
    loose = make_employee(world.company, "Lina")
    for employee in (world.rahim, world.karim, loose):
        add_summary(employee, today)
    assert mark_recent_days_dirty(world.company, department_ids=[world.pharmacy.pk]) == 1
    assert dirty(world.rahim) == {today} and dirty(world.karim) == dirty(loose) == set()


def test_a_department_rule_marks_only_that_departments_employees(admin_client, world):
    today = local_today(world.company)
    add_summary(world.rahim, today)
    add_summary(world.karim, today)
    assert post_rule(admin_client, department=world.pharmacy.pk).status_code == 302
    assert dirty(world.rahim) == {today} and dirty(world.karim) == set()


def test_moving_a_rule_to_another_department_marks_both(admin_client, world):
    today = local_today(world.company)
    add_summary(world.rahim, today)
    add_summary(world.karim, today)
    rule = add_productivity_rule(world.company, "excel.exe", department=world.pharmacy)
    data = {"match_type": "app", "pattern": "excel.exe", "category": "productive", "department": world.sales.pk}
    assert admin_client.post(f"{RULES}/{rule.pk}", data).status_code == 302
    assert dirty(world.rahim) == dirty(world.karim) == {today}


def test_deleting_a_department_rule_marks_only_that_department(admin_client, world):
    today = local_today(world.company)
    add_summary(world.rahim, today)
    add_summary(world.karim, today)
    rule = add_productivity_rule(world.company, "excel.exe", department=world.sales)
    assert admin_client.post(f"{RULES}/{rule.pk}/delete").status_code == 302
    assert dirty(world.karim) == {today} and dirty(world.rahim) == set()


def test_marking_every_recent_day_for_employees_with_summaries(world):
    today = local_today(world.company)
    add_summary(world.rahim, today - timedelta(days=5))
    add_summary(world.rahim, today - timedelta(days=40))  # outside the window
    assert mark_recent_days_dirty(world.company, every_day=True) == 31
    assert dirty(world.rahim) == {today - timedelta(days=n) for n in range(31)}
    assert dirty(world.karim) == set()
