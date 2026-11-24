"""Alerts pages: list filters, acknowledging, and what the detail page shows."""
from dataclasses import dataclass
from datetime import datetime

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from alerts.models import AlertRule, Severity
from capture.queries import video_at
from monitoring.models import TamperEvent

PAGE_SIZE = 50
ACK_FILTERS = ("no", "yes")  # not acknowledged / acknowledged; "" is both


@dataclass(frozen=True)
class AlertFilters:
    type: str = ""
    severity: str = ""
    ack: str = ""
    employee_id: int | None = None


def parse_alert_filters(params, employee_ids):
    """Filters from GET params. Unknown values and employees outside `employee_ids` mean "all"."""
    try:
        employee_id = int(params.get("employee"))
    except (TypeError, ValueError):
        employee_id = None
    rule_type, severity, ack = params.get("type", ""), params.get("severity", ""), params.get("ack", "")
    return AlertFilters(
        type=rule_type if rule_type in AlertRule.Type.values else "",
        severity=severity if severity in Severity.values else "",
        ack=ack if ack in ACK_FILTERS else "",
        employee_id=employee_id if employee_id in employee_ids else None,
    )


def filter_alerts(alerts, filters):
    """Already-scoped alerts narrowed by `filters`, newest first."""
    if filters.type:
        alerts = alerts.filter(type=filters.type)
    if filters.severity:
        alerts = alerts.filter(severity=filters.severity)
    if filters.ack == "no":
        alerts = alerts.filter(acknowledged_at__isnull=True)
    elif filters.ack == "yes":
        alerts = alerts.filter(acknowledged_at__isnull=False)
    if filters.employee_id is not None:
        alerts = alerts.filter(employee_id=filters.employee_id)
    return alerts.select_related("employee", "acknowledged_by").order_by("-created_at", "-pk")


def acknowledge(alerts, user, now=None):
    """Acknowledge the open alerts in `alerts` (already scoped) as `user`. Returns the pks that changed,
    so each is audited once; acknowledging again changes nothing. Rows are locked, so two people
    acknowledging at once cannot both count the same alert."""
    now = now or timezone.now()
    with transaction.atomic():
        pending = [a.pk for a in alerts.filter(acknowledged_at__isnull=True).select_for_update(of=("self",)).only("pk")]
        if pending:
            alerts.filter(pk__in=pending).update(acknowledged_by=user, acknowledged_at=now)
    return pending


def recording_for(alert):
    """(segment pk, whole seconds) of the recording at the alert's moment in its Windows session, or None."""
    if alert.session_id is None or alert.employee_id is None:
        return None
    pk, offset = video_at(alert.session_id, alert.occurred_at)
    return None if pk is None else (pk, int(offset))


def _local(value):
    """An ISO timestamp from `details`, shown in the active (company) time zone."""
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return value or ""
    if timezone.is_naive(moment):
        return value
    return timezone.localtime(moment).strftime("%Y-%m-%d %H:%M")


def alert_facts(alert):
    """(label, text) rows for the detail page, from the alert's details. Templates show the text escaped."""
    d = alert.details or {}
    t = AlertRule.Type
    if alert.type in (t.KEYWORD_SCREEN, t.KEYWORD_KEYS):
        facts = [(_("Keywords"), ", ".join(d.get("keywords") or [])), (_("Text"), d.get("snippet", ""))]
        if alert.type == t.KEYWORD_KEYS:
            facts += [(_("App"), d.get("app", "")), (_("Window"), d.get("title", "")), (_("Address"), d.get("url", ""))]
    elif alert.type == t.TAMPER:
        kind = d.get("kind", "")
        facts = [(_("What happened"), TamperEvent.Kind(kind).label if kind in TamperEvent.Kind.values else kind)]
    elif alert.type == t.DEVICE_OFFLINE:
        facts = [
            (_("Last seen"), _local(d.get("last_seen"))),
            (_("Someone was signed in"), _("Yes") if d.get("user_logged_in") else _("No")),
        ]
    elif alert.type == t.UNPRODUCTIVE_OVER:
        facts = [
            (_("Day"), d.get("date", "")),
            (_("Unproductive time"), _("%(n)s min") % {"n": d.get("unproductive_minutes", "?")}),
            (_("Limit"), _("%(n)s min") % {"n": d.get("limit_minutes", "?")}),
        ]
    else:
        facts = []
    return [(label, str(text)) for label, text in facts if text not in ("", None)]
