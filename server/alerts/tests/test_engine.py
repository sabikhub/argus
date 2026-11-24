import uuid
from datetime import timedelta
from unittest import mock

import pytest
from django.utils import timezone

from alerts import engine
from alerts.models import Alert, AlertRule
from capture.models import Screenshot
from monitoring.models import Employee, KeystrokeBlock, ScreenText, TamperEvent

pytestmark = pytest.mark.django_db
T = AlertRule.Type


@pytest.fixture(autouse=True)
def no_email():
    with mock.patch("alerts.engine._queue_notification") as queued:
        yield queued


def kw_rule(company, rule_type, words, **kw):
    return AlertRule.objects.create(company=company, name="kw", type=rule_type, params={"keywords": words}, **kw)


def screen(session, text, at=None, employee=None):
    return ScreenText.objects.create(
        company=session.company, session=session, employee=employee, event_id=uuid.uuid4(),
        captured_at=at or timezone.now(), source="screenshot", text=text,
    )


def keys(session, text, employee=None):
    now = timezone.now()
    return KeystrokeBlock.objects.create(
        company=session.company, session=session, employee=employee, event_id=uuid.uuid4(),
        start=now, end=now, app="chrome.exe", title="ChatGPT", url="https://chatgpt.com/", text=text,
    )


def test_new_company_gets_default_rules(company):
    types = sorted(AlertRule.objects.filter(company=company).values_list("type", flat=True))
    assert types == ["device_offline", "tamper"]


def test_screen_keyword_creates_one_alert_with_evidence(agent_session, company, no_email, django_capture_on_commit_callbacks):
    rahim = Employee.objects.create(company=company, name="Rahim")
    t = timezone.now()
    shot = Screenshot.objects.create(
        company=company, session=agent_session, taken_at=t, monitor=0, object_key="k", size=1, sha256="0" * 64
    )
    rule = kw_rule(company, T.KEYWORD_SCREEN, ["Salary"], severity="high")
    row = screen(agent_session, "Q4 SALARY sheet for staff", at=t, employee=rahim)

    with django_capture_on_commit_callbacks(execute=True):
        assert engine.evaluate_captured("screen_text", [str(row.event_id)]) == 1
        assert engine.evaluate_captured("screen_text", [str(row.event_id)]) == 0  # deduped
    alert = Alert.objects.get()
    assert (alert.rule, alert.type, alert.severity, alert.employee, alert.device_id) == (
        rule, "keyword_screen", "high", rahim, agent_session.device_id
    )
    assert alert.details["keywords"] == ["Salary"]
    assert "SALARY" in alert.details["snippet"]
    assert alert.evidence_screenshot == shot and alert.occurred_at == t
    no_email.assert_called_once_with(alert.pk)


def test_bangla_keyword_typed(agent_session, company):
    kw_rule(company, T.KEYWORD_KEYS, ["পাসওয়ার্ড"])
    row = keys(agent_session, "আমার পাসওয়ার্ড হলো ...")
    assert engine.evaluate_captured("keystrokes", [str(row.event_id)]) == 1
    assert Alert.objects.get().details["url"] == "https://chatgpt.com/"


def test_keyword_rules_do_not_cross_kinds_companies_or_inactive(agent_session, company, other_company):
    kw_rule(company, T.KEYWORD_KEYS, ["salary"])  # wrong kind for screen text
    kw_rule(company, T.KEYWORD_SCREEN, ["salary"], active=False)
    kw_rule(other_company, T.KEYWORD_SCREEN, ["salary"])
    row = screen(agent_session, "salary")
    assert engine.evaluate_captured("screen_text", [str(row.event_id)]) == 0


def test_no_match_no_alert(agent_session, company):
    kw_rule(company, T.KEYWORD_SCREEN, ["salary"])
    row = screen(agent_session, "nothing to see")
    assert engine.evaluate_captured("screen_text", [str(row.event_id)]) == 0


def test_keyword_with_regex_characters_is_literal(agent_session, company):
    kw_rule(company, T.KEYWORD_SCREEN, ["a.b(c"])
    hit = screen(agent_session, "value a.b(c here")
    miss = screen(agent_session, "value axb(c here")
    assert engine.evaluate_captured("screen_text", [str(hit.event_id), str(miss.event_id)]) == 1


def tamper(session, kind):
    return TamperEvent.objects.create(
        company=session.company, session=session, event_id=uuid.uuid4(), at=timezone.now(), kind=kind
    )


def test_default_tamper_rule_fires_for_any_kind(agent_session):
    ev = tamper(agent_session, "helper_killed")
    assert engine.evaluate_captured("tamper", [str(ev.event_id)]) == 1
    assert Alert.objects.get().details["kind"] == "helper_killed"


def test_tamper_rule_kind_filter(agent_session, company):
    AlertRule.objects.filter(company=company, type=T.TAMPER).update(active=False)
    AlertRule.objects.create(company=company, name="uninstall", type=T.TAMPER, params={"kinds": ["uninstall_attempt"]})
    ev1 = tamper(agent_session, "clock_changed")
    ev2 = tamper(agent_session, "uninstall_attempt")
    assert engine.evaluate_captured("tamper", [str(ev1.event_id), str(ev2.event_id)]) == 1


