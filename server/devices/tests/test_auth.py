import time
import uuid

import pytest
from rest_framework.test import APIClient

from conftest import SignedAgentClient
from devices.crypto import derive_device_key, sign
from devices.models import Device

pytestmark = pytest.mark.django_db
URL = "/api/agent/config"


def test_valid_signature_returns_config_and_touches_last_seen(agent, device):
    r = agent.get(URL)
    assert r.status_code == 200, r.data
    assert r.data["video"]["fps"] == 1
    device.refresh_from_db()
    assert device.last_seen is not None


def test_missing_credentials_rejected(device):
    assert APIClient().get(URL).status_code == 401


def test_wrong_key_rejected(device):
    assert SignedAgentClient(device, key="0" * 64).get(URL).status_code == 401


def test_stale_timestamp_rejected(agent):
    assert agent.get(URL, timestamp=int(time.time()) - 301).status_code == 401


def test_future_timestamp_rejected(agent):
    assert agent.get(URL, timestamp=int(time.time()) + 301).status_code == 401


def test_revoked_device_rejected(agent, device):
    device.revoked = True
    device.save()
    assert agent.get(URL).status_code == 401


def test_unknown_device_rejected(company):
    ghost = Device(id=uuid.uuid4(), company=company, hostname="ghost", os_version="x", agent_version="x")
    assert SignedAgentClient(ghost).get(URL).status_code == 401


def test_malformed_header_rejected(device):
    r = APIClient().get(URL, HTTP_AUTHORIZATION="Device no-colon-here", HTTP_X_TIMESTAMP=str(int(time.time())))
    assert r.status_code == 401


def test_non_uuid_device_id_rejected(device):
    r = APIClient().get(URL, HTTP_AUTHORIZATION="Device abc:def", HTTP_X_TIMESTAMP=str(int(time.time())))
    assert r.status_code == 401


def test_tampered_body_rejected(device):
    ts = str(int(time.time()))
    key = derive_device_key(str(device.pk))
    signature = sign(key, "POST", "/api/agent/events", ts, b'{"a":1}')
    r = APIClient().generic(
        "POST",
        "/api/agent/events",
        data=b'{"a":2}',
        content_type="application/json",
        HTTP_AUTHORIZATION=f"Device {device.pk}:{signature}",
        HTTP_X_TIMESTAMP=ts,
    )
    assert r.status_code == 401


def test_non_ascii_signature_is_401_not_500(device):
    r = APIClient().get(URL, HTTP_AUTHORIZATION=f"Device {device.pk}:\xe9\xe9", HTTP_X_TIMESTAMP=str(int(time.time())))
    assert r.status_code == 401


def test_unknown_and_bad_signature_give_same_message(device, company):
    ghost = Device(id=uuid.uuid4(), company=company, hostname="ghost", os_version="x", agent_version="x")
    a = SignedAgentClient(ghost).get(URL)
    b = SignedAgentClient(device, key="0" * 64).get(URL)
    assert a.data["detail"] == b.data["detail"]


def test_oversized_body_returns_413(agent, settings):
    settings.DATA_UPLOAD_MAX_MEMORY_SIZE = 1000
    r = agent.post("/api/agent/events", {"pad": "x" * 2000})
    assert r.status_code == 413


def test_authenticated_request_marks_device_online(agent, device):
    from devices.models import Device

    assert device.status == Device.Status.OFFLINE
    assert agent.get(URL).status_code == 200
    device.refresh_from_db()
    assert device.status == Device.Status.ONLINE and device.last_seen is not None
