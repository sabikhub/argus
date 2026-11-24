"""Turns captured rows and periodic checks into Alert rows. Every path goes through create_alert()."""

import logging
import re
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from alerts.models import Alert, AlertRule
from capture.queries import nearest_screenshot
from monitoring.models import KeystrokeBlock, ScreenText, TamperEvent

log = logging.getLogger(__name__)

SNIPPET_RADIUS = 80
# Rows received this long ago are left to the on-ingest task; older rows within the lookback are re-checked.
RECENT_GRACE = timedelta(minutes=2)
RECENT_LOOKBACK = timedelta(minutes=30)

CAPTURED = {
    # kind: (model, rule type, time field)
    "screen_text": (ScreenText, AlertRule.Type.KEYWORD_SCREEN, "captured_at"),
    "keystrokes": (KeystrokeBlock, AlertRule.Type.KEYWORD_KEYS, "end"),
    "tamper": (TamperEvent, AlertRule.Type.TAMPER, "at"),
}


def _queue_notification(alert_id):
    from alerts.tasks import send_alert_notifications

    send_alert_notifications.delay(alert_id)


def create_alert(rule, dedupe_key, *, occurred_at, employee_id=None, device_id=None, details=None, evidence_screenshot_id=None):
    """Create the alert unless one with this dedupe_key exists. Returns the new Alert or None."""
    try:
        with transaction.atomic():
            alert = Alert.objects.create(
                company_id=rule.company_id,
                rule=rule,
                type=rule.type,
                severity=rule.severity,
                employee_id=employee_id,
                device_id=device_id,
                occurred_at=occurred_at,
                details=details or {},
                evidence_screenshot_id=evidence_screenshot_id,
                dedupe_key=dedupe_key,
            )
    except IntegrityError:
        if Alert.objects.filter(company_id=rule.company_id, dedupe_key=dedupe_key).exists():
            return None
        raise
    # A failed enqueue is retried by alerts.tasks.sweep_unsent_notifications.
    transaction.on_commit(lambda: _queue_notification(alert.pk), robust=True)
    return alert


def _keyword_hits(keywords, text):
    """Keywords found in text, case-insensitively and literally, with a snippet around the first hit."""
    found, first = [], None
    for word in keywords:
        m = re.search(re.escape(word), text, re.IGNORECASE)
        if m:
            found.append(word)
            first = first or m
    if not found:
        return [], ""
    lo, hi = max(0, first.start() - SNIPPET_RADIUS), min(len(text), first.end() + SNIPPET_RADIUS)
    snippet = ("…" if lo else "") + text[lo:hi] + ("…" if hi < len(text) else "")
    return found, snippet


def _details(kind, row, rule):
    """The alert details for this row and rule, or None if the rule does not match."""
    if kind == "tamper":
        if rule.params["kinds"] and row.kind not in rule.params["kinds"]:
            return None
        return {"kind": row.kind, "info": row.details}
    found, snippet = _keyword_hits(rule.params["keywords"], row.text)
    if not found:
        return None
    details = {"keywords": found, "snippet": snippet}
    if kind == "keystrokes":
        details.update(app=row.app, title=row.title, url=row.url)
    return details


def _evaluate_rows(kind, rows):
    model, rule_type, time_field = CAPTURED[kind]
    rules_by_company = {}
    created = 0
    for row in rows:
        rules = rules_by_company.get(row.company_id)
        if rules is None:
            rules = list(AlertRule.objects.filter(company_id=row.company_id, type=rule_type, active=True))
            rules_by_company[row.company_id] = rules
        for rule in rules:
            details = _details(kind, row, rule)
            if details is None:
                continue
            at = getattr(row, time_field)
            alert = create_alert(
                rule,
                f"{rule.type}:{rule.pk}:{row.event_id}",
                occurred_at=at,
                employee_id=row.employee_id,
                device_id=row.session.device_id,
                details=details,
                evidence_screenshot_id=nearest_screenshot(row.session_id, at),
            )
            created += alert is not None
    return created


def evaluate_captured(kind, event_ids):
    """Evaluate rows of `kind` ('screen_text', 'keystrokes', 'tamper') by event_id. Returns alerts created."""
    model = CAPTURED[kind][0]
    if not event_ids:
        return 0
    rows = model.objects.filter(event_id__in=event_ids).select_related("session").order_by("pk")
    return _evaluate_rows(kind, rows.iterator(chunk_size=500))


def evaluate_recent(now=None):
    """Safety net for lost on-ingest tasks: re-check rows received 2 to 30 minutes ago."""
    now = now or timezone.now()
    created = 0
    for kind, (model, _, _) in CAPTURED.items():
        rows = model.objects.filter(
            received_at__gte=now - RECENT_LOOKBACK, received_at__lt=now - RECENT_GRACE
        ).select_related("session").order_by("pk")
        created += _evaluate_rows(kind, rows.iterator(chunk_size=500))
    return created
