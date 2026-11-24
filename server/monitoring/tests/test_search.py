import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from accounts.models import Role, User
from capture.models import Screenshot
from companies.models import Department
from devices.models import Device
from monitoring.models import Employee, KeystrokeBlock, ScreenText, Session, WindowsAccount
from monitoring.search import search, web_query

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin(company):
    return User.objects.create_user("a@este.test", "pw-1234567!", role=Role.COMPANY_ADMIN, company=company)


def add_text(session, text, at=None, employee=None):
    return ScreenText.objects.create(
        company=session.company, session=session, employee=employee, event_id=uuid.uuid4(),
        captured_at=at or timezone.now(), source="screenshot", text=text,
    )


def add_keys(session, text, at=None, employee=None):
    at = at or timezone.now()
    return KeystrokeBlock.objects.create(
        company=session.company, session=session, employee=employee, event_id=uuid.uuid4(),
        start=at, end=at, app="chrome.exe", title="Gmail", text=text,
    )


def test_finds_screen_and_keystroke_hits_newest_first(agent_session, admin):
    t = timezone.now()
    add_text(agent_session, "Monthly salary report", at=t - timedelta(minutes=5))
    add_keys(agent_session, "what is my salary", at=t)
    add_text(agent_session, "unrelated", at=t)
    hits = search(admin, "salary")
    assert [h.kind for h in hits] == ["keys", "screen"]
    assert "«salary»" in hits[0].snippet
    assert hits[0].app == "chrome.exe"


def test_bangla_query(agent_session, admin):
    add_text(agent_session, "প্যারাসিটামল ৫০০ বিক্রি")
    assert len(search(admin, "প্যারাসিটামল")) == 1


def test_empty_or_blank_query_returns_nothing(agent_session, admin):
    add_text(agent_session, "salary")
    assert search(admin, "") == []
    assert search(admin, "   ") == []


def test_kind_employee_and_date_filters(agent_session, admin, company):
    rahim = Employee.objects.create(company=company, name="Rahim")
    t = timezone.now()
    add_text(agent_session, "salary", at=t, employee=rahim)
    add_text(agent_session, "salary", at=t - timedelta(days=3))
    add_keys(agent_session, "salary", at=t, employee=rahim)
    assert len(search(admin, "salary", kinds=("screen",))) == 2
    assert len(search(admin, "salary", employee_id=rahim.pk)) == 2
    assert len(search(admin, "salary", start=t - timedelta(days=1))) == 2
    assert len(search(admin, "salary", end=t - timedelta(days=1))) == 1


def test_other_company_cannot_see_hits(agent_session, other_company):
    add_text(agent_session, "salary")
    outsider = User.objects.create_user("o@other.test", "pw-1234567!", role=Role.COMPANY_ADMIN, company=other_company)
    assert search(outsider, "salary") == []


def test_manager_sees_only_managed_departments(agent_session, company):
    pharmacy = Department.objects.create(company=company, name="Pharmacy")
    sales = Department.objects.create(company=company, name="Sales")
    rahim = Employee.objects.create(company=company, name="Rahim", department=pharmacy)
    karim = Employee.objects.create(company=company, name="Karim", department=sales)
    add_text(agent_session, "salary", employee=rahim)
    add_text(agent_session, "salary", employee=karim)
    mgr = User.objects.create_user("m@este.test", "pw-1234567!", role=Role.MANAGER, company=company)
    mgr.managed_departments.add(pharmacy)
    hits = search(mgr, "salary")
    assert [h.employee_id for h in hits] == [rahim.pk]


def test_hit_carries_nearest_screenshot(agent_session, admin):
    t = timezone.now()
    s = Screenshot.objects.create(
        company=agent_session.company, session=agent_session, taken_at=t, monitor=0,
        object_key="k/1", size=1, sha256="0" * 64,
    )
    add_text(agent_session, "salary", at=t + timedelta(seconds=5))
    assert search(admin, "salary")[0].screenshot_id == s.pk


