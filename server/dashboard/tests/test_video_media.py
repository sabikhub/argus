from datetime import date, timedelta

import pytest
from django.utils import timezone

from accounts.models import Role
from audit.models import AuditLog
from dashboard.tests.helpers import add_video, local, login_as

pytestmark = pytest.mark.django_db
PAST = date(2026, 11, 20)


@pytest.fixture
def presign(monkeypatch):
    calls = []

    def fake(key, ttl=300):
        calls.append((key, ttl))
        return "https://s3.test/signed?v=1"

    monkeypatch.setattr("capture.storage.presign_get", fake)
    return calls


def test_video_redirect_audits_and_is_never_stored(admin_client, company_admin, world, presign):
    seg = add_video(world.rahim, local(PAST, 9), monitor=1)
    r = admin_client.get(f"/app/media/video/{seg.pk}")
    assert r.status_code == 302 and r["Location"] == "https://s3.test/signed?v=1"
    assert r["Cache-Control"] == "no-store"
    assert presign == [(seg.object_key, 300)]
    row = AuditLog.objects.get(action=AuditLog.Action.VIDEO_VIEW)
    assert row.user == company_admin and row.company == world.company
    assert row.target == f"video:{seg.pk}" and row.extra == {"employee": world.rahim.pk, "monitor": 1}


def test_repeat_requests_within_a_minute_write_one_row(admin_client, world, presign):
    seg = add_video(world.rahim, local(PAST, 9))
    for _ in range(3):
        assert admin_client.get(f"/app/media/video/{seg.pk}").status_code == 302
    assert AuditLog.objects.filter(action=AuditLog.Action.VIDEO_VIEW).count() == 1
    assert len(presign) == 3


def test_a_later_playback_is_audited_again(admin_client, world, presign):
    seg = add_video(world.rahim, local(PAST, 9))
    admin_client.get(f"/app/media/video/{seg.pk}")
    AuditLog.objects.update(at=timezone.now() - timedelta(seconds=61))
    admin_client.get(f"/app/media/video/{seg.pk}")
    assert AuditLog.objects.filter(action=AuditLog.Action.VIDEO_VIEW).count() == 2


@pytest.mark.parametrize("suffix", ["", "/thumb"])
def test_foreign_video_is_404_and_not_audited(admin_client, world, presign, suffix):
    seg = add_video(world.outsider, local(PAST, 9), thumb_key="t/seg.thumb.jpg")
    assert admin_client.get(f"/app/media/video/{seg.pk}{suffix}").status_code == 404
    assert presign == []
    assert not AuditLog.objects.exists()


@pytest.mark.parametrize("suffix", ["", "/thumb"])
def test_manager_cannot_open_other_departments_video(client, make_user, world, company, presign, suffix):
    login_as(client, make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy]))
    other = add_video(world.karim, local(PAST, 9), thumb_key="t/k.thumb.jpg")
    own = add_video(world.rahim, local(PAST, 9), thumb_key="t/r.thumb.jpg")
    assert client.get(f"/app/media/video/{other.pk}{suffix}").status_code == 404
    assert client.get(f"/app/media/video/{own.pk}{suffix}").status_code == 302


def test_thumb_redirects_without_auditing_and_may_be_cached_briefly(admin_client, world, presign):
    seg = add_video(world.rahim, local(PAST, 9), thumb_key="v/seg.thumb.jpg")
    r = admin_client.get(f"/app/media/video/{seg.pk}/thumb")
    assert r.status_code == 302 and presign == [("v/seg.thumb.jpg", 300)]
    assert r["Cache-Control"] == "private, max-age=240"
    assert not AuditLog.objects.exists()


def test_missing_thumb_is_404(admin_client, world, presign):
    seg = add_video(world.rahim, local(PAST, 9))
    assert admin_client.get(f"/app/media/video/{seg.pk}/thumb").status_code == 404
    assert presign == []


def test_video_media_is_get_only(admin_client, world, presign):
    seg = add_video(world.rahim, local(PAST, 9))
    assert admin_client.post(f"/app/media/video/{seg.pk}").status_code == 405
    assert not AuditLog.objects.exists()


def test_the_dedupe_looks_only_at_the_current_companys_rows(admin_client, company_admin, world, other_company, presign):
    """The lookup filters by company too, so it uses the (company, -at) index; another company's row never counts."""
    seg = add_video(world.rahim, local(PAST, 9))
    AuditLog.objects.create(
        company=other_company, user=company_admin, action=AuditLog.Action.VIDEO_VIEW, target=f"video:{seg.pk}"
    )
    admin_client.get(f"/app/media/video/{seg.pk}")
    assert AuditLog.objects.filter(action=AuditLog.Action.VIDEO_VIEW, company=world.company).count() == 1
