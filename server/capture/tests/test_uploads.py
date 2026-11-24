import hashlib
import uuid
from datetime import timedelta
import urllib.error
import urllib.request
from unittest import mock

import pytest
from django.core import signing
from django.utils import timezone
from kombu.exceptions import OperationalError

from capture.models import Screenshot, VideoSegment
from conftest import SignedAgentClient
from devices.models import Device
from monitoring.models import Employee, Session, WindowsAccount

pytestmark = pytest.mark.django_db
URL_EP = "/api/agent/upload-url"
DONE_EP = "/api/agent/upload-done"
DATA = b"\x52\x49\x46\x46" + b"\x00" * 60  # stand-in WebP bytes
# Capture times are relative to now: upload-url rejects times outside the allowed clock window.
BASE = (timezone.now() - timedelta(hours=1)).replace(microsecond=0)


def iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


def meta(session, kind="screenshot", data=DATA, start=BASE, **over):
    body = {
        "kind": kind,
        "client_session_id": str(session.client_session_id),
        "start": iso(start),
        "monitor": 0,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    if kind == "video":
        body["end"] = iso(start + timedelta(minutes=5))
    body.update(over)
    return body


def put(url, data, headers):
    req = urllib.request.Request(url, data=data, method="PUT", headers=headers)
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status


def upload(agent, session, kind="screenshot", data=DATA, **over):
    r = agent.post(URL_EP, meta(session, kind, data, **over))
    assert r.status_code == 200, r.data
    assert put(r.data["url"], data, r.data["headers"]) == 200
    return agent.post(DONE_EP, {"upload_token": r.data["upload_token"]})


def test_full_screenshot_flow(agent, agent_session, s3):
    rahim = Employee.objects.create(company=agent_session.company, name="Rahim")
    agent_session.windows_account.employee = rahim
    agent_session.windows_account.save()
    r = upload(agent, agent_session)
    assert r.status_code == 201, r.data
    shot = Screenshot.objects.get(pk=r.data["id"])
    assert shot.employee == rahim
    assert shot.size == len(DATA)
    ms = int(BASE.timestamp() * 1000)
    assert shot.object_key == (
        f"{agent_session.company_id}/screenshot/{BASE:%Y/%m/%d}/{agent_session.device_id}/"
        f"{agent_session.pk}-{ms}-0.webp"
    )
    assert shot.taken_at == BASE
    assert s3.object_size(shot.object_key) == len(DATA)


def test_done_is_idempotent(agent, agent_session, s3):
    r = agent.post(URL_EP, meta(agent_session))
    put(r.data["url"], DATA, r.data["headers"])
    first = agent.post(DONE_EP, {"upload_token": r.data["upload_token"]})
    second = agent.post(DONE_EP, {"upload_token": r.data["upload_token"]})
    assert (first.status_code, second.status_code) == (201, 200)
    assert second.data["created"] is False
    assert Screenshot.objects.count() == 1


def test_already_uploaded_short_circuits(agent, agent_session, s3):
    assert upload(agent, agent_session).status_code == 201
    r = agent.post(URL_EP, meta(agent_session))
    assert r.status_code == 200
    assert r.data == {"already_uploaded": True}


def test_unknown_session_is_409(agent, agent_session, s3):
    r = agent.post(URL_EP, meta(agent_session, client_session_id="00000000-0000-0000-0000-000000000000"))
    assert r.status_code == 409


def test_done_before_put_is_409(agent, agent_session, s3):
    r = agent.post(URL_EP, meta(agent_session))
    assert agent.post(DONE_EP, {"upload_token": r.data["upload_token"]}).status_code == 409
    assert Screenshot.objects.count() == 0


def test_upload_url_locks_content_length(agent, agent_session, s3):
    r = agent.post(URL_EP, meta(agent_session))
    assert r.data["headers"]["Content-Length"] == str(len(DATA))
    with pytest.raises(urllib.error.HTTPError):
        put(r.data["url"], DATA + b"extra", {"Content-Type": r.data["headers"]["Content-Type"]})


def test_size_mismatch_is_409_and_object_removed(agent, agent_session, s3):
    # The presigned URL refuses other lengths, so write the wrong-size object server-side
    # to exercise upload-done's own size check (defence in depth).
    r = agent.post(URL_EP, meta(agent_session))
    payload = signing.loads(r.data["upload_token"], salt="argus.upload")
    s3.put_bytes(payload["key"], DATA + b"extra", "image/webp")
    assert agent.post(DONE_EP, {"upload_token": r.data["upload_token"]}).status_code == 409
    assert s3.object_size(payload["key"]) is None


def test_tampered_token_is_400(agent, agent_session, s3):
    r = agent.post(URL_EP, meta(agent_session))
    assert agent.post(DONE_EP, {"upload_token": r.data["upload_token"] + "x"}).status_code == 400


def test_token_from_other_device_is_403(agent, agent_session, company, s3):
    r = agent.post(URL_EP, meta(agent_session))
    other = Device.objects.create(company=company, hostname="PC-02", os_version="Windows 11", agent_version="0.1.0")
    assert SignedAgentClient(other).post(DONE_EP, {"upload_token": r.data["upload_token"]}).status_code == 403


def test_oversized_screenshot_rejected(agent, agent_session, s3, settings):
    settings.ARGUS_UPLOAD_MAX_BYTES = {"screenshot": 10, "video": 10}
    assert agent.post(URL_EP, meta(agent_session)).status_code == 400


def test_video_requires_end(agent, agent_session, s3):
    body = meta(agent_session, "video")
    del body["end"]
    assert agent.post(URL_EP, body).status_code == 400


def test_bad_sha_rejected(agent, agent_session, s3):
    assert agent.post(URL_EP, meta(agent_session, sha256="XYZ")).status_code == 400


def test_video_done_enqueues_thumbnail(agent, agent_session, s3, django_capture_on_commit_callbacks):
    with mock.patch("capture.views.make_video_thumb.delay") as delay:
        with django_capture_on_commit_callbacks(execute=True):
            r = upload(agent, agent_session, kind="video", data=b"\x00" * 50)
    assert r.status_code == 201, r.data
    seg = VideoSegment.objects.get()
    assert seg.object_key.endswith(".mp4")
    delay.assert_called_once_with(seg.pk)


# --- capture identity (session, time, monitor), not content ---------------------------------


def other_session(company, hostname="PC-02"):
    dev = Device.objects.create(company=company, hostname=hostname, os_version="Windows 11", agent_version="0.1.0")
    wa = WindowsAccount.objects.create(company=company, sid=f"S-1-{uuid.uuid4().int % 10**6}", username="karim")
    sess = Session.objects.create(
        company=company, device=dev, windows_account=wa, client_session_id=uuid.uuid4(), started_at=timezone.now()
    )
    return dev, sess


def test_identical_bytes_at_different_times_make_two_rows(agent, agent_session, s3):
    first = upload(agent, agent_session)
    second = upload(agent, agent_session, start=BASE + timedelta(seconds=30))
    assert (first.status_code, second.status_code) == (201, 201), (first.data, second.data)
    keys = list(Screenshot.objects.order_by("taken_at").values_list("object_key", flat=True))
    assert len(keys) == 2 and keys[0] != keys[1]
    assert all(s3.object_size(k) == len(DATA) for k in keys)


def test_identical_bytes_on_another_monitor_is_another_row(agent, agent_session, s3):
    assert upload(agent, agent_session).status_code == 201
    assert upload(agent, agent_session, monitor=1).status_code == 201
    assert Screenshot.objects.count() == 2


def test_already_uploaded_is_per_capture_not_per_content(agent, agent_session, s3):
    assert upload(agent, agent_session).status_code == 201
    r = agent.post(URL_EP, meta(agent_session, start=BASE + timedelta(seconds=30)))
    assert r.data["already_uploaded"] is False


def test_video_already_uploaded_by_capture_identity(agent, agent_session, s3):
    data = b"\x00" * 50
    with mock.patch("capture.views.make_video_thumb.delay"):
        assert upload(agent, agent_session, kind="video", data=data).status_code == 201
    r = agent.post(URL_EP, meta(agent_session, "video", data))
    assert r.data == {"already_uploaded": True}


def test_cannot_use_another_devices_session(agent, agent_session, company, s3):
    _, foreign = other_session(company)
    r = agent.post(URL_EP, meta(foreign))
    assert r.status_code == 409


def test_other_company_identical_bytes_do_not_short_circuit(agent, agent_session, other_company, s3):
    dev, foreign = other_session(other_company)
    assert upload(SignedAgentClient(dev), foreign).status_code == 201
    r = agent.post(URL_EP, meta(agent_session))
    assert r.data["already_uploaded"] is False
    assert upload(agent, agent_session).status_code == 201
    assert Screenshot.objects.filter(company=agent_session.company).count() == 1


# --- timestamp bounds -----------------------------------------------------------------------


def test_start_in_the_future_rejected(agent, agent_session, s3, settings):
    start = timezone.now() + timedelta(seconds=settings.ARGUS_AGENT_CLOCK_SKEW_SECONDS + 60)
    r = agent.post(URL_EP, meta(agent_session, start=start))
    assert r.status_code == 400
    assert "start" in r.data


def test_start_within_clock_skew_accepted(agent, agent_session, s3):
    r = agent.post(URL_EP, meta(agent_session, start=timezone.now() + timedelta(seconds=60)))
    assert r.status_code == 200, r.data


def test_video_end_in_the_future_rejected(agent, agent_session, s3, settings):
    start = timezone.now() - timedelta(minutes=1)
    end = timezone.now() + timedelta(seconds=settings.ARGUS_AGENT_CLOCK_SKEW_SECONDS + 60)
    r = agent.post(URL_EP, meta(agent_session, "video", start=start, end=iso(end)))
    assert r.status_code == 400
    assert "end" in r.data


def test_start_older_than_backlog_rejected(agent, agent_session, s3, settings):
    start = timezone.now() - timedelta(days=settings.ARGUS_MAX_BACKLOG_DAYS, hours=1)
    r = agent.post(URL_EP, meta(agent_session, start=start))
    assert r.status_code == 400
    assert "start" in r.data


def test_start_inside_backlog_accepted(agent, agent_session, s3, settings):
    start = timezone.now() - timedelta(days=settings.ARGUS_MAX_BACKLOG_DAYS - 1)
    assert agent.post(URL_EP, meta(agent_session, start=start)).status_code == 200


def test_backlog_setting_is_14_days(settings):
    assert settings.ARGUS_MAX_BACKLOG_DAYS == 14


def test_video_longer_than_an_hour_rejected(agent, agent_session, s3):
    end = BASE + timedelta(seconds=3601)
    r = agent.post(URL_EP, meta(agent_session, "video", end=iso(end)))
    assert r.status_code == 400
    assert "end" in r.data


def test_video_of_exactly_an_hour_accepted(agent, agent_session, s3):
    start = timezone.now() - timedelta(hours=2)
    r = agent.post(URL_EP, meta(agent_session, "video", start=start, end=iso(start + timedelta(seconds=3600))))
    assert r.status_code == 200, r.data


# --- thumbnails -----------------------------------------------------------------------------


def test_repeat_done_reenqueues_missing_thumbnail(agent, agent_session, s3, django_capture_on_commit_callbacks):
    data = b"\x00" * 50
    r = agent.post(URL_EP, meta(agent_session, "video", data))
    put(r.data["url"], data, r.data["headers"])
    with mock.patch("capture.views.make_video_thumb.delay") as delay:
        with django_capture_on_commit_callbacks(execute=True):
            first = agent.post(DONE_EP, {"upload_token": r.data["upload_token"]})
            second = agent.post(DONE_EP, {"upload_token": r.data["upload_token"]})
    assert (first.status_code, second.status_code) == (201, 200)
    assert delay.call_count == 2


def test_repeat_done_skips_existing_thumbnail(agent, agent_session, s3, django_capture_on_commit_callbacks):
    data = b"\x00" * 50
    r = agent.post(URL_EP, meta(agent_session, "video", data))
    put(r.data["url"], data, r.data["headers"])
    with mock.patch("capture.views.make_video_thumb.delay") as delay:
        with django_capture_on_commit_callbacks(execute=True):
            agent.post(DONE_EP, {"upload_token": r.data["upload_token"]})
        VideoSegment.objects.update(thumb_key="t.jpg")
        with django_capture_on_commit_callbacks(execute=True):
            agent.post(DONE_EP, {"upload_token": r.data["upload_token"]})
    assert delay.call_count == 1


def test_broker_down_does_not_fail_upload_done(agent, agent_session, s3, django_capture_on_commit_callbacks, caplog):
    with mock.patch("capture.views.make_video_thumb.delay", side_effect=OperationalError("broker down")):
        with django_capture_on_commit_callbacks(execute=True):
            r = upload(agent, agent_session, kind="video", data=b"\x00" * 50)
    assert r.status_code == 201, r.data
    assert VideoSegment.objects.count() == 1
    assert "thumbnail" in caplog.text.lower()


# --- upload-done edge cases -----------------------------------------------------------------


def test_size_mismatch_keeps_object_referenced_by_a_row(agent, agent_session, s3):
    r = agent.post(URL_EP, meta(agent_session))
    payload = signing.loads(r.data["upload_token"], salt="argus.upload")
    Screenshot.objects.create(
        company=agent_session.company, session=agent_session, taken_at=BASE - timedelta(days=1),
        object_key=payload["key"], size=1, sha256="0" * 64,
    )
    s3.put_bytes(payload["key"], DATA + b"extra", "image/webp")
    assert agent.post(DONE_EP, {"upload_token": r.data["upload_token"]}).status_code == 409
    assert s3.object_size(payload["key"]) == len(DATA) + 5


def test_done_after_session_deleted_is_409_and_object_removed(agent, agent_session, s3):
    r = agent.post(URL_EP, meta(agent_session))
    put(r.data["url"], DATA, r.data["headers"])
    payload = signing.loads(r.data["upload_token"], salt="argus.upload")
    Session.objects.filter(pk=agent_session.pk).delete()
    done = agent.post(DONE_EP, {"upload_token": r.data["upload_token"]})
    assert done.status_code == 409
    assert s3.object_size(payload["key"]) is None
    assert Screenshot.objects.count() == 0


def test_done_uses_current_mapping(agent, agent_session, s3):
    r = agent.post(URL_EP, meta(agent_session))
    put(r.data["url"], DATA, r.data["headers"])
    rahim = Employee.objects.create(company=agent_session.company, name="Rahim")
    WindowsAccount.objects.filter(pk=agent_session.windows_account_id).update(employee=rahim)
    done = agent.post(DONE_EP, {"upload_token": r.data["upload_token"]})
    assert Screenshot.objects.get(pk=done.data["id"]).employee == rahim


def test_screenshot_done_enqueues_thumbnail(agent, agent_session, s3, django_capture_on_commit_callbacks):
    with mock.patch("capture.views.make_screenshot_thumb.delay") as delay:
        with django_capture_on_commit_callbacks(execute=True):
            r = upload(agent, agent_session)
            again = agent.post(URL_EP, meta(agent_session))
    assert r.status_code == 201 and again.data["already_uploaded"]
    delay.assert_called_once_with(Screenshot.objects.get().pk)


def test_screenshot_thumb_broker_down_does_not_fail(agent, agent_session, s3, django_capture_on_commit_callbacks, caplog):
    with mock.patch("capture.views.make_screenshot_thumb.delay", side_effect=OperationalError("broker down")):
        with django_capture_on_commit_callbacks(execute=True):
            r = upload(agent, agent_session)
    assert r.status_code == 201 and Screenshot.objects.count() == 1
    assert "thumbnail" in caplog.text.lower()
