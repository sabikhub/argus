"""Turns captured rows and periodic checks into Alert rows. Every path goes through create_alert()."""

import logging
import math
import re
from datetime import datetime, timedelta, timezone as dt_timezone

from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from alerts.models import Alert, AlertRule
from analytics.models import DailySummary
from capture.queries import nearest_screenshot
from devices.models import Device
from monitoring.models import KeystrokeBlock, ScreenText, Session, TamperEvent

log = logging.getLogger(__name__)

SNIPPET_RADIUS = 80
# Rows received this long ago are left to the on-ingest task; older rows within the lookback are re-checked.
RECENT_GRACE = timedelta(minutes=2)
RECENT_LOOKBACK = timedelta(minutes=30)

# Keyword and tamper alerts dedupe on the condition (rule, session, [tamper kind], 15-minute bucket of the
# capture time), not on the row: OCR repeats the same screen every 30 s and keystroke blocks repeat, so a
# per-row key would flood email. Later matches in a bucket that already has an alert are simply absorbed;
# they are not merged into it (its details, snippet and evidence stay those of the first match).
ALERT_BUCKET = timedelta(minutes=15)


def bucket_start(at):
    """Start of the ALERT_BUCKET-long UTC bucket that contains `at`."""
    size = int(ALERT_BUCKET.total_seconds())
    ts = math.floor(at.timestamp())
    return datetime.fromtimestamp(ts - ts % size, dt_timezone.utc)


def _dedupe_key(kind, rule, row, at):
    bucket = bucket_start(at).isoformat()
    if kind == "tamper":
        return f"tamper:{rule.pk}:{row.session_id}:{row.kind}:{bucket}"
    return f"{rule.type}:{rule.pk}:{row.session_id}:{bucket}"

CAPTURED = {
    # kind: (model, rule type, time field)
    "screen_text": (ScreenText, AlertRule.Type.KEYWORD_SCREEN, "captured_at"),
    "keystrokes": (KeystrokeBlock, AlertRule.Type.KEYWORD_KEYS, "end"),
    "tamper": (TamperEvent, AlertRule.Type.TAMPER, "at"),
}


def _queue_notification(alert_id):
    from alerts.tasks import send_alert_notifications

    send_alert_notifications.delay(alert_id)


def create_alert(
    rule, dedupe_key, *, occurred_at, employee_id=None, device_id=None, session_id=None, details=None,
    evidence_screenshot_id=None,
):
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
                session_id=session_id,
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
                _dedupe_key(kind, rule, row, at),
                occurred_at=at,
                employee_id=row.employee_id,
                device_id=row.session.device_id,
                session_id=row.session_id,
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


def check_offline(now=None):
    """Mark quiet devices offline, then alert per active device_offline rule. Returns alerts created.

    One alert per outage: the dedupe key holds the device's last_seen, which only changes when it reconnects.
    """
    now = now or timezone.now()
    Device.objects.filter(
        status=Device.Status.ONLINE, last_seen__lt=now - timedelta(seconds=settings.ARGUS_DEVICE_OFFLINE_SECONDS)
    ).update(status=Device.Status.OFFLINE)

    created = 0
    lookback = now - timedelta(hours=settings.ARGUS_OFFLINE_LOOKBACK_HOURS)
    for rule in AlertRule.objects.filter(type=AlertRule.Type.DEVICE_OFFLINE, active=True):
        quiet = Device.objects.filter(
            company_id=rule.company_id,
            revoked=False,
            last_seen__lt=now - timedelta(minutes=rule.params["minutes"]),
            last_seen__gte=lookback,
        )
        for device in quiet:
            latest = (
                Session.objects.filter(device=device)
                .select_related("windows_account")
                .order_by("-started_at", "-pk")
                .first()
            )
            in_use = latest is not None and latest.ended_at is None
            if rule.params["only_open_session"] and not in_use:
                continue  # normal shutdown or logoff: the agent closed the session
            alert = create_alert(
                rule,
                f"device_offline:{rule.pk}:{device.pk}:{device.last_seen.isoformat()}",
                occurred_at=device.last_seen,
                employee_id=latest.windows_account.employee_id if in_use else None,
                device_id=device.pk,
                session_id=latest.pk if in_use else None,
                details={
                    "hostname": device.hostname,
                    "last_seen": device.last_seen.isoformat(),
                    "user_logged_in": in_use,
                },
            )
            created += alert is not None
    return created


def check_unproductive(now=None):
    """Alert once per employee per company-local day when today's unproductive time passes the rule's limit."""
    now = now or timezone.now()
    created = 0
    rules = AlertRule.objects.filter(type=AlertRule.Type.UNPRODUCTIVE_OVER, active=True).select_related("company")
    for rule in rules:
        today = now.astimezone(ZoneInfo(rule.company.timezone)).date()
        limit_s = rule.params["minutes"] * 60
        over = DailySummary.objects.filter(company_id=rule.company_id, date=today, unproductive_s__gt=limit_s)
        for s in over:
            alert = create_alert(
                rule,
                f"unproductive_over:{rule.pk}:{s.employee_id}:{today.isoformat()}",
                occurred_at=now,
                employee_id=s.employee_id,
                details={
                    "date": today.isoformat(),
                    "unproductive_minutes": s.unproductive_s // 60,
                    "limit_minutes": rule.params["minutes"],
                },
            )
            created += alert is not None
    return created
