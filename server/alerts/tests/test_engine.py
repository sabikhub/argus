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
