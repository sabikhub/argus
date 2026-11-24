from datetime import date, timedelta

import pytest
from django.utils import timezone

from accounts.models import Role
from alerts.models import Alert, AlertRule, Severity
from audit.models import AuditLog
from dashboard.tests.helpers import add_alert, add_shot, add_video, local, login_as

pytestmark = pytest.mark.django_db
PAST = date(2026, 11, 20)
T = AlertRule.Type


@pytest.fixture
def manager(make_user, company, world):
    return make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy])


def pks(client, query=""):
    return [a.pk for a in client.get(f"/app/alerts{query}").context["page"]]


def test_list_is_newest_first_and_paginated_at_50(admin_client, world):
    now = timezone.now()
    alerts = [add_alert(world.rahim, created_at=now - timedelta(minutes=i)) for i in range(51)]
    r = admin_client.get("/app/alerts")
    assert [a.pk for a in r.context["page"]] == [a.pk for a in alerts[:50]]
    assert r.context["page"].paginator.num_pages == 2
    assert 'href="?page=2" rel="next"' in r.content.decode()
    assert pks(admin_client, "?page=2") == [alerts[50].pk]


def test_filters_narrow_the_list(admin_client, company_admin, world):
    high = add_alert(world.rahim, type=T.TAMPER, severity=Severity.HIGH)
    low = add_alert(world.rahim, type=T.KEYWORD_KEYS, severity=Severity.LOW)
    done = add_alert(world.karim, type=T.TAMPER, acknowledged_at=timezone.now(), acknowledged_by=company_admin)
    assert set(pks(admin_client, "?type=tamper")) == {high.pk, done.pk}
    assert set(pks(admin_client, "?severity=low")) == {low.pk}
    assert set(pks(admin_client, "?ack=no")) == {high.pk, low.pk}
    assert set(pks(admin_client, "?ack=yes")) == {done.pk}
    assert set(pks(admin_client, f"?employee={world.karim.pk}")) == {done.pk}
    assert set(pks(admin_client, "?type=bogus&severity=bogus&ack=maybe&employee=abc")) == {high.pk, low.pk, done.pk}


def test_a_foreign_employee_filter_is_ignored(admin_client, world):
    own = add_alert(world.rahim)
    add_alert(world.outsider)
    assert pks(admin_client, f"?employee={world.outsider.pk}") == [own.pk]


def test_managers_see_their_departments_and_no_unmapped_alerts(client, manager, world, company):
    own = add_alert(world.rahim)
    add_alert(world.karim)
    add_alert(company=company, type=T.DEVICE_OFFLINE)  # PC offline with nobody signed in: no employee
    login_as(client, manager)
    assert pks(client) == [own.pk]


def test_admins_see_unmapped_alerts(admin_client, world, company):
    unmapped = add_alert(
        company=company, type=T.DEVICE_OFFLINE, device=world.karim.device,
        details={"hostname": "Karim-PC", "last_seen": "2026-11-20T03:00:00+00:00", "user_logged_in": False},
    )
    assert f'href="/app/alerts/{unmapped.pk}"' in admin_client.get("/app/alerts").content.decode()
    html = admin_client.get(f"/app/alerts/{unmapped.pk}").content.decode()
    assert "Unmapped user" in html and "Karim-PC" in html and "2026-11-20 09:00" in html


def test_detail_shows_facts_evidence_and_the_recording_link(admin_client, world):
    shot = add_shot(world.rahim, local(PAST, 9, 3))
    video = add_video(world.rahim, local(PAST, 9))
    alert = add_alert(
        world.rahim, type=T.KEYWORD_KEYS, occurred_at=local(PAST, 9, 2), evidence_screenshot=shot,
        details={"keywords": ["salary"], "snippet": "<b>salary</b> sheet", "app": "excel.exe", "title": "Pay.xlsx", "url": ""},
    )
    html = admin_client.get(f"/app/alerts/{alert.pk}").content.decode()
    assert "Keyword typed" in html and "excel.exe" in html and "Pay.xlsx" in html
    assert "&lt;b&gt;salary&lt;/b&gt; sheet" in html
    assert f'href="/app/media/screenshot/{shot.pk}?open=1" data-lightbox' in html
    assert f'src="/app/media/screenshot/{shot.pk}?size=thumb"' in html
    assert f'href="/app/employees/{world.rahim.pk}/recordings?segment={video.pk}&amp;t=120"' in html
    assert "20 Nov 2026, 09:02" in html
    assert f'hx-post="/app/alerts/{alert.pk}/ack"' in html


