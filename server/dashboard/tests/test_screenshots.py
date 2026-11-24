from datetime import date

import pytest

from accounts.models import Role
from audit.models import AuditLog
from capture.models import Screenshot
from dashboard.tests.helpers import add_shot, local, login_as

pytestmark = pytest.mark.django_db
PAST = date(2026, 11, 20)


@pytest.fixture
def presign(monkeypatch):
    calls = []

    def fake(key, ttl=300):
        calls.append((key, ttl))
        return "https://s3.test/signed?x=1"

    monkeypatch.setattr("capture.storage.presign_get", fake)
    return calls


def test_screenshots_tab_shows_the_days_gallery_and_audits_the_day_once(admin_client, company_admin, world):
    first = add_shot(world.rahim, local(PAST, 9))
    second = add_shot(world.rahim, local(PAST, 9, 5), monitor=1)
    add_shot(world.rahim, local(date(2026, 11, 19), 9))
    r = admin_client.get(f"/app/employees/{world.rahim.pk}/screenshots?date=2026-11-20")
    assert r.status_code == 200
    assert [s.pk for s in r.context["shots"]] == [first.pk, second.pk]
    html = r.content.decode()
    assert f'src="/app/media/screenshot/{first.pk}?size=thumb" loading="lazy"' in html
    assert f'href="/app/media/screenshot/{first.pk}?open=1" data-lightbox' in html
    assert '<dialog class="lightbox" id="lightbox"' in html
    assert "09:05" in html
    assert not AuditLog.objects.filter(action=AuditLog.Action.SCREENSHOT_VIEW).exists()
    row = AuditLog.objects.get(action=AuditLog.Action.SCREENSHOTS_VIEW_DAY)
    assert row.user == company_admin and row.company == world.company
    assert row.target == f"employee:{world.rahim.pk}" and row.extra == {"date": "2026-11-20", "count": 2}


def test_gallery_with_no_shots_still_audits_the_day_with_count_zero(admin_client, world):
    admin_client.get(f"/app/employees/{world.rahim.pk}/screenshots?date=2026-11-20")
    row = AuditLog.objects.get(action=AuditLog.Action.SCREENSHOTS_VIEW_DAY)
    assert row.extra == {"date": "2026-11-20", "count": 0}


def test_foreign_employee_gallery_is_404_and_not_audited(admin_client, world):
    assert admin_client.get(f"/app/employees/{world.outsider.pk}/screenshots").status_code == 404
    assert not AuditLog.objects.filter(action=AuditLog.Action.SCREENSHOTS_VIEW_DAY).exists()


def test_plain_media_redirects_without_an_audit_row(admin_client, world, presign):
    shot = add_shot(world.rahim, local(PAST, 9))
    r = admin_client.get(f"/app/media/screenshot/{shot.pk}")
    assert r.status_code == 302 and r["Location"] == "https://s3.test/signed?x=1"
    assert presign == [(shot.object_key, 300)]
    assert r["Cache-Control"] == "private, max-age=240"
    assert not AuditLog.objects.exists()


def test_media_with_open_audits_the_lightbox_view(admin_client, company_admin, world, presign):
    shot = add_shot(world.rahim, local(PAST, 9))
    r = admin_client.get(f"/app/media/screenshot/{shot.pk}?open=1")
    assert r.status_code == 302 and r["Location"] == "https://s3.test/signed?x=1"
    # Never cached, so every lightbox open reaches the server and is audited.
    assert r["Cache-Control"] == "no-store"
    row = AuditLog.objects.get(action=AuditLog.Action.SCREENSHOT_VIEW)
    assert row.user == company_admin and row.company == world.company
    assert row.target == f"screenshot:{shot.pk}" and row.extra == {"employee": world.rahim.pk}


def test_other_open_values_do_not_audit(admin_client, world, presign):
    shot = add_shot(world.rahim, local(PAST, 9))
    for query in ("?open=0", "?open=", "?open=yes"):
        assert admin_client.get(f"/app/media/screenshot/{shot.pk}{query}").status_code == 302
    assert not AuditLog.objects.exists()


@pytest.mark.parametrize("query", ["", "?open=1", "?size=thumb"])
def test_foreign_screenshot_is_404_and_not_audited(admin_client, world, presign, query):
    shot = add_shot(world.outsider, local(PAST, 9))
    assert admin_client.get(f"/app/media/screenshot/{shot.pk}{query}").status_code == 404
    assert presign == []
    assert not AuditLog.objects.exists()


@pytest.mark.parametrize("query", ["", "?open=1", "?size=thumb"])
def test_manager_cannot_open_other_departments_screenshots(client, make_user, world, company, presign, query):
    manager = make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy])
    login_as(client, manager)
    other = add_shot(world.karim, local(PAST, 9))
    assert client.get(f"/app/media/screenshot/{other.pk}{query}").status_code == 404
    assert not AuditLog.objects.filter(action=AuditLog.Action.SCREENSHOT_VIEW).exists()
    assert client.get(f"/app/media/screenshot/{add_shot(world.rahim, local(PAST, 9)).pk}{query}").status_code == 302
    assert AuditLog.objects.filter(action=AuditLog.Action.SCREENSHOT_VIEW).count() == (1 if query == "?open=1" else 0)


def test_thumb_size_redirects_to_the_thumbnail_without_auditing(admin_client, world, presign):
    shot = add_shot(world.rahim, local(PAST, 9))
    Screenshot.objects.filter(pk=shot.pk).update(thumb_key="t/thumb.webp")
    r = admin_client.get(f"/app/media/screenshot/{shot.pk}?size=thumb")
    assert r.status_code == 302 and presign == [("t/thumb.webp", 300)]
    assert r["Cache-Control"] == "private, max-age=240"
    assert not AuditLog.objects.exists()


def test_thumb_size_falls_back_to_the_full_image(admin_client, world, presign):
    shot = add_shot(world.rahim, local(PAST, 9))
    assert admin_client.get(f"/app/media/screenshot/{shot.pk}?size=thumb").status_code == 302
    assert presign == [(shot.object_key, 300)]
    assert not AuditLog.objects.exists()


def test_open_always_serves_the_full_image(admin_client, world, presign):
    shot = add_shot(world.rahim, local(PAST, 9))
    Screenshot.objects.filter(pk=shot.pk).update(thumb_key="t/thumb.webp")
    admin_client.get(f"/app/media/screenshot/{shot.pk}?open=1&size=thumb")
    assert presign == [(shot.object_key, 300)]
    assert AuditLog.objects.filter(action=AuditLog.Action.SCREENSHOT_VIEW).count() == 1
