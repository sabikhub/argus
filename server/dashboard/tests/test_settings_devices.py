from datetime import timedelta

import pytest
from django.contrib.staticfiles import finders
from django.utils import timezone
from rest_framework.test import APIClient

from audit.models import AuditLog
from dashboard.services.devices import health_summary, token_state
from dashboard.tests.helpers import add_device, add_token
from devices.crypto import sha256_hex
from devices.models import Device, EnrollmentToken

pytestmark = pytest.mark.django_db
DEVICES = "/app/settings/devices"
TOKENS = "/app/settings/tokens"


def test_health_summary_shows_a_few_plain_values():
    health = {"queue_mb": 12, "cpu": 3.5, "helper": True, "drives": {"c": 80}, "version": "x" * 60, "zz": 1}
    assert health_summary(health) == ["cpu: 3.5", "helper: yes", "queue_mb: 12", "version: " + "x" * 40]


def test_health_summary_of_nothing_useful():
    assert health_summary({}) == [] and health_summary(["cpu"]) == [] and health_summary(None) == []


def test_token_states(company):
    now = timezone.now()
    token = add_token(company, days=7, max_uses=2)
    assert token_state(token, now) == "active"
    assert token_state(token, now + timedelta(days=8)) == "expired"
    token.uses = 2
    assert token_state(token, now) == "used_up"
    token.revoked = True
    assert token_state(token, now) == "revoked"


def test_devices_page_lists_pcs_health_and_seats(admin_client, company, other_company):
    add_device(company, "RECEPTION-PC", health={"cpu": 4}, last_seen=timezone.now(), status=Device.Status.ONLINE)
    add_device(company, "OLD-PC", revoked=True)
    add_device(other_company, "FOREIGN-PC")
    html = admin_client.get(DEVICES).content.decode()
    assert "RECEPTION-PC" in html and "OLD-PC" in html and "FOREIGN-PC" not in html
    assert "cpu: 4" in html and "1 of 10 seats in use" in html


def test_revoke_and_restore_are_audited(admin_client, company, company_admin):
    pc = add_device(company, "RECEPTION-PC")
    url = f"{DEVICES}/{pc.pk}/revoke"
    assert admin_client.post(url, {"revoked": "1"}).status_code == 302
    pc.refresh_from_db()
    assert pc.revoked
    assert admin_client.post(url, {"revoked": "0"}).status_code == 302
    pc.refresh_from_db()
    assert not pc.revoked
    rows = list(AuditLog.objects.filter(action=AuditLog.Action.DEVICE_REVOKE).order_by("pk"))
    assert [r.extra for r in rows] == [
        {"hostname": "RECEPTION-PC", "revoked": True}, {"hostname": "RECEPTION-PC", "revoked": False},
    ]
    assert rows[0].user == company_admin and rows[0].target == f"device:{pc.pk}"


def test_restoring_needs_a_free_seat(admin_client, company):
    company.seat_limit = 1
    company.save()
    add_device(company, "PC-1")
    old = add_device(company, "PC-2", revoked=True)
    r = admin_client.post(f"{DEVICES}/{old.pk}/revoke", {"revoked": "0"}, follow=True)
    old.refresh_from_db()
    assert old.revoked and "No seat is free" in r.content.decode()
    assert not AuditLog.objects.filter(action=AuditLog.Action.DEVICE_REVOKE).exists()


def test_a_revoked_pc_is_refused_by_the_agent_api(admin_client, agent, device):
    assert agent.get("/api/agent/config").status_code == 200
    admin_client.post(f"{DEVICES}/{device.pk}/revoke", {"revoked": "1"})
    assert agent.get("/api/agent/config").status_code == 401


def test_a_new_token_is_shown_once(admin_client, company, company_admin):
    r = admin_client.post(TOKENS, {"days": 3, "max_uses": 5})
    assert r.status_code == 200 and "no-store" in r["Cache-Control"]
    raw = r.context["raw"]
    html = r.content.decode()
    assert raw in html and "shown only once" in html
    token = EnrollmentToken.objects.get(company=company)
    assert token.max_uses == 5 and token.token_hash == sha256_hex(raw)
    row = AuditLog.objects.get(action=AuditLog.Action.TOKEN_ISSUE)
    assert row.user == company_admin and row.target == f"enrollment_token:{token.pk}"
    assert row.extra["days"] == 3 and row.extra["max_uses"] == 5 and raw not in str(row.extra)
    assert raw not in admin_client.get(TOKENS).content.decode()


def test_the_issued_token_enrols_a_pc(admin_client, company):
    raw = admin_client.post(TOKENS, {"days": 1, "max_uses": 1}).context["raw"]
    payload = {"token": raw, "hostname": "NEW-PC", "os_version": "Windows 11", "agent_version": "0.1.0"}
    assert APIClient().post("/api/agent/enroll", payload, format="json").status_code == 201


@pytest.mark.parametrize("field,value", [("days", 0), ("days", 31), ("max_uses", 0), ("max_uses", 201)])
def test_token_limits(admin_client, company, field, value):
    r = admin_client.post(TOKENS, {"days": 7, "max_uses": 10, field: value})
    assert r.status_code == 200 and field in r.context["form"].errors
    assert not EnrollmentToken.objects.exists()


def test_token_list_shows_states_and_revoking_is_audited(admin_client, company):
    live = add_token(company)
    used = add_token(company, max_uses=1)
    EnrollmentToken.objects.filter(pk=used.pk).update(uses=1)
    html = admin_client.get(TOKENS).content.decode()
    assert "Active" in html and "Used up" in html
    assert admin_client.post(f"{TOKENS}/{live.pk}/revoke").status_code == 302
    live.refresh_from_db()
    assert live.revoked
    assert AuditLog.objects.get(action=AuditLog.Action.TOKEN_REVOKE).target == f"enrollment_token:{live.pk}"


def test_the_copy_button_script_is_there():
    with open(finders.find("dashboard/argus.js"), encoding="utf-8") as fh:
        js = fh.read()
    assert "[data-copy]" in js and "navigator.clipboard.writeText" in js and "selectAllChildren" in js


def test_restoring_checks_the_seats_under_the_company_row_lock(admin_client, company):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    old = add_device(company, "OLD-PC", revoked=True)
    with CaptureQueriesContext(connection) as queries:
        assert admin_client.post(f"{DEVICES}/{old.pk}/revoke", {"revoked": "0"}).status_code == 302
    sql = [q["sql"] for q in queries.captured_queries]
    lock = next(i for i, q in enumerate(sql) if q.startswith('SELECT') and '"companies_company"' in q and "FOR UPDATE" in q)
    count = next(i for i, q in enumerate(sql) if "COUNT(*)" in q and '"devices_device"' in q)
    assert lock < count
    old.refresh_from_db()
    assert not old.revoked
