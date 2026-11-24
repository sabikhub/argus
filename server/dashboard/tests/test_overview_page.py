from datetime import timedelta

import pytest
from django.utils import timezone

from accounts.models import Role
from alerts.models import Alert
from dashboard.services.days import local_today
from dashboard.tests.helpers import add_event, add_summary, login_as

pytestmark = pytest.mark.django_db


def test_overview_shows_todays_numbers_for_the_company(admin_client, world, company, other_company):
    now = timezone.now()
    today = local_today(company, now)
    add_summary(
        world.rahim, today, productive_s=7200, unproductive_s=1800, neutral_s=600, idle_s=300,
        top_apps=[{"app": "excel.exe", "seconds": 7200}],
    )
    add_summary(world.outsider, today, productive_s=99999)
    add_event(world.rahim, now - timedelta(minutes=2), now, app="chrome.exe", domain="daraz.com.bd", title="Daraz")
    Alert.objects.create(company=company, type="tamper", severity="high", dedupe_key="a1", employee=world.rahim)
    Alert.objects.create(company=other_company, type="tamper", severity="high", dedupe_key="a2")

    r = admin_client.get("/app/")

    assert r.status_code == 200
    assert r.context["totals"] == {"productive_s": 7200, "unproductive_s": 1800, "neutral_s": 600, "idle_s": 300}
    assert [t.employee.name for t in r.context["tiles"]] == ["Karim", "Rahim"]
    assert (r.context["tiles"][1].status, r.context["tiles"][1].app) == ("online", "chrome.exe")
    assert [row.label for row in r.context["top_apps"]] == ["excel.exe"]
    assert [row.label for row in r.context["top_domains"]] == ["daraz.com.bd"]
    assert [a.dedupe_key for a in r.context["alerts"]] == ["a1"]
    html = r.content.decode()
    assert "2h 00m" in html and "Outsider" not in html
    assert 'hx-get="/app/partials/overview"' in html and 'hx-trigger="every 30s [document.visibilityState==\'visible\']"' in html
    assert f'href="/app/employees/{world.rahim.pk}/"' in html


def test_partial_is_a_fragment(admin_client, world):
    r = admin_client.get("/app/partials/overview", HTTP_HX_REQUEST="true")
    assert r.status_code == 200
    assert b"<html" not in r.content and b"Rahim" in r.content


def test_manager_overview_is_department_scoped(client, make_user, world, company):
    manager = make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy])
    login_as(client, manager)
    today = local_today(company)
    add_summary(world.rahim, today, productive_s=100)
    add_summary(world.karim, today, productive_s=500)
    Alert.objects.create(company=company, type="tamper", severity="high", dedupe_key="k", employee=world.karim)
    r = client.get("/app/")
    assert [t.employee.name for t in r.context["tiles"]] == ["Rahim"]
    assert r.context["totals"]["productive_s"] == 100
    assert r.context["alerts"] == []
