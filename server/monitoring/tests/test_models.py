import uuid
from datetime import timedelta

import pytest
from django.db import IntegrityError
from django.utils import timezone

from monitoring.models import ActivityEvent, Employee, KeystrokeBlock, ScreenText, Session, WindowsAccount
from monitoring.services import map_windows_account

pytestmark = pytest.mark.django_db
SID = "S-1-5-21-1111111111-2222222222-3333333333-1001"


@pytest.fixture
def session(company, device):
    wa = WindowsAccount.objects.create(company=company, sid=SID, username="rahim", domain="ESTE")
    return Session.objects.create(
        company=company, device=device, windows_account=wa, client_session_id=uuid.uuid4(), started_at=timezone.now()
    )


def make_rows(session):
    now = timezone.now()
    common = dict(company=session.company, session=session)
    ActivityEvent.objects.create(
        **common, event_id=uuid.uuid4(), start=now, end=now + timedelta(seconds=5), app="EXCEL.EXE", title="Book1"
    )
    KeystrokeBlock.objects.create(
        **common, event_id=uuid.uuid4(), start=now, end=now, app="EXCEL.EXE", title="Book1", text="hello"
    )
    ScreenText.objects.create(**common, event_id=uuid.uuid4(), captured_at=now, source="screenshot", text="Invoice")


def test_windows_account_sid_unique_per_company(company, other_company):
    WindowsAccount.objects.create(company=company, sid=SID, username="rahim")
    WindowsAccount.objects.create(company=other_company, sid=SID, username="rahim")
    with pytest.raises(IntegrityError):
        WindowsAccount.objects.create(company=company, sid=SID, username="rahim2")


def test_event_id_is_unique(session):
    eid = uuid.uuid4()
    now = timezone.now()
    ActivityEvent.objects.create(company=session.company, session=session, event_id=eid, start=now, end=now, app="a")
    with pytest.raises(IntegrityError):
        ActivityEvent.objects.create(company=session.company, session=session, event_id=eid, start=now, end=now, app="a")


def test_map_windows_account_backfills_existing_rows(session, company):
    make_rows(session)
    rahim = Employee.objects.create(company=company, name="Rahim")
    map_windows_account(session.windows_account, rahim)
    assert session.windows_account.employee == rahim
    assert ActivityEvent.objects.get().employee == rahim
    assert KeystrokeBlock.objects.get().employee == rahim
    assert ScreenText.objects.get().employee == rahim


def test_unmapping_clears_employee(session, company):
    make_rows(session)
    rahim = Employee.objects.create(company=company, name="Rahim")
    map_windows_account(session.windows_account, rahim)
    map_windows_account(session.windows_account, None)
    assert ActivityEvent.objects.get().employee is None


def test_map_rejects_employee_from_other_company(session, other_company):
    outsider = Employee.objects.create(company=other_company, name="Outsider")
    with pytest.raises(ValueError):
        map_windows_account(session.windows_account, outsider)


from django.contrib.postgres.search import SearchQuery


def _query(q):
    return SearchQuery(q, search_type="websearch", config="simple")


@pytest.mark.django_db
def test_screen_text_tsv_matches_bangla_and_english(agent_session):
    now = timezone.now()
    ScreenText.objects.create(
        company=agent_session.company, session=agent_session, event_id=uuid.uuid4(),
        captured_at=now, source="screenshot", text="প্যারাসিটামল ৫০০ বিক্রি Salary sheet",
    )
    assert ScreenText.objects.filter(tsv=_query("প্যারাসিটামল")).count() == 1
    assert ScreenText.objects.filter(tsv=_query("salary")).count() == 1
    assert ScreenText.objects.filter(tsv=_query("SALARY -sheet")).count() == 0
    assert ScreenText.objects.filter(tsv=_query("invoice")).count() == 0


@pytest.mark.django_db
def test_keystroke_tsv_and_received_at(agent_session):
    now = timezone.now()
    row = KeystrokeBlock.objects.create(
        company=agent_session.company, session=agent_session, event_id=uuid.uuid4(),
        start=now, end=now, app="chrome.exe", text="send me the password",
    )
    assert KeystrokeBlock.objects.filter(tsv=_query("password")).count() == 1
    assert row.received_at is not None