def test_no_recording_link_without_a_session(admin_client, world):
    alert = add_alert(
        world.rahim, type=T.UNPRODUCTIVE_OVER, session=None,
        details={"date": "2026-11-20", "unproductive_minutes": 75, "limit_minutes": 60},
    )
    html = admin_client.get(f"/app/alerts/{alert.pk}").content.decode()
    assert "Watch the recording" not in html and "75 min" in html and "60 min" in html


def test_acknowledge_sets_who_and_when_and_audits_once(admin_client, company_admin, world):
    alert = add_alert(world.rahim)
    r = admin_client.post(f"/app/alerts/{alert.pk}/ack")
    assert r.status_code == 302 and r.url == f"/app/alerts/{alert.pk}"
    alert.refresh_from_db()
    assert alert.acknowledged_by == company_admin and alert.acknowledged_at is not None
    admin_client.post(f"/app/alerts/{alert.pk}/ack")
    row = AuditLog.objects.get(action=AuditLog.Action.ALERT_ACK)
    assert row.user == company_admin and row.company == world.company and row.target == f"alert:{alert.pk}"


def test_htmx_acknowledge_returns_only_the_status_fragment(admin_client, world):
    alert = add_alert(world.rahim)
    r = admin_client.post(f"/app/alerts/{alert.pk}/ack", HTTP_HX_REQUEST="true")
    html = r.content.decode()
    assert r.status_code == 200 and "Acknowledged by admin@este.test" in html and "<html" not in html


def test_acknowledge_is_post_only(admin_client, world):
    assert admin_client.get(f"/app/alerts/{add_alert(world.rahim).pk}/ack").status_code == 405


def test_a_manager_acknowledges_in_scope_and_gets_404_outside(client, manager, world):
    own, other, foreign = add_alert(world.rahim), add_alert(world.karim), add_alert(world.outsider)
    login_as(client, manager)
    assert client.post(f"/app/alerts/{own.pk}/ack").status_code == 302
    assert client.post(f"/app/alerts/{other.pk}/ack").status_code == 404
    assert client.post(f"/app/alerts/{foreign.pk}/ack").status_code == 404
    assert Alert.objects.get(pk=own.pk).acknowledged_by == manager
    assert not Alert.objects.filter(pk__in=[other.pk, foreign.pk], acknowledged_at__isnull=False).exists()
    assert AuditLog.objects.filter(action=AuditLog.Action.ALERT_ACK).count() == 1


def test_bulk_acknowledge_touches_only_alerts_in_scope(client, manager, world):
    a, b = add_alert(world.rahim), add_alert(world.rahim)
    karim, foreign = add_alert(world.karim), add_alert(world.outsider)
    login_as(client, manager)
    r = client.post("/app/alerts/ack", {"ids": [a.pk, b.pk, karim.pk, foreign.pk, "x"], "query": "ack=no&page=1"})
    assert r.status_code == 302 and r.url == "/app/alerts?ack=no&page=1"
    assert set(Alert.objects.filter(acknowledged_at__isnull=False).values_list("pk", flat=True)) == {a.pk, b.pk}
    targets = set(AuditLog.objects.filter(action=AuditLog.Action.ALERT_ACK).values_list("target", flat=True))
    assert targets == {f"alert:{a.pk}", f"alert:{b.pk}"}


def test_bulk_acknowledge_skips_alerts_already_acknowledged(admin_client, company_admin, world):
    done = add_alert(world.rahim, acknowledged_at=timezone.now(), acknowledged_by=company_admin)
    assert admin_client.post("/app/alerts/ack", {"ids": [done.pk]}).url == "/app/alerts"
    assert not AuditLog.objects.filter(action=AuditLog.Action.ALERT_ACK).exists()


def test_sidebar_counts_open_alerts_in_scope(admin_client, client, manager, company_admin, world):
    add_alert(world.rahim)
    add_alert(world.karim)
    add_alert(world.outsider)
    add_alert(world.rahim, acknowledged_at=timezone.now(), acknowledged_by=company_admin)
    badge = '<span class="count">{}<span class="visually-hidden"> unacknowledged</span></span>'
    assert badge.format(2) in admin_client.get("/app/").content.decode()
    login_as(client, manager)
    assert badge.format(1) in client.get("/app/employees").content.decode()