def test_evaluate_recent_catches_missed_rows(agent_session, company):
    kw_rule(company, T.KEYWORD_SCREEN, ["salary"])
    row = screen(agent_session, "salary")
    ScreenText.objects.filter(pk=row.pk).update(received_at=timezone.now() - timedelta(minutes=5))
    old = screen(agent_session, "salary")
    ScreenText.objects.filter(pk=old.pk).update(received_at=timezone.now() - timedelta(hours=2))
    assert engine.evaluate_recent() == 1


def test_evaluate_ingested_task_runs_each_kind(agent_session, company):
    from alerts.tasks import evaluate_ingested

    kw_rule(company, T.KEYWORD_SCREEN, ["salary"])
    row = screen(agent_session, "salary")
    ev = tamper(agent_session, "helper_killed")
    assert evaluate_ingested({"screen_text": [str(row.event_id)], "tamper": [str(ev.event_id)], "keystrokes": []}) == 2


# Dedupe is per condition (rule, session, 15-minute bucket), not per row: OCR repeats every 30 s.

from datetime import datetime, timezone as dt_tz

from monitoring.models import Session

T0 = datetime(2026, 11, 24, 3, 1, tzinfo=dt_tz.utc)


def second_session(session):
    return Session.objects.create(
        company=session.company, device=session.device, windows_account=session.windows_account,
        client_session_id=uuid.uuid4(), started_at=session.started_at,
    )


def test_bucket_start_floors_to_15_minutes_utc():
    from zoneinfo import ZoneInfo

    dhaka = datetime(2026, 11, 24, 9, 14, 59, 999999, tzinfo=ZoneInfo("Asia/Dhaka"))  # 03:14:59 UTC
    assert engine.bucket_start(dhaka) == datetime(2026, 11, 24, 3, 0, tzinfo=dt_tz.utc)
    assert engine.bucket_start(datetime(2026, 11, 24, 3, 15, tzinfo=dt_tz.utc)) == datetime(2026, 11, 24, 3, 15, tzinfo=dt_tz.utc)


def test_repeated_screen_text_in_one_bucket_gives_one_alert(agent_session, company):
    rule = kw_rule(company, T.KEYWORD_SCREEN, ["salary"])
    a = screen(agent_session, "salary sheet", at=T0)
    b = screen(agent_session, "salary sheet", at=T0 + timedelta(seconds=30))
    assert engine.evaluate_captured("screen_text", [str(a.event_id)]) == 1
    assert engine.evaluate_captured("screen_text", [str(b.event_id)]) == 0
    alert = Alert.objects.get()
    assert alert.dedupe_key == f"keyword_screen:{rule.pk}:{agent_session.pk}:2026-11-24T03:00:00+00:00"
    assert alert.occurred_at == T0


def test_same_keyword_in_one_batch_gives_one_alert(agent_session, company):
    kw_rule(company, T.KEYWORD_SCREEN, ["salary"])
    rows = [screen(agent_session, "salary", at=T0 + timedelta(seconds=30 * i)) for i in range(5)]
    assert engine.evaluate_captured("screen_text", [str(r.event_id) for r in rows]) == 1


def test_screen_text_16_minutes_apart_gives_two_alerts(agent_session, company):
    kw_rule(company, T.KEYWORD_SCREEN, ["salary"])
    a = screen(agent_session, "salary", at=T0)
    b = screen(agent_session, "salary", at=T0 + timedelta(minutes=16))
    assert engine.evaluate_captured("screen_text", [str(a.event_id), str(b.event_id)]) == 2


def test_other_session_gets_its_own_alert(agent_session, company):
    kw_rule(company, T.KEYWORD_SCREEN, ["salary"])
    a = screen(agent_session, "salary", at=T0)
    b = screen(second_session(agent_session), "salary", at=T0 + timedelta(seconds=30))
    assert engine.evaluate_captured("screen_text", [str(a.event_id), str(b.event_id)]) == 2


def test_repeated_tamper_kind_in_one_session_gives_one_alert(agent_session, company):
    rule = AlertRule.objects.get(company=company, type=T.TAMPER)
    evs = [tamper(agent_session, "helper_killed") for _ in range(3)]
    TamperEvent.objects.update(at=T0)
    other = tamper(agent_session, "capture_blocked")
    TamperEvent.objects.filter(pk=other.pk).update(at=T0)
    assert engine.evaluate_captured("tamper", [str(e.event_id) for e in evs]) == 1
    assert engine.evaluate_captured("tamper", [str(other.event_id)]) == 1
    assert sorted(Alert.objects.values_list("dedupe_key", flat=True)) == [
        f"tamper:{rule.pk}:{agent_session.pk}:capture_blocked:2026-11-24T03:00:00+00:00",
        f"tamper:{rule.pk}:{agent_session.pk}:helper_killed:2026-11-24T03:00:00+00:00",
    ]


