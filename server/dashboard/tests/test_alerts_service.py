from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone

from alerts.models import Alert, AlertRule
from dashboard.services.alerts import AlertFilters, acknowledge, alert_facts, parse_alert_filters
from dashboard.tests.helpers import add_alert

T = AlertRule.Type


@pytest.mark.parametrize(
    "type_,details,expected",
    [
        (T.KEYWORD_SCREEN, {"keywords": ["salary", "bonus"], "snippet": "…salary…"},
         [("Keywords", "salary, bonus"), ("Text", "…salary…")]),
        (T.KEYWORD_KEYS, {"keywords": ["x"], "snippet": "x", "app": "a.exe", "title": "T", "url": ""},
         [("Keywords", "x"), ("Text", "x"), ("App", "a.exe"), ("Window", "T")]),
        (T.TAMPER, {"kind": "uninstall_attempt", "info": {}}, [("What happened", "Uninstall attempt")]),
        (T.TAMPER, {"kind": "weird"}, [("What happened", "weird")]),
        (T.DEVICE_OFFLINE, {"hostname": "PC-1", "last_seen": "2026-11-20T03:00:00+00:00", "user_logged_in": True},
         [("Last seen", "2026-11-20 09:00"), ("Someone was signed in", "Yes")]),
        (T.UNPRODUCTIVE_OVER, {"date": "2026-11-20", "unproductive_minutes": 75, "limit_minutes": 60},
         [("Day", "2026-11-20"), ("Unproductive time", "75 min"), ("Limit", "60 min")]),
    ],
)
def test_alert_facts(type_, details, expected):
    with timezone.override(ZoneInfo("Asia/Dhaka")):
        facts = alert_facts(SimpleNamespace(type=type_, details=details))
    assert [(str(label), text) for label, text in facts] == expected


def test_parse_alert_filters_drops_unknown_values():
    assert parse_alert_filters({"type": "tamper", "severity": "high", "ack": "no", "employee": "3"}, {3}) == AlertFilters(
        "tamper", "high", "no", 3
    )
    assert parse_alert_filters({"type": "x", "severity": "x", "ack": "x", "employee": "4"}, {3}) == AlertFilters()


@pytest.mark.django_db
def test_acknowledge_changes_only_open_alerts(world, company_admin):
    done = add_alert(world.rahim, acknowledged_at=timezone.now(), acknowledged_by=company_admin)
    open_alert = add_alert(world.rahim)
    changed = acknowledge(Alert.objects.filter(pk__in=[done.pk, open_alert.pk]), company_admin)
    assert changed == [open_alert.pk]
    open_alert.refresh_from_db()
    assert open_alert.acknowledged_by == company_admin and open_alert.acknowledged_at is not None
    assert acknowledge(Alert.objects.filter(pk=open_alert.pk), company_admin) == []
