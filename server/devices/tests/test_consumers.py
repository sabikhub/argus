import time
import uuid
from datetime import datetime, timezone as datetime_timezone
from functools import wraps

import pytest
from asgiref.sync import async_to_sync
from channels.db import database_sync_to_async
from channels.testing import HttpCommunicator, WebsocketCommunicator
from django.utils import timezone

from argus.asgi import application
from devices.commands import send_to_device
from devices.crypto import derive_device_key, sign
from devices.models import Device

pytestmark = pytest.mark.django_db(transaction=True)


def async_test(func):
    @wraps(func)
    def run(*args, **kwargs):
        return async_to_sync(func)(*args, **kwargs)

    return run


@pytest.fixture(autouse=True)
def _local_presence_cache(settings):
    settings.CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": f"agent-ws-{uuid.uuid4()}",
        }
    }


def signed_path(device, timestamp=None, key=None):
    timestamp = str(int(time.time()) if timestamp is None else timestamp)
    signature = sign(key or derive_device_key(str(device.pk)), "GET", "/ws/agent", timestamp, b"")
    return f"/ws/agent?device_id={device.pk}&ts={timestamp}&sig={signature}"


def communicator(device, **kwargs):
    return WebsocketCommunicator(application, signed_path(device, **kwargs))


def get_device(device_id):
    return Device.objects.get(pk=device_id)


@async_test
async def test_plain_http_still_uses_django():
    http = HttpCommunicator(
        application, "GET", "/api/agent/config", headers=[(b"host", b"localhost")]
    )
    response = await http.get_response()
    assert response["status"] == 401


@async_test
async def test_signed_connection_marks_device_online(device):
    ws = communicator(device)
    connected, _ = await ws.connect()
    assert connected
    connected_device = await database_sync_to_async(get_device)(device.pk)
    assert connected_device.status == Device.Status.ONLINE
    assert connected_device.last_seen is not None

    await ws.disconnect()
    disconnected_device = await database_sync_to_async(get_device)(device.pk)
    assert disconnected_device.status == Device.Status.OFFLINE


@async_test
async def test_invalid_auth_is_a_uniform_close(device, company):
    ghost = Device(id=uuid.uuid4(), company=company, hostname="ghost", os_version="x", agent_version="x")
    device.revoked = True
    await database_sync_to_async(device.save)()
    paths = [
        communicator(device),
        communicator(device, key="0" * 64),
        communicator(device, timestamp=int(time.time()) - 301),
        communicator(ghost),
        WebsocketCommunicator(application, "/ws/agent?device_id=not-a-uuid&ts=bad&sig=bad"),
    ]
    for ws in paths:
        connected, close_code = await ws.connect()
        assert not connected
        assert close_code == 4401


@async_test
async def test_overlapping_connections_do_not_mark_reconnected_device_offline(device):
    old = communicator(device)
    new = communicator(device)
    assert (await old.connect())[0]
    assert (await new.connect())[0]

    await old.disconnect()
    connected_device = await database_sync_to_async(get_device)(device.pk)
    assert connected_device.status == Device.Status.ONLINE

    await new.disconnect()
    disconnected_device = await database_sync_to_async(get_device)(device.pk)
    assert disconnected_device.status == Device.Status.OFFLINE


@async_test
async def test_heartbeat_updates_health_and_replies_with_pong(device):
    ws = communicator(device)
    assert (await ws.connect())[0]
    previous_seen = (await database_sync_to_async(get_device)(device.pk)).last_seen

    await ws.send_json_to(
        {
            "type": "heartbeat",
            "device_id": str(device.pk),
            "sent_at": datetime.now(datetime_timezone.utc).isoformat(),
            "health": {"queue_mb": 12},
        }
    )
    assert await ws.receive_json_from() == {"type": "pong"}
    updated = await database_sync_to_async(get_device)(device.pk)
    assert updated.health == {"queue_mb": 12}
    assert updated.last_seen >= previous_seen
    assert updated.status == Device.Status.ONLINE
    await ws.disconnect()


@async_test
async def test_oversized_health_is_rejected_without_truncation(device):
    ws = communicator(device)
    assert (await ws.connect())[0]
    await ws.send_json_to(
        {
            "type": "heartbeat",
            "device_id": str(device.pk),
            "sent_at": timezone.now().isoformat(),
            "health": {"pad": "x" * 17000},
        }
    )
    response = await ws.receive_output()
    assert response == {"type": "websocket.close", "code": 1009}
    unchanged = await database_sync_to_async(get_device)(device.pk)
    assert unchanged.health == {}
    await ws.disconnect()


@async_test
async def test_unknown_message_does_not_break_connection(device):
    ws = communicator(device)
    assert (await ws.connect())[0]
    await ws.send_json_to({"type": "future_message", "value": 1})
    await ws.send_json_to(
        {
            "type": "heartbeat",
            "device_id": str(device.pk),
            "sent_at": timezone.now().isoformat(),
        }
    )
    assert await ws.receive_json_from() == {"type": "pong"}
    await ws.disconnect()


@async_test
async def test_graceful_shutdown_is_recorded(device):
    ws = communicator(device)
    assert (await ws.connect())[0]
    stopped_at = timezone.now()
    await ws.send_json_to(
        {
            "type": "graceful_shutdown",
            "device_id": str(device.pk),
            "at": stopped_at.isoformat(),
            "reason": "service stop",
        }
    )
    # A following heartbeat proves the shutdown frame was processed first.
    await ws.send_json_to(
        {"type": "heartbeat", "device_id": str(device.pk), "sent_at": timezone.now().isoformat()}
    )
    assert await ws.receive_json_from() == {"type": "pong"}
    updated = await database_sync_to_async(get_device)(device.pk)
    assert updated.last_graceful_shutdown_at == stopped_at
    await ws.disconnect()


@async_test
async def test_lock_and_logoff_commands_reach_the_agent(device):
    ws = communicator(device)
    assert (await ws.connect())[0]

    await database_sync_to_async(send_to_device)(device.pk, "lock")
    assert await ws.receive_json_from() == {"type": "commands", "commands": ["lock"]}
    await database_sync_to_async(send_to_device)(device.pk, "logoff")
    assert await ws.receive_json_from() == {"type": "commands", "commands": ["logoff"]}
    await ws.disconnect()


def test_unknown_command_is_rejected_before_publishing(device):
    with pytest.raises(ValueError, match="Unsupported agent command"):
        send_to_device(device.pk, "unknown")
