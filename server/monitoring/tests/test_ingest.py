import uuid

import pytest
from rest_framework.test import APIClient

from monitoring.models import ActivityEvent, Employee, KeystrokeBlock, ScreenText, Session, WindowsAccount
from monitoring.services import domain_of

pytestmark = pytest.mark.django_db
URL = "/api/agent/events"
SID = "S-1-5-21-1111111111-2222222222-3333333333-1001"


def make_batch(session_id=None, ended_at=None, events=None):
    return {
        "session": {
            "client_session_id": str(session_id or uuid.uuid4()),
            "sid": SID,
            "username": "rahim",
            "domain": "ESTE",
            "started_at": "2026-11-24T03:00:00Z",
            "ended_at": ended_at,
        },
        "events": events
        if events is not None
        else [
            {
                "type": "activity",
                "event_id": str(uuid.uuid4()),
                "start": "2026-11-24T03:00:00Z",
                "end": "2026-11-24T03:00:30Z",
                "app": "chrome.exe",
                "title": "Stock - Google Sheets",
                "url": "https://docs.google.com/spreadsheets/d/abc",
                "idle": False,
            },
            {
                "type": "keystrokes",
                "event_id": str(uuid.uuid4()),
                "start": "2026-11-24T03:00:00Z",
                "end": "2026-11-24T03:00:20Z",
                "app": "chrome.exe",
                "title": "Stock - Google Sheets",
                "url": "https://docs.google.com/spreadsheets/d/abc",
                "text": "paracetamol 500 ",
            },
            {
                "type": "screen_text",
                "event_id": str(uuid.uuid4()),
                "captured_at": "2026-11-24T03:00:10Z",
                "source": "screenshot",
                "ref_id": "",
                "text": "Stock list Paracetamol",
            },
        ],
    }


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://docs.google.com/spreadsheets/d/abc", "docs.google.com"),
        ("HTTPS://Mail.Google.com/", "mail.google.com"),
        ("web.whatsapp.com/", "web.whatsapp.com"),
        ("", ""),
    ],
)
def test_domain_of(url, expected):
    assert domain_of(url) == expected


def test_ingest_creates_rows(agent, company):
    r = agent.post(URL, make_batch())
    assert r.status_code == 200, r.data
    assert r.data["received"] == {"activity": 1, "keystrokes": 1, "screen_text": 1, "tamper": 0}
    wa = WindowsAccount.objects.get(company=company, sid=SID)
    assert (wa.username, wa.domain, wa.employee) == ("rahim", "ESTE", None)
    ev = ActivityEvent.objects.get()
    assert ev.company == company
    assert ev.domain == "docs.google.com"
    assert ev.session.device == agent.device
    assert KeystrokeBlock.objects.get().text == "paracetamol 500 "
    assert ScreenText.objects.get().source == "screenshot"


def test_ingest_is_idempotent(agent):
    batch = make_batch()
    assert agent.post(URL, batch).status_code == 200
    assert agent.post(URL, batch).status_code == 200
    assert ActivityEvent.objects.count() == 1
    assert KeystrokeBlock.objects.count() == 1
    assert ScreenText.objects.count() == 1
    assert Session.objects.count() == 1


def test_ingest_attaches_mapped_employee(agent, company):
    rahim = Employee.objects.create(company=company, name="Rahim")
    WindowsAccount.objects.create(company=company, sid=SID, username="rahim", employee=rahim)
    agent.post(URL, make_batch())
    assert ActivityEvent.objects.get().employee == rahim


def test_ingest_closes_session(agent):
    sid = uuid.uuid4()
    agent.post(URL, make_batch(session_id=sid))
    agent.post(URL, make_batch(session_id=sid, ended_at="2026-11-24T11:00:00Z", events=[]))
    assert Session.objects.get().ended_at is not None


def test_unknown_event_type_rejects_whole_batch(agent):
    batch = make_batch()
    batch["events"].append({"type": "teleport", "event_id": str(uuid.uuid4())})
    r = agent.post(URL, batch)
    assert r.status_code == 400
    assert ActivityEvent.objects.count() == 0


def test_end_before_start_rejected(agent):
    batch = make_batch()
    batch["events"][0]["end"] = "2026-11-24T02:59:00Z"
    assert agent.post(URL, batch).status_code == 400


def test_activity_longer_than_the_maximum_is_rejected(agent, settings):
    assert settings.ARGUS_MAX_ACTIVITY_SECONDS == 900
    batch = make_batch()
    batch["events"][0]["end"] = "2026-11-24T03:15:01Z"
    r = agent.post(URL, batch)
    assert r.status_code == 400 and "end" in str(r.data)
    assert ActivityEvent.objects.count() == 0
    batch["events"][0]["end"] = "2026-11-24T03:15:00Z"
    assert agent.post(URL, batch).status_code in (200, 201)


def test_requires_device_auth(db):
    assert APIClient().post(URL, make_batch(), format="json").status_code == 401


def test_same_sid_in_other_company_stays_separate(agent, company, other_company):
    WindowsAccount.objects.create(company=other_company, sid=SID, username="someone")
    agent.post(URL, make_batch())
    assert WindowsAccount.objects.filter(sid=SID).count() == 2
    assert ActivityEvent.objects.get().company == company


def test_domain_of_malformed_url_returns_blank():
    assert domain_of("http://[oops") == ""
    assert domain_of("[abc/x") == ""


