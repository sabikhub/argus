from datetime import date, timedelta

import pytest
from django.utils import timezone

from audit.models import AuditLog
from dashboard.services.audit_log import parse_audit_filters
from dashboard.services.days import local_today
from dashboard.templatetags.argus_tags import json_text
from dashboard.tests.helpers import local, make_staff

pytestmark = pytest.mark.django_db
AUDIT = "/app/settings/audit"


def log(company, action=AuditLog.Action.SEARCH, user=None, at=None, target="t", **extra):
    return AuditLog.objects.create(
        company=company, user=user, action=action, target=target, at=at or timezone.now(), extra=extra
    )


def test_filters_from_the_query_string(company):
    now = local(date(2026, 11, 24), 12)
    params = {"action": "search", "user": "7", "from": "2026-11-20", "to": "2026-11-10"}
    f = parse_audit_filters(params, {7}, company, now=now)
    assert (f.action, f.user_id, f.start, f.end) == ("search", 7, date(2026, 11, 10), date(2026, 11, 20))
    f = parse_audit_filters({"action": "drop_table", "user": "8", "from": "2030-01-01", "to": "x"}, {7}, company, now=now)
    assert (f.action, f.user_id, f.start, f.end) == ("", None, None, None)


def test_the_log_shows_only_this_company(admin_client, world, other_company):
    log(world.company, q="own-row")
    log(other_company, q="foreign-row")
    html = admin_client.get(AUDIT).content.decode()
    assert "own-row" in html and "foreign-row" not in html


def test_filtering_by_action_user_and_dates(admin_client, world, company_admin):
    today = local_today(world.company)
    mina = make_staff(world.company, email="mina@este.test")
    log(world.company, AuditLog.Action.SEARCH, mina, at=local(today, 0, 30), q="mina-search")
    log(world.company, AuditLog.Action.LOGIN, mina, at=local(today, 1), q="mina-login")
    log(world.company, AuditLog.Action.SEARCH, company_admin, at=local(today - timedelta(days=2), 10), q="old-admin-search")
    html = admin_client.get(f"{AUDIT}?action=search&user={mina.pk}").content.decode()
    assert "mina-search" in html and "mina-login" not in html and "old-admin-search" not in html
    html = admin_client.get(f"{AUDIT}?from={today:%Y-%m-%d}&to={today:%Y-%m-%d}").content.decode()
    assert "mina-search" in html and "mina-login" in html and "old-admin-search" not in html


def test_fifty_per_page(admin_client, world):
    for i in range(51):
        log(world.company, q=f"row-{i:02d}")
    first = admin_client.get(AUDIT).content.decode()
    second = admin_client.get(f"{AUDIT}?page=2").content.decode()
    assert first.count('data-label="When"') == 50 and second.count('data-label="When"') == 1
    assert "Page 1 of 2" in first


def test_csv_export_escapes_cells_and_is_audited(admin_client, world, company_admin):
    log(world.company, AuditLog.Action.SEARCH, company_admin, target="=1+2", q="salary")
    r = admin_client.get(f"{AUDIT}/export.csv?action=search")
    lines = b"".join(r.streaming_content).decode("utf-8-sig").splitlines()
    assert lines[0] == '"Time","User","Action","Action code","Target","IP address","Details"'
    assert len(lines) == 2
    assert '"admin@este.test","Searched captured text","search","\'=1+2",' in lines[1]
    export = AuditLog.objects.get(action=AuditLog.Action.REPORT_EXPORT)
    assert export.user == company_admin and export.target == "report:audit"
    assert export.extra == {"format": "csv", "rows": 1, "filters": {"action": "search", "user": "", "from": "", "to": ""}}


def test_json_text_is_compact_sorted_and_keeps_bangla():
    assert json_text({"b": 1, "a": "রহিম"}) == '{"a": "রহিম", "b": 1}'
