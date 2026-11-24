from datetime import timedelta

import pytest
from django.core import mail
from django.core.cache import cache
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accounts.models import Role, User
from alerts.models import Alert
from analytics.rollup import LAST_ROLLUP_CACHE_KEY
from audit.models import AuditLog
from companies.models import Company
from dashboard.services import health as health_service
from dashboard.services.days import local_today
from dashboard.services.health import server_health, table_counts
from dashboard.services.superadmin import timezone_choices
from dashboard.tests.helpers import add_alert, add_device, add_shot, add_summary, login_as
from ops.storage_watch import check_storage

pytestmark = pytest.mark.django_db
CONSOLE = "/app/superadmin/"
NEW = "/app/superadmin/companies/new"


def company_data(**changes):
    """The company form. A change of None leaves the field out (an unticked box)."""
    data = {"name": "Dhaka Dental", "timezone": "Asia/Dhaka", "plan": "pro", "seat_limit": 5, "stealth": "on", **changes}
    return {key: value for key, value in data.items() if value is not None}


def test_companies_list_shows_seats_used(super_client, company, other_company):
    add_device(company)
    add_device(company)
    add_device(company, revoked=True)
    html = super_client.get(CONSOLE).content.decode()
    assert "Este Medical" in html and "Other Co" in html
    assert "2 / 10" in html and "0 / 10" in html


def test_timezones_come_from_zoneinfo_and_default_to_dhaka(super_client):
    names = [value for value, _ in timezone_choices()]
    assert "Asia/Dhaka" in names and "Europe/London" in names and "UTC" in names and names == sorted(names)
    html = super_client.get(NEW).content.decode()
    assert '<option value="Asia/Dhaka" selected>Asia/Dhaka</option>' in html


def test_creating_a_company_is_audited(super_client, super_admin):
    r = super_client.post(NEW, company_data())
    company = Company.objects.get(name="Dhaka Dental")
    assert r.status_code == 302 and r.url == f"/app/superadmin/companies/{company.pk}"
    assert (company.timezone, company.seat_limit, company.stealth) == ("Asia/Dhaka", 5, True)
    row = AuditLog.objects.get(action=AuditLog.Action.COMPANY_CHANGE)
    assert row.user == super_admin and row.company == company
    assert row.extra == {
        "op": "create",
        "fields": {"name": "Dhaka Dental", "timezone": "Asia/Dhaka", "plan": "pro", "seat_limit": 5, "stealth": True},
    }


def test_editing_a_company_is_audited(super_client, company):
    data = company_data(name="Este Medical", timezone="Asia/Kolkata", seat_limit=12, stealth=None)
    assert super_client.post(f"/app/superadmin/companies/{company.pk}", data).status_code == 302
    company.refresh_from_db()
    assert (company.timezone, company.seat_limit, company.stealth) == ("Asia/Kolkata", 12, False)
    extra = AuditLog.objects.get(action=AuditLog.Action.COMPANY_CHANGE).extra
    assert extra["op"] == "update" and extra["before"]["seat_limit"] == 10 and extra["fields"]["seat_limit"] == 12


@pytest.mark.parametrize("field,value", [("seat_limit", 0), ("timezone", "Mars/Olympus"), ("name", "")])
def test_bad_company_values_are_refused(super_client, field, value):
    r = super_client.post(NEW, company_data(**{field: value}))
    assert r.status_code == 200 and field in r.context["form"].errors
    assert not Company.objects.filter(name="Dhaka Dental").exists()


def test_inviting_the_first_admin(super_client, super_admin, company):
    r = super_client.post(f"/app/superadmin/companies/{company.pk}/invite", {"email": "Owner@este.test", "name": "Owner"})
    assert r.status_code == 302 and r.url == f"/app/superadmin/companies/{company.pk}"
    owner = User.objects.get(email="owner@este.test")
    assert (owner.role, owner.company, owner.has_usable_password()) == (Role.COMPANY_ADMIN, company, False)
    assert mail.outbox[0].to == ["owner@este.test"]
    row = AuditLog.objects.get(action=AuditLog.Action.USER_INVITE)
    assert row.user == super_admin and row.company == company and row.extra["role"] == "company_admin"
    html = super_client.get(f"/app/superadmin/companies/{company.pk}").content.decode()
    assert "owner@este.test" in html and "Invite pending" in html


def test_inviting_a_taken_email_shows_the_error(super_client, company, company_admin):
    r = super_client.post(f"/app/superadmin/companies/{company.pk}/invite", {"email": "admin@este.test"})
    assert r.status_code == 200 and "already has an Argus account" in r.content.decode()