def test_limit_is_clamped(agent_session, admin):
    for _ in range(5):
        add_text(agent_session, "salary")
    assert len(search(admin, "salary", limit=2)) == 2
    assert len(search(admin, "salary", limit=0)) == 1


def test_search_does_not_load_the_search_vector(agent_session, admin):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    add_text(agent_session, "salary")
    add_keys(agent_session, "salary")
    with CaptureQueriesContext(connection) as ctx:
        assert len(search(admin, "salary")) == 2
    row_queries = [q["sql"] for q in ctx if "@@" in q["sql"]]
    assert len(row_queries) == 2
    for sql in row_queries:
        selected = sql.split(" FROM ")[0]
        assert '."tsv"' not in selected, selected


def test_company_filter_keeps_a_super_admin_in_one_company(agent_session, other_company):
    root = User.objects.create_user("root@nexity.test", "pw-1234567!", role=Role.SUPER_ADMIN)
    device = Device.objects.create(company=other_company, hostname="X-PC", os_version="Windows 11", agent_version="0.1.0")
    account = WindowsAccount.objects.create(company=other_company, sid="S-1-5-21-9-9-9-1001", username="x")
    other = Session.objects.create(
        company=other_company, device=device, windows_account=account, client_session_id=uuid.uuid4(),
        started_at=timezone.now(),
    )
    add_text(agent_session, "salary sheet")
    add_text(other, "salary sheet")
    assert len(search(root, "salary")) == 2
    assert [h.session_id for h in search(root, "salary", company_id=agent_session.company_id)] == [agent_session.pk]


def test_web_query_uses_websearch_syntax(agent_session):
    add_keys(agent_session, "salary sheet for march")
    add_keys(agent_session, "salary of april")
    rows = KeystrokeBlock.objects.filter(tsv=web_query("salary -april"))
    assert [row.text for row in rows] == ["salary sheet for march"]


def test_search_hits_match_the_per_hit_lookups(agent_session, admin):
    from capture.models import VideoSegment
    from capture.queries import nearest_screenshot, video_at

    t = timezone.now().replace(microsecond=0) - timedelta(hours=1)
    for n in range(0, 1800, 45):
        Screenshot.objects.create(
            company=agent_session.company, session=agent_session, taken_at=t + timedelta(seconds=n),
            monitor=n % 2, object_key=f"s/{n}", size=1, sha256="0" * 64,
        )
    for n in range(0, 1500, 300):
        VideoSegment.objects.create(
            company=agent_session.company, session=agent_session, start=t + timedelta(seconds=n),
            end=t + timedelta(seconds=n + 300), monitor=0, object_key=f"v/{n}", size=1, sha256="0" * 64,
        )
    for n in range(-300, 2400, 37):
        add_text(agent_session, "salary", at=t + timedelta(seconds=n))
        add_keys(agent_session, "salary", at=t + timedelta(seconds=n + 11))
    hits = search(admin, "salary", limit=200)
    assert len(hits) > 100
    assert [h.screenshot_id for h in hits] == [nearest_screenshot(h.session_id, h.at) for h in hits]
    assert [(h.video_segment_id, h.video_offset_s) for h in hits] == [video_at(h.session_id, h.at) for h in hits]
    assert any(h.screenshot_id is None for h in hits) and any(h.screenshot_id for h in hits)
    assert any(h.video_segment_id is None for h in hits) and any(h.video_segment_id for h in hits)


def test_search_runs_a_constant_number_of_queries(agent_session, admin, django_assert_max_num_queries):
    t = timezone.now() - timedelta(hours=1)
    for n in range(50):
        add_text(agent_session, "salary", at=t + timedelta(minutes=n))
    with django_assert_max_num_queries(4):
        hits = search(admin, "salary", kinds=("screen",), limit=50)
    assert len(hits) == 50
