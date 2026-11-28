import pytest

from companies.models import Company


@pytest.fixture
def company(db):
    return Company.objects.create(name="Este Medical")


@pytest.fixture
def other_company(db):
    return Company.objects.create(name="Other Co")


import json
import time

from rest_framework.test import APIClient

from devices.crypto import derive_device_key, sign
from devices.models import Device


@pytest.fixture
def device(company):
    return Device.objects.create(company=company, hostname="PC-01", os_version="Windows 11", agent_version="0.1.0")


class SignedAgentClient:
    """Test client that signs requests exactly like the Rust agent."""

    def __init__(self, device, key=None):
        self.device = device
        self.key = key or derive_device_key(str(device.pk))
        self.client = APIClient()

    def request(self, method, path, payload=None, timestamp=None):
        body = b"" if payload is None else json.dumps(payload).encode()
        ts = str(int(time.time()) if timestamp is None else timestamp)
        signature = sign(self.key, method, path, ts, body)
        return self.client.generic(
            method,
            path,
            data=body,
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Device {self.device.pk}:{signature}",
            HTTP_X_TIMESTAMP=ts,
        )

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, payload, **kw):
        return self.request("POST", path, payload, **kw)


@pytest.fixture
def agent(device):
    return SignedAgentClient(device)


import uuid as _uuid


@pytest.fixture
def s3(settings):
    """A fresh, empty bucket per test, deleted afterwards."""
    from capture import storage

    settings.ARGUS_S3 = {**settings.ARGUS_S3, "bucket": f"argus-test-{_uuid.uuid4().hex[:12]}"}
    storage.ensure_bucket()
    yield storage
    client = storage.internal_client()
    bucket = storage.bucket_name()
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket):
        keys = [o["Key"] for o in page.get("Contents", [])]
        if keys:
            storage.delete_keys(keys)
    client.delete_bucket(Bucket=bucket)


@pytest.fixture
def agent_session(company, device):
    from django.utils import timezone

    from monitoring.models import Session, WindowsAccount

    wa = WindowsAccount.objects.create(company=company, sid="S-1-5-21-1-2-3-1001", username="rahim")
    return Session.objects.create(
        company=company, device=device, windows_account=wa, client_session_id=_uuid.uuid4(), started_at=timezone.now()
    )


@pytest.fixture(autouse=True)
def _in_memory_channel_layers(settings):
    """Keep WebSocket tests independent of Redis while production uses channels-redis."""
    settings.CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}


@pytest.fixture(autouse=True)
def _plain_static_storage(settings):
    """Templates use {% static %}; the manifest storage needs collectstatic, which tests never run."""
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