@pytest.fixture
def private_cache(settings):
    """The health page reads what the storage watch and the rollup left in the cache. Not the shared dev Redis."""
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "health"}}
    cache.clear()
    yield
    cache.clear()


def test_server_health_numbers(world, settings, private_cache):
    settings.ARGUS_STORAGE_CAPACITY_BYTES = 1000
    add_shot(world.rahim, timezone.now())  # 1000 bytes
    check_storage()
    finished = timezone.now()
    cache.set(LAST_ROLLUP_CACHE_KEY, finished)
    late = add_alert(world.rahim)
    Alert.objects.filter(pk=late.pk).update(created_at=timezone.now() - timedelta(minutes=20))
    add_alert(world.rahim)  # just raised: the email still has 10 minutes
    sent = add_alert(world.rahim, notified_at=timezone.now())
    Alert.objects.filter(pk=sent.pk).update(created_at=timezone.now() - timedelta(hours=1))
    health = server_health()
    assert health["storage_used"] == 1000 and health["storage_percent"] == 100.0
    assert health["db_size"] > 0
    assert (health["devices_online"], health["devices_total"]) == (3, 3)
    assert health["alerts_unsent"] == 1
    assert health["last_rollup"] == finished and health["storage_measured_at"] is not None
    counts = {c.table: c for c in health["tables"]}
    assert counts["monitoring_employee"].rows == 3 and not counts["monitoring_employee"].estimated


def test_big_tables_use_the_planner_estimate(company, monkeypatch):
    with connection.cursor() as cursor:
        cursor.execute("ANALYZE companies_company")
    monkeypatch.setattr(health_service, "EXACT_BELOW", 0)
    counts = {c.table: c for c in table_counts()}
    assert counts["companies_company"].estimated


def test_the_health_page_renders(super_client):
    html = super_client.get("/app/superadmin/health").content.decode()
    assert "Server health" in html and "Database" in html and "Unsent alert emails" in html


def test_the_health_page_says_when_nothing_is_measured_yet(super_client, private_cache):
    html = super_client.get("/app/superadmin/health").content.decode()
    assert "Not measured yet" in html and "Never" in html


def test_the_health_page_runs_no_aggregate_over_big_tables(super_client, world, private_cache):
    add_shot(world.rahim, timezone.now())
    add_summary(world.rahim, local_today(world.company))
    check_storage()
    with CaptureQueriesContext(connection) as queries:
        html = super_client.get("/app/superadmin/health").content.decode()
    assert "1000 bytes" in html or "1000 bytes" in html
    sql = [q["sql"].upper() for q in queries.captured_queries]
    assert not [q for q in sql if "SUM(" in q or "MAX(" in q], sql


def test_the_admin_console_is_in_the_sidebar_for_super_admins_only(super_client, company_admin):
    assert 'href="/app/superadmin/"' in super_client.get(CONSOLE).content.decode()
    other = login_as(Client(), company_admin)
    assert 'href="/app/superadmin/"' not in other.get("/app/").content.decode()


def test_the_edit_form_warns_that_a_time_zone_change_recomputes(super_client, company):
    html = super_client.get(f"/app/superadmin/companies/{company.pk}").content.decode()
    assert "existing daily summaries will be recomputed for the last 31 days" in html
    assert "recomputed" not in super_client.get(NEW).content.decode()


def test_a_time_zone_change_marks_the_last_31_days_dirty(super_client, world):
    from analytics.models import DirtyDay

    company = world.company
    add_summary(world.rahim, local_today(company) - timedelta(days=3))
    add_summary(world.outsider, local_today(world.outsider.company))
    data = company_data(name=company.name, timezone="America/New_York", seat_limit=10)
    assert super_client.post(f"/app/superadmin/companies/{company.pk}", data).status_code == 302
    company.refresh_from_db()
    today = local_today(company)
    days = set(DirtyDay.objects.filter(employee=world.rahim).values_list("date", flat=True))
    assert days == {today - timedelta(days=n) for n in range(31)}
    assert not DirtyDay.objects.exclude(employee=world.rahim).exists()


def test_other_company_changes_mark_nothing(super_client, world):
    from analytics.models import DirtyDay

    add_summary(world.rahim, local_today(world.company))
    data = company_data(name="Este Medical", timezone=world.company.timezone, seat_limit=11)
    assert super_client.post(f"/app/superadmin/companies/{world.company.pk}", data).status_code == 302
    assert not DirtyDay.objects.exists()
