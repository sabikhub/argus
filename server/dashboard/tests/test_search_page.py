from datetime import date, timedelta

import pytest

from accounts.models import Role
from audit.models import AuditLog
from dashboard.scoping import SESSION_COMPANY_KEY
from dashboard.services.search import SearchForm, parse_search
from dashboard.templatetags.argus_tags import snippet
from dashboard.tests.helpers import add_keys, add_shot, add_text, add_video, local, login_as

pytestmark = pytest.mark.django_db
PAST = date(2026, 11, 20)
TODAY = date(2026, 11, 24)


def test_snippet_escapes_first_and_then_marks_matches():
    assert snippet("<img src=x onerror=alert(1)> «salary»") == "&lt;img src=x onerror=alert(1)&gt; <mark>salary</mark>"
    assert snippet("«<b>»") == "<mark>&lt;b&gt;</mark>"
    assert snippet("a « b") == "a « b"
    assert snippet(None) == ""


def test_parse_search_ignores_bad_and_out_of_scope_values():
    form = parse_search({"q": "  x  ", "kind": "nope", "employee": "7", "from": "garbage", "to": "2999-01-01"}, {1, 2}, TODAY)
    assert form == SearchForm("x", "", None, None, None)
    form = parse_search({"q": "x", "employee": "2", "from": "2026-11-20", "to": "2026-11-10"}, {1, 2}, TODAY)
    assert (form.employee_id, form.date_from, form.date_to) == (2, date(2026, 11, 10), date(2026, 11, 20))


def test_search_shows_both_kinds_with_thumbnail_video_link_and_local_time(admin_client, company_admin, world):
    shot = add_shot(world.rahim, local(PAST, 9, 1))
    video = add_video(world.rahim, local(PAST, 9))
    add_keys(world.rahim, local(PAST, 9, 2), "the salary sheet", app="excel.exe", title="Payroll.xlsx")
    add_text(world.karim, local(PAST, 10), "salary on screen")
    r = admin_client.get("/app/search?q=salary")
    assert r.status_code == 200
    assert [(x.hit.kind, x.employee_name) for x in r.context["results"]] == [("screen", "Karim"), ("keys", "Rahim")]
    html = r.content.decode()
    assert "<mark>salary</mark>" in html
    assert "excel.exe — Payroll.xlsx" in html
    assert f'src="/app/media/screenshot/{shot.pk}?size=thumb"' in html
    assert f'href="/app/media/screenshot/{shot.pk}?open=1" data-lightbox' in html
    assert f'href="/app/employees/{world.rahim.pk}/recordings?segment={video.pk}&amp;t=120"' in html
    assert "20 Nov 2026, 09:02" in html
    row = AuditLog.objects.get(action=AuditLog.Action.SEARCH)
    assert row.user == company_admin and row.company == world.company and row.target == "search"
    assert row.extra == {"q": "salary", "kind": "", "employee": None, "from": None, "to": None, "results": 2}


def test_kind_employee_and_date_filters(admin_client, world):
    wanted = add_keys(world.rahim, local(PAST, 9), "salary a")
    add_keys(world.rahim, local(date(2026, 11, 18), 9), "salary old")
    add_text(world.rahim, local(PAST, 9), "salary screen")
    add_keys(world.karim, local(PAST, 9), "salary karim")
    r = admin_client.get(f"/app/search?q=salary&kind=keys&employee={world.rahim.pk}&from=2026-11-19&to=2026-11-20")
    assert [x.hit.pk for x in r.context["results"]] == [wanted.pk]
    row = AuditLog.objects.get(action=AuditLog.Action.SEARCH)
    assert row.extra == {
        "q": "salary", "kind": "keys", "employee": world.rahim.pk, "from": "2026-11-19", "to": "2026-11-20", "results": 1,
    }


def test_manager_search_stays_in_their_departments(client, make_user, world, company):
    add_keys(world.rahim, local(PAST, 9), "salary r")
    add_keys(world.karim, local(PAST, 9), "salary k")
    login_as(client, make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy]))
    r = client.get(f"/app/search?q=salary&employee={world.karim.pk}")
    assert [x.employee_name for x in r.context["results"]] == ["Rahim"]


def test_super_admin_search_stays_in_the_chosen_company(super_client, world):
    session = super_client.session
    session[SESSION_COMPANY_KEY] = world.company.pk
    session.save()
    add_keys(world.rahim, local(PAST, 9), "salary inside")
    add_keys(world.outsider, local(PAST, 9), "salary outside")
    assert [x.employee_name for x in super_client.get("/app/search?q=salary").context["results"]] == ["Rahim"]


def test_captured_markup_is_escaped(admin_client, world):
    add_keys(world.rahim, local(PAST, 9), "<script>alert(1)</script> salary", app="<i>app</i>", title="<b>x</b>")
    add_text(world.rahim, local(PAST, 10), "<img src=x onerror=alert(1)> salary")
    html = admin_client.get("/app/search?q=salary").content.decode()
    assert "<script>alert(1)</script>" not in html
    assert "<img src=x" not in html
    assert "<i>app</i>" not in html and "&lt;i&gt;app&lt;/i&gt;" in html
    assert "<b>x</b>" not in html and "&lt;b&gt;x&lt;/b&gt;" in html
    assert "<mark>salary</mark>" in html


def test_empty_query_shows_the_form_without_auditing(admin_client, world):
    r = admin_client.get("/app/search")
    assert r.status_code == 200 and r.context["results"] == []
    assert f'<option value="{world.rahim.pk}">Rahim</option>' in r.content.decode()
    assert not AuditLog.objects.filter(action=AuditLog.Action.SEARCH).exists()


def test_results_stop_at_the_newest_fifty(admin_client, world):
    for i in range(51):
        add_keys(world.rahim, local(PAST, 9) + timedelta(seconds=i), "salary")
    r = admin_client.get("/app/search?q=salary")
    assert len(r.context["results"]) == 50
    assert "Showing the newest 50 matches." in r.content.decode()


def test_sidebar_has_search(admin_client, world):
    assert '<a href="/app/search">Search</a>' in admin_client.get("/app/").content.decode()
    assert '<a href="/app/search" aria-current="page">Search</a>' in admin_client.get("/app/search").content.decode()
