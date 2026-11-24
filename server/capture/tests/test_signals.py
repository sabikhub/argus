from unittest import mock

import pytest
from django.utils import timezone

from capture.models import Screenshot, VideoSegment
from monitoring.models import Session

pytestmark = pytest.mark.django_db


def shot(session, s3, key):
    s3.put_bytes(key, b"x", "image/webp")
    return Screenshot.objects.create(
        company=session.company, session=session, taken_at=timezone.now(), object_key=key, size=1, sha256="a" * 64
    )


def video(session, s3, key, thumb=""):
    s3.put_bytes(key, b"x", "video/mp4")
    if thumb:
        s3.put_bytes(thumb, b"t", "image/jpeg")
    now = timezone.now()
    return VideoSegment.objects.create(
        company=session.company, session=session, start=now, end=now, object_key=key, thumb_key=thumb,
        size=1, sha256="b" * 64,
    )


def test_deleting_screenshot_removes_object(agent_session, s3, django_capture_on_commit_callbacks):
    s = shot(agent_session, s3, "s/1.webp")
    with django_capture_on_commit_callbacks(execute=True):
        s.delete()
    assert s3.object_size("s/1.webp") is None


def test_deleting_video_removes_object_and_thumb(agent_session, s3, django_capture_on_commit_callbacks):
    v = video(agent_session, s3, "v/1.mp4", thumb="v/1.thumb.jpg")
    with django_capture_on_commit_callbacks(execute=True):
        VideoSegment.objects.filter(pk=v.pk).delete()
    assert s3.object_size("v/1.mp4") is None
    assert s3.object_size("v/1.thumb.jpg") is None


def test_blank_thumb_key_not_sent(agent_session, s3, django_capture_on_commit_callbacks):
    v = video(agent_session, s3, "v/2.mp4")
    with mock.patch("capture.signals.storage.delete_keys") as delete_keys, django_capture_on_commit_callbacks(
        execute=True
    ):
        v.delete()
    delete_keys.assert_called_once_with(["v/2.mp4"])


def test_object_deletion_waits_for_commit(agent_session, s3, django_capture_on_commit_callbacks):
    s = shot(agent_session, s3, "s/rb.webp")
    with mock.patch("capture.signals.storage.delete_keys") as delete_keys:
        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            s.delete()
        assert len(callbacks) == 1
        delete_keys.assert_not_called()  # deferred until commit


def test_session_cascade_removes_objects(agent_session, s3, django_capture_on_commit_callbacks):
    shot(agent_session, s3, "s/c.webp")
    video(agent_session, s3, "v/c.mp4", thumb="v/c.thumb.jpg")
    with django_capture_on_commit_callbacks(execute=True):
        Session.objects.filter(pk=agent_session.pk).delete()
    assert Screenshot.objects.count() == VideoSegment.objects.count() == 0
    assert all(s3.object_size(k) is None for k in ("s/c.webp", "v/c.mp4", "v/c.thumb.jpg"))


def test_device_cascade_removes_objects(agent_session, s3, django_capture_on_commit_callbacks):
    shot(agent_session, s3, "s/d.webp")
    with django_capture_on_commit_callbacks(execute=True):
        agent_session.device.delete()
    assert s3.object_size("s/d.webp") is None


def test_company_cascade_removes_objects(agent_session, s3, django_capture_on_commit_callbacks):
    shot(agent_session, s3, "s/co.webp")
    with django_capture_on_commit_callbacks(execute=True):
        agent_session.company.delete()
    assert s3.object_size("s/co.webp") is None


def test_storage_failure_does_not_break_row_delete(agent_session, s3, django_capture_on_commit_callbacks):
    s = shot(agent_session, s3, "s/f.webp")
    with mock.patch("capture.signals.storage.delete_keys", side_effect=RuntimeError("s3 down")):
        with django_capture_on_commit_callbacks(execute=True):
            s.delete()
    assert not Screenshot.objects.filter(pk=s.pk).exists()


def test_signal_handlers_connected():
    from django.db.models.signals import post_delete

    assert post_delete.has_listeners(Screenshot)
    assert post_delete.has_listeners(VideoSegment)


def test_deleting_screenshot_removes_its_thumbnail(agent_session, s3, django_capture_on_commit_callbacks):
    s = shot(agent_session, s3, "s/2.webp")
    s3.put_bytes("s/2.thumb.webp", b"t", "image/webp")
    Screenshot.objects.filter(pk=s.pk).update(thumb_key="s/2.thumb.webp")
    with django_capture_on_commit_callbacks(execute=True):
        Screenshot.objects.filter(pk=s.pk).delete()
    assert s3.object_size("s/2.webp") is None and s3.object_size("s/2.thumb.webp") is None
