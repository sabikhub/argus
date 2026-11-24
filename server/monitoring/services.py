from urllib.parse import urlsplit

from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models.functions import TruncDate

from analytics.dirty import mark_dates, mark_dirty
from capture.models import Screenshot, VideoSegment
from devices.models import Device
from monitoring.models import ActivityEvent, KeystrokeBlock, ScreenText, Session, TamperEvent, WindowsAccount

CAPTURED_MODELS = (ActivityEvent, KeystrokeBlock, ScreenText, TamperEvent, Screenshot, VideoSegment)


class SessionConflict(Exception):
    """The agent reused a client_session_id for a different Windows account."""


def map_windows_account(windows_account, employee):
    """Link a Windows account to an employee (or unlink with None) and re-attribute all its captured rows."""
    if employee is not None and employee.company_id != windows_account.company_id:
        raise ValueError("Employee belongs to a different company.")
    with transaction.atomic():
        # Lock first (same order as ingest_batch) and read the current owner from the database.
        old_employee_id = (
            WindowsAccount.objects.select_for_update().values_list("employee_id", flat=True).get(pk=windows_account.pk)
        )
        windows_account.employee = employee
        windows_account.save(update_fields=["employee"])
        for model in CAPTURED_MODELS:
            model.objects.filter(session__windows_account=windows_account).update(employee=employee)
        from alerts.models import Alert  # local import: alerts imports monitoring

        Alert.objects.filter(session__windows_account=windows_account).update(employee=employee)

        new_employee_id = employee.pk if employee is not None else None
        if old_employee_id != new_employee_id:
            dates = _activity_dates(windows_account)
            for employee_id in (old_employee_id, new_employee_id):
                mark_dates(employee_id, windows_account.company, dates)


def _activity_dates(windows_account):
    """Company-local dates of all activity captured under this Windows account."""
    tz = ZoneInfo(windows_account.company.timezone)
    events = ActivityEvent.objects.filter(session__windows_account=windows_account)
    dates = set()
    for field in ("start", "end"):
        dates.update(events.annotate(d=TruncDate(field, tzinfo=tz)).values_list("d", flat=True).distinct())
    return dates


def domain_of(url: str) -> str:
    if not url:
        return ""
    try:
        parsed = urlsplit(url if "://" in url else f"http://{url}")
        return (parsed.hostname or "").lower()
    except ValueError:  # e.g. unbalanced IPv6 brackets typed into the address bar
        return ""


def ingest_batch(device, session_data, events, health=None):
    """Store one validated agent batch. Duplicate event_ids are ignored, so retries are safe."""
    company_id = device.company_id
    with transaction.atomic():
        wa, created = WindowsAccount.objects.get_or_create(
            company_id=company_id,
            sid=session_data["sid"],
            defaults={"username": session_data["username"], "domain": session_data["domain"]},
        )
        if not created and (wa.username, wa.domain) != (session_data["username"], session_data["domain"]):
            wa.username, wa.domain = session_data["username"], session_data["domain"]
            wa.save(update_fields=["username", "domain"])
        # Lock the account so a concurrent map_windows_account() cannot slip between reading
        # employee_id and inserting rows (it would leave these rows unattributed).
        wa = WindowsAccount.objects.select_for_update().get(pk=wa.pk)

        session, _ = Session.objects.get_or_create(
            device=device,
            client_session_id=session_data["client_session_id"],
            defaults={"company_id": company_id, "windows_account": wa, "started_at": session_data["started_at"]},
        )
        if session.windows_account_id != wa.pk:
            raise SessionConflict(str(session_data["client_session_id"]))
        ended_at = session_data.get("ended_at")
        if ended_at and session.ended_at != ended_at:
            session.ended_at = ended_at
            session.save(update_fields=["ended_at"])

        common = {"company_id": company_id, "session": session, "employee_id": wa.employee_id}
        rows = {"activity": [], "keystrokes": [], "screen_text": [], "tamper": []}
        for kind, data in events:
            if kind == "activity":
                rows[kind].append(ActivityEvent(**common, **data, domain=domain_of(data["url"])))
            elif kind == "keystrokes":
                rows[kind].append(KeystrokeBlock(**common, **data))
            elif kind == "screen_text":
                rows[kind].append(ScreenText(**common, **data))
            else:  # "tamper"
                rows[kind].append(TamperEvent(**common, **data))

        ActivityEvent.objects.bulk_create(rows["activity"], ignore_conflicts=True)
        if wa.employee_id and rows["activity"]:
            # Backlog uploads can land on any past day; rollup_recent only covers today and yesterday.
            mark_dirty(wa.employee_id, device.company, [(e.start, e.end) for e in rows["activity"]])
        KeystrokeBlock.objects.bulk_create(rows["keystrokes"], ignore_conflicts=True)
        ScreenText.objects.bulk_create(rows["screen_text"], ignore_conflicts=True)
        TamperEvent.objects.bulk_create(rows["tamper"], ignore_conflicts=True)
        if health is not None:
            Device.objects.filter(pk=device.pk).update(health=health)

        # Keyword and tamper alerts. Re-sent event_ids are re-evaluated harmlessly (alerts are deduped);
        # if this enqueue fails, alerts.tasks.evaluate_recent picks the rows up.
        to_evaluate = {
            kind: [str(r.event_id) for r in rows[kind]] for kind in ("keystrokes", "screen_text", "tamper")
        }
        if any(to_evaluate.values()):
            transaction.on_commit(lambda: _queue_evaluation(to_evaluate), robust=True)

    return {kind: len(items) for kind, items in rows.items()}


def _queue_evaluation(event_ids_by_kind):
    from alerts.tasks import evaluate_ingested

    evaluate_ingested.delay(event_ids_by_kind)
