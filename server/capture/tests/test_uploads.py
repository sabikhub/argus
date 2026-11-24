import hashlib
import urllib.error
import urllib.request
from unittest import mock

import pytest
from django.core import signing

from capture.models import Screenshot, VideoSegment
from conftest import SignedAgentClient
from devices.models import Device
from monitoring.models import Employee

pytestmark = pytest.mark.django_db
URL_EP = "/api/agent/upload-url"
DONE_EP = "/api/agent/upload-done"
DATA = b"\x52\x49\x46\x46" + b"\x00" * 60  # stand-in WebP bytes


def meta(session, kind="screenshot", data=DATA, **over):
    body = {
        "kind": kind,
        "client_session_id": str(session.client_session_id),
        "start": "2026-11-24T03:00:00Z",
        "monitor": 0,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    if kind == "video":
        body["end"] = "2026-11-24T03:05:00Z"
    body.update(over)
    return body


def put(url, data, headers):
    req = urllib.request.Request(url, data=data, method="PUT", headers=headers)
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status


def upload(agent, session, kind="screenshot", data=DATA):
    r = agent.post(URL_EP, meta(session, kind, data))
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
    assert shot.object_key.endswith(".webp")
    assert shot.object_key.startswith(f"{agent_session.company_id}/screenshot/2026/11/24/")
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