def test_malformed_url_does_not_block_batch(agent):
    batch = make_batch()
    batch["events"][0]["url"] = "http://[oops"
    r = agent.post(URL, batch)
    assert r.status_code == 200, r.data
    assert ActivityEvent.objects.get().domain == ""


def test_non_string_event_type_rejected_cleanly(agent):
    batch = make_batch()
    batch["events"].append({"type": [], "event_id": str(uuid.uuid4())})
    assert agent.post(URL, batch).status_code == 400


def test_session_end_before_start_rejected(agent):
    assert agent.post(URL, make_batch(ended_at="2026-11-24T02:00:00Z", events=[])).status_code == 400


def test_session_reused_by_other_windows_account_rejected(agent):
    sid = uuid.uuid4()
    assert agent.post(URL, make_batch(session_id=sid)).status_code == 200
    other = make_batch(session_id=sid)
    other["session"]["sid"] = "S-1-5-21-9-9-9-2002"
    r = agent.post(URL, other)
    assert r.status_code == 409
    assert ActivityEvent.objects.count() == 1


def test_closed_session_has_exact_end_time(agent):
    sid = uuid.uuid4()
    agent.post(URL, make_batch(session_id=sid, ended_at="2026-11-24T11:00:00Z", events=[]))
    assert Session.objects.get().ended_at.isoformat() == "2026-11-24T11:00:00+00:00"


from devices.models import Device
from monitoring.models import TamperEvent


def tamper_event(kind="helper_killed", **extra):
    from django.utils import timezone

    at = timezone.now().isoformat()  # must stay inside the backlog window
    return {"type": "tamper", "event_id": str(uuid.uuid4()), "at": at, "kind": kind, **extra}


def test_tamper_event_stored(agent):
    r = agent.post(URL, make_batch(events=[tamper_event(details={"pid": 4242})]))
    assert r.status_code == 200, r.data
    assert r.data["received"]["tamper"] == 1
    ev = TamperEvent.objects.get()
    assert ev.kind == "helper_killed" and ev.details == {"pid": 4242}


def test_unknown_tamper_kind_rejected(agent):
    assert agent.post(URL, make_batch(events=[tamper_event(kind="nope")])).status_code == 400


def test_oversized_tamper_details_rejected(agent):
    assert agent.post(URL, make_batch(events=[tamper_event(details={"x": "a" * 5000})])).status_code == 400


def test_health_saved_on_device(agent, device):
    batch = make_batch(events=[])
    batch["health"] = {"cpu": 3.5, "queue_mb": 12}
    assert agent.post(URL, batch).status_code == 200
    device.refresh_from_db()
    assert device.health == {"cpu": 3.5, "queue_mb": 12}


def test_oversized_health_rejected(agent):
    batch = make_batch(events=[])
    batch["health"] = {"x": "a" * 20000}
    assert agent.post(URL, batch).status_code == 400


def test_ingest_queues_alert_evaluation(agent, django_capture_on_commit_callbacks):
    from unittest import mock

    with mock.patch("alerts.tasks.evaluate_ingested.delay") as delay:
        with django_capture_on_commit_callbacks(execute=True):
            assert agent.post(URL, make_batch()).status_code == 200
    (payload,), _ = delay.call_args
    assert set(payload) == {"keystrokes", "screen_text", "tamper"}
    assert len(payload["keystrokes"]) == 1 and len(payload["screen_text"]) == 1 and payload["tamper"] == []


def test_activity_only_batch_queues_nothing(agent, django_capture_on_commit_callbacks):
    from unittest import mock

    batch = make_batch()
    batch["events"] = [e for e in batch["events"] if e["type"] == "activity"]
    with mock.patch("alerts.tasks.evaluate_ingested.delay") as delay:
        with django_capture_on_commit_callbacks(execute=True):
            assert agent.post(URL, batch).status_code == 200
    delay.assert_not_called()


def test_mapping_reattributes_tamper_events(agent_session, company):
    from django.utils import timezone

    from monitoring.models import Employee, TamperEvent
    from monitoring.services import map_windows_account

    ev = TamperEvent.objects.create(
        company=company, session=agent_session, event_id=uuid.uuid4(), at=timezone.now(), kind="other"
    )
    rahim = Employee.objects.create(company=company, name="Rahim")
    map_windows_account(agent_session.windows_account, rahim)
    ev.refresh_from_db()
    assert ev.employee == rahim


def test_tamper_at_too_far_in_future_rejected(agent, settings):
    from datetime import timedelta

    from django.utils import timezone

    at = timezone.now() + timedelta(seconds=settings.ARGUS_AGENT_CLOCK_SKEW_SECONDS + 60)
    r = agent.post(URL, make_batch(events=[tamper_event(at=at.isoformat())]))
    assert r.status_code == 400 and "at" in str(r.data)


def test_tamper_at_older_than_backlog_rejected(agent, settings):
    from datetime import timedelta

    from django.utils import timezone

    at = timezone.now() - timedelta(days=settings.ARGUS_MAX_BACKLOG_DAYS, hours=1)
    assert agent.post(URL, make_batch(events=[tamper_event(at=at.isoformat())])).status_code == 400
    ok = timezone.now() - timedelta(days=settings.ARGUS_MAX_BACKLOG_DAYS - 1)
    assert agent.post(URL, make_batch(events=[tamper_event(at=ok.isoformat())])).status_code == 200
