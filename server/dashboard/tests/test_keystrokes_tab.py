from datetime import date

import pytest

from audit.models import AuditLog
from dashboard.tests.helpers import add_keys, local

pytestmark = pytest.mark.django_db
PAST = date(2026, 11, 20)


def url(employee, query="?date=2026-11-20"):
    return f"/app/employees/{employee.pk}/keystrokes{query}"


def test_keystrokes_are_grouped_by_window_and_the_view_is_audited(admin_client, company_admin, world):
    add_keys(world.rahim, local(PAST, 9), "Dear sir,", end=local(PAST, 9, 2), app="outlook.exe", title="New message")
    add_keys(world.rahim, local(PAST, 9, 3), "please find", end=local(PAST, 9, 4), app="outlook.exe", title="New message")
    add_keys(world.rahim, local(PAST, 9, 5), "daraz", app="chrome.exe", title="Daraz", url="https://www.daraz.com.bd/")
    add_keys(world.rahim, local(date(2026, 11, 19), 9), "yesterdaytext")
    add_keys(world.karim, local(PAST, 9), "karimtext")
    r = admin_client.get(url(world.rahim))
    assert r.status_code == 200
    groups = r.context["groups"]
    assert [(g.app, g.title, len(g.blocks)) for g in groups] == [("outlook.exe", "New message", 2), ("chrome.exe", "Daraz", 1)]
    html = r.content.decode()
    assert "09:00–09:04" in html and "https://www.daraz.com.bd/" in html and "please find" in html
    assert "yesterdaytext" not in html and "karimtext" not in html
    assert f'href="/app/employees/{world.rahim.pk}/keystrokes?date=2026-11-20" aria-current="page"' in html
    row = AuditLog.objects.get(action=AuditLog.Action.KEYSTROKES_VIEW)
    assert row.user == company_admin and row.company == world.company
    assert row.target == f"employee:{world.rahim.pk}"
    assert row.extra == {"date": "2026-11-20", "q": "", "count": 3}


def test_q_filters_with_search_syntax_and_is_audited(admin_client, world):
    add_keys(world.rahim, local(PAST, 9), "salary sheet march")
    add_keys(world.rahim, local(PAST, 10), "salary april")
    add_keys(world.rahim, local(PAST, 11), "lunch")
    r = admin_client.get(url(world.rahim, "?date=2026-11-20&q=salary+-april"))
    assert [b.text for g in r.context["groups"] for b in g.blocks] == ["salary sheet march"]
    assert 'value="salary -april"' in r.content.decode()
    row = AuditLog.objects.get(action=AuditLog.Action.KEYSTROKES_VIEW)
    assert row.extra == {"date": "2026-11-20", "q": "salary -april", "count": 1}


def test_typed_text_titles_and_urls_are_escaped(admin_client, world):
    add_keys(world.rahim, local(PAST, 9), '<script>alert("x")</script>', title="<b>t</b>", url="javascript:alert(1)")
    html = admin_client.get(url(world.rahim)).content.decode()
    assert '<script>alert("x")</script>' not in html
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in html
    assert "<b>t</b>" not in html and "&lt;b&gt;t&lt;/b&gt;" in html
    assert 'href="javascript:' not in html


def test_foreign_employee_is_404_and_not_audited(admin_client, world):
    assert admin_client.get(url(world.outsider)).status_code == 404
    assert not AuditLog.objects.filter(action=AuditLog.Action.KEYSTROKES_VIEW).exists()


def test_an_empty_day_is_still_audited(admin_client, world):
    r = admin_client.get(url(world.rahim))
    assert "No keystrokes on this day." in r.content.decode()
    assert AuditLog.objects.get(action=AuditLog.Action.KEYSTROKES_VIEW).extra["count"] == 0