def test_sidebar_has_alerts_without_a_count_when_nothing_is_open(admin_client, world):
    html = admin_client.get("/app/").content.decode()
    assert '<a href="/app/alerts">Alerts<span id="nav-open-alerts" class="count-slot"></span></a>' in html
    assert 'class="count"' not in html


def test_overview_alerts_link_to_their_detail(admin_client, world):
    alert = add_alert(world.rahim)
    html = admin_client.get("/app/").content.decode()
    assert f'<a class="cell-link" href="/app/alerts/{alert.pk}">Agent tampering</a>' in html


@pytest.mark.parametrize("alert_type", [T.KEYWORD_KEYS, T.KEYWORD_SCREEN])
def test_opening_an_alert_with_captured_text_is_audited(admin_client, company_admin, world, alert_type):
    alert = add_alert(world.rahim, type=alert_type, details={"keywords": ["salary"], "snippet": "my salary is"})
    assert admin_client.get(f"/app/alerts/{alert.pk}").status_code == 200
    row = AuditLog.objects.get(action=AuditLog.Action.ALERT_VIEW)
    assert row.user == company_admin and row.company == world.company and row.target == f"alert:{alert.pk}"
    assert row.get_action_display() == "Viewed an alert with captured text"


@pytest.mark.parametrize("alert_type", [T.TAMPER, T.DEVICE_OFFLINE, T.UNPRODUCTIVE_OVER])
def test_opening_other_alerts_is_not_audited(admin_client, world, alert_type):
    alert = add_alert(world.rahim, type=alert_type)
    assert admin_client.get(f"/app/alerts/{alert.pk}").status_code == 200
    assert not AuditLog.objects.exists()


def test_a_foreign_alert_with_captured_text_is_404_and_not_audited(admin_client, world):
    alert = add_alert(world.outsider, type=T.KEYWORD_KEYS, details={"snippet": "secret"})
    assert admin_client.get(f"/app/alerts/{alert.pk}").status_code == 404
    assert not AuditLog.objects.exists()


@pytest.mark.parametrize("bad", ["²", "١٢", "0", "-3", " ", "", "1e3", "9" * 30])
def test_bulk_acknowledge_ignores_ids_that_are_not_positive_integers(admin_client, world, bad):
    alert = add_alert(world.rahim)
    r = admin_client.post("/app/alerts/ack", {"ids": [bad, alert.pk]})
    assert r.status_code == 302
    assert Alert.objects.get(pk=alert.pk).acknowledged_at is not None


BADGE = '<span class="count">{}<span class="visually-hidden"> unacknowledged</span></span>'


def test_htmx_acknowledge_also_refreshes_the_sidebar_count(admin_client, world):
    first, _ = add_alert(world.rahim), add_alert(world.rahim)
    html = admin_client.post(f"/app/alerts/{first.pk}/ack", HTTP_HX_REQUEST="true").content.decode()
    assert f'<span id="nav-open-alerts" class="count-slot" hx-swap-oob="true"> {BADGE.format(1)}</span>' in html
    last = Alert.objects.filter(acknowledged_at__isnull=True).get()
    html = admin_client.post(f"/app/alerts/{last.pk}/ack", HTTP_HX_REQUEST="true").content.decode()
    assert '<span id="nav-open-alerts" class="count-slot" hx-swap-oob="true"></span>' in html


def test_the_detail_page_has_the_count_slot_without_an_out_of_band_swap(admin_client, world):
    html = admin_client.get(f"/app/alerts/{add_alert(world.rahim).pk}").content.decode()
    assert f'<span id="nav-open-alerts" class="count-slot"> {BADGE.format(1)}</span>' in html
    assert "hx-swap-oob" not in html


def test_bulk_acknowledge_lands_on_a_page_with_the_new_count(admin_client, world):
    a, _, _ = add_alert(world.rahim), add_alert(world.rahim), add_alert(world.rahim)
    r = admin_client.post("/app/alerts/ack", {"ids": [a.pk]}, follow=True)
    assert BADGE.format(2) in r.content.decode()


def test_open_alerts_have_a_partial_index_by_company():
    from django.db import connection

    with connection.cursor() as cursor:
        constraints = connection.introspection.get_constraints(cursor, Alert._meta.db_table)
    assert constraints["alert_open_by_company"]["columns"] == ["company_id"]
    with connection.cursor() as cursor:
        cursor.execute("SELECT indexdef FROM pg_indexes WHERE indexname = 'alert_open_by_company'")
        assert "WHERE (acknowledged_at IS NULL)" in cursor.fetchone()[0]