def test_alert_records_session_and_follows_windows_account_remap(agent_session, company):
    from monitoring.services import map_windows_account

    kw_rule(company, T.KEYWORD_SCREEN, ["salary"])
    row = screen(agent_session, "salary", at=T0)
    engine.evaluate_captured("screen_text", [str(row.event_id)])
    alert = Alert.objects.get()
    assert alert.session_id == agent_session.pk and alert.employee is None

    rahim = Employee.objects.create(company=company, name="Rahim")
    map_windows_account(agent_session.windows_account, rahim)
    alert.refresh_from_db()
    assert alert.employee == rahim

    map_windows_account(agent_session.windows_account, None)
    alert.refresh_from_db()
    assert alert.employee is None


def test_remap_leaves_other_accounts_alerts_alone(agent_session, company):
    from monitoring.models import WindowsAccount
    from monitoring.services import map_windows_account

    karim = Employee.objects.create(company=company, name="Karim")
    other_wa = WindowsAccount.objects.create(company=company, sid="S-1-5-21-9", username="karim", employee=karim)
    other = Session.objects.create(
        company=company, device=agent_session.device, windows_account=other_wa,
        client_session_id=uuid.uuid4(), started_at=T0,
    )
    kw_rule(company, T.KEYWORD_SCREEN, ["salary"])
    row = screen(other, "salary", at=T0, employee=karim)
    engine.evaluate_captured("screen_text", [str(row.event_id)])
    map_windows_account(agent_session.windows_account, Employee.objects.create(company=company, name="Rahim"))
    assert Alert.objects.get().employee == karim


# Efficiency and isolation of rule evaluation.


def test_reports_every_matching_keyword_even_when_they_overlap(agent_session, company):
    kw_rule(company, T.KEYWORD_SCREEN, ["salary", "Salary Sheet", "bonus", "absent"])
    row = screen(agent_session, "the SALARY SHEET and the bonus list", at=T0)
    engine.evaluate_captured("screen_text", [str(row.event_id)])
    details = Alert.objects.get().details
    assert details["keywords"] == ["salary", "Salary Sheet", "bonus"]
    assert details["snippet"].startswith("the SALARY")


def test_keyword_matcher_built_once_per_rule_per_call(agent_session, company):
    kw_rule(company, T.KEYWORD_SCREEN, ["salary"])
    kw_rule(company, T.KEYWORD_SCREEN, ["bonus"])
    rows = [screen(agent_session, f"row {i}", at=T0) for i in range(4)]
    with mock.patch("alerts.engine._keyword_matcher", wraps=engine._keyword_matcher) as build:
        engine.evaluate_captured("screen_text", [str(r.event_id) for r in rows])
    assert build.call_count == 2


def test_known_conditions_skip_evidence_lookup_and_create(agent_session, company):
    kw_rule(company, T.KEYWORD_SCREEN, ["salary"])
    rows = [screen(agent_session, "salary", at=T0 + timedelta(seconds=30 * i)) for i in range(4)]
    ids = [str(r.event_id) for r in rows]
    with mock.patch("alerts.engine.nearest_screenshot", return_value=None) as lookup, mock.patch(
        "alerts.engine.create_alert", wraps=engine.create_alert
    ) as create:
        assert engine.evaluate_captured("screen_text", ids) == 1
        assert (lookup.call_count, create.call_count) == (1, 1)
        assert engine.evaluate_captured("screen_text", ids) == 0
        assert (lookup.call_count, create.call_count) == (1, 1)


def test_rows_fetched_only_for_companies_with_matching_rules(agent_session, company, other_company):
    from devices.models import Device
    from monitoring.models import WindowsAccount

    kw_rule(company, T.KEYWORD_SCREEN, ["salary"])
    dev = Device.objects.create(company=other_company, hostname="X", os_version="w", agent_version="0")
    wa = WindowsAccount.objects.create(company=other_company, sid="S-1-9", username="x")
    other = Session.objects.create(
        company=other_company, device=dev, windows_account=wa, client_session_id=uuid.uuid4(), started_at=T0
    )
    mine, theirs = screen(agent_session, "salary", at=T0), screen(other, "salary", at=T0)
    ScreenText.objects.update(received_at=timezone.now() - timedelta(minutes=5))
    seen = {}

    def spy(kind, rows):
        rows = list(rows)
        seen[kind] = rows
        return real(kind, rows)

    real = engine._evaluate_rows
    with mock.patch("alerts.engine._evaluate_rows", side_effect=spy):
        engine.evaluate_recent()
    assert [r.pk for r in seen["screen_text"]] == [mine.pk]
    assert "tsv" in seen["screen_text"][0].get_deferred_fields()
    assert theirs.pk not in [r.pk for r in seen["screen_text"]]


def test_corrupted_rule_does_not_stop_other_rules(agent_session, company, caplog):
    broken = kw_rule(company, T.KEYWORD_SCREEN, ["salary"])
    AlertRule.objects.filter(pk=broken.pk).update(params={})
    good = kw_rule(company, T.KEYWORD_SCREEN, ["salary"])
    row = screen(agent_session, "salary", at=T0)
    assert engine.evaluate_captured("screen_text", [str(row.event_id)]) == 1
    assert Alert.objects.get().rule == good
    assert f"rule {broken.pk}" in caplog.text
