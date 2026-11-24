"""Turns captured rows and periodic checks into Alert rows. Every path goes through create_alert()."""

import logging
import math
import re
from datetime import datetime, timedelta, timezone as dt_timezone
from itertools import batched

from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import IntegrityError, OperationalError, transaction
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


def _keyword_matcher(keywords):
    """Build text -> (keywords found, snippet around the earliest hit), matching case-insensitively and literally.

    One alternation regex rejects the common no-match case in a single pass. Only on a hit is each keyword
    checked on its own, so overlapping keywords ("salary", "salary sheet") are all reported.
    """
    if not keywords:
        raise ValueError("no keywords")
    escaped = sorted((re.escape(w) for w in keywords), key=len, reverse=True)
    any_word = re.compile("|".join(escaped), re.IGNORECASE)
    each = [(w, re.compile(re.escape(w), re.IGNORECASE)) for w in keywords]

    def hits(text):
        first = any_word.search(text)
        if first is None:
            return [], ""
        found = [w for w, rx in each if rx.search(text)]
        lo, hi = max(0, first.start() - SNIPPET_RADIUS), min(len(text), first.end() + SNIPPET_RADIUS)
        snippet = ("…" if lo else "") + text[lo:hi] + ("…" if hi < len(text) else "")
        return found, snippet

    return hits


def _rule_matcher(kind, rule):
    """Build row -> alert details (or None if the rule does not match). Raises if the rule's params are unusable."""
    if kind == "tamper":
        kinds = set(rule.params["kinds"])

        def match_tamper(row):
            if kinds and row.kind not in kinds:
                return None
            return {"kind": row.kind, "info": row.details}

        return match_tamper

    hits = _keyword_matcher(rule.params["keywords"])

    def match_keywords(row):
        found, snippet = hits(row.text)
        if not found:
            return None
        details = {"keywords": found, "snippet": snippet}
        if kind == "keystrokes":
            details.update(app=row.app, title=row.title, url=row.url)
        return details

    return match_keywords


def _company_rules(cache, kind, rule_type, company_id):
    """[(rule, matcher)] for the company's active rules of this type, built once per evaluation call."""
    if company_id not in cache:
        prepared = []
        for rule in AlertRule.objects.filter(company_id=company_id, type=rule_type, active=True).order_by("pk"):
            try:
                prepared.append((rule, _rule_matcher(kind, rule)))
            except Exception:
                log.exception("%s rule %s has unusable params; skipped", rule_type, rule.pk)
        cache[company_id] = prepared
    return cache[company_id]


def _create_new(kind, candidates):
    """Create alerts for candidate conditions {(company_id, dedupe_key): (rule, row, details)} not yet alerted."""
    time_field = CAPTURED[kind][2]
    keys_by_company = {}
    for company_id, key in candidates:
        keys_by_company.setdefault(company_id, []).append(key)
    existing = set()
    for company_id, keys in keys_by_company.items():
        found = Alert.objects.filter(company_id=company_id, dedupe_key__in=keys).values_list("dedupe_key", flat=True)
        existing.update((company_id, key) for key in found)

    created = 0
    for (company_id, key), (rule, row, details) in candidates.items():
        if (company_id, key) in existing:
            continue
        at = getattr(row, time_field)
        try:
            alert = create_alert(
                rule,
                key,
                occurred_at=at,
                employee_id=row.employee_id,
                device_id=row.session.device_id,
                session_id=row.session_id,
                details=details,
                evidence_screenshot_id=nearest_screenshot(row.session_id, at),  # only for new alerts
            )
        except OperationalError:
            raise  # database trouble: let the task retry the whole batch
        except Exception:
            log.exception("%s rule %s failed to create alert %s", rule.type, rule.pk, key)
            continue
        created += alert is not None
    return created


EVAL_CHUNK = 500


def _evaluate_rows(kind, rows):
    """Match rows against their company's rules and create one alert per new condition. Returns alerts created."""
    rule_type, time_field = CAPTURED[kind][1:]
    rules = {}
    created = 0
    for chunk in batched(rows, EVAL_CHUNK):
        candidates = {}  # (company_id, dedupe_key) -> first matching (rule, row, details) in this chunk
        for row in chunk:
            for rule, match in _company_rules(rules, kind, rule_type, row.company_id):
                try:
                    details = match(row)
                except Exception:
                    log.exception("%s rule %s failed on %s row %s", rule_type, rule.pk, kind, row.pk)
                    continue
                if details is not None:
                    key = _dedupe_key(kind, rule, row, getattr(row, time_field))
                    candidates.setdefault((row.company_id, key), (rule, row, details))
        created += _create_new(kind, candidates)
    return created


def _rows(kind):
    """Rows of `kind` in companies that have an active rule for it, without the (large) search vector."""
    model, rule_type, _ = CAPTURED[kind]
    with_rules = AlertRule.objects.filter(type=rule_type, active=True).values("company_id")
    qs = model.objects.filter(company_id__in=with_rules).select_related("session")
    if kind != "tamper":
        qs = qs.defer("tsv")
    return qs


def evaluate_captured(kind, event_ids):
    """Evaluate rows of `kind` ('screen_text', 'keystrokes', 'tamper') by event_id. Returns alerts created."""
    if not event_ids:
        return 0
    rows = _rows(kind).filter(event_id__in=event_ids).order_by("pk")
    return _evaluate_rows(kind, rows.iterator(chunk_size=EVAL_CHUNK))


def evaluate_recent(now=None):
    """Safety net for lost on-ingest tasks: re-check rows received 2 to 30 minutes ago."""
    now = now or timezone.now()
    created = 0
    for kind in CAPTURED:
        rows = _rows(kind).filter(
            received_at__gte=now - RECENT_LOOKBACK, received_at__lt=now - RECENT_GRACE
        ).order_by("pk")
        created += _evaluate_rows(kind, rows.iterator(chunk_size=EVAL_CHUNK))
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
    for rule in AlertRule.objects.filter(type=AlertRule.Type.DEVICE_OFFLINE, active=True).order_by("pk"):
        try:
            created += _check_offline_rule(rule, now)
        except OperationalError:
            raise
        except Exception:
            log.exception("device_offline rule %s failed", rule.pk)
    return created


def _check_offline_rule(rule, now):
    created = 0
    quiet = Device.objects.filter(
        company_id=rule.company_id,
        revoked=False,
        last_seen__lt=now - timedelta(minutes=rule.params["minutes"]),
        last_seen__gte=now - timedelta(hours=settings.ARGUS_OFFLINE_LOOKBACK_HOURS),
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
    for rule in rules.order_by("pk"):
        try:
            created += _check_unproductive_rule(rule, now)
        except OperationalError:
            raise
        except Exception:
            log.exception("unproductive_over rule %s failed", rule.pk)
    return created


def _check_unproductive_rule(rule, now):
    created = 0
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
