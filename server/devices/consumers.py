"""Authenticated WebSocket endpoint for Argus agents.

Phase 1 authenticates the upgrade request with
``/ws/agent?device_id=<uuid>&ts=<unix>&sig=<hex>``. The signature is the same
HMAC as HTTP device authentication, over ``GET``, ``/ws/agent``, the original
timestamp string, and an empty body. Query strings can appear in proxy access
logs, so the signature and device id must be treated as potentially logged.
The short timestamp validity window limits replay. A later phase should move
this credential exchange into an authenticated first frame to keep it out of
URLs; that follow-up is intentionally not a bespoke second crypto scheme.

Presence uses a short-lived shared cache counter, not channel-layer-specific
membership APIs. Every accepted socket increments the counter and heartbeats
renew its 90-second expiry. Disconnect decrements it and marks the device
offline only when no sockets remain, so an overlapping restart stays online.
If a server process dies without disconnect callbacks, the counter expires and
the existing periodic offline check is the backstop.
"""

import hmac
import json
import logging
import time
from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from devices.commands import device_group_name
from devices.crypto import derive_device_key, sign
from devices.models import Device
from monitoring.serializers import MAX_HEALTH_BYTES

logger = logging.getLogger(__name__)

AGENT_WS_PATH = "/ws/agent"
AUTH_FAILURE_CLOSE_CODE = 4401
CONNECTION_TTL_SECONDS = 90


def _connection_key(device_id):
    return f"devices:agent-ws-connections:{device_id}"


def _query_value(query, name):
    values = query.get(name, [])
    return values[0] if len(values) == 1 else None


def _authenticate_agent(scope):
    query = parse_qs(scope.get("query_string", b"").decode("utf-8", "replace"))
    device_id = _query_value(query, "device_id")
    timestamp = _query_value(query, "ts")
    signature = _query_value(query, "sig")
    if not device_id or not timestamp or not signature:
        return None
    try:
        ts = int(timestamp)
    except ValueError:
        return None
    if abs(time.time() - ts) > settings.ARGUS_AGENT_CLOCK_SKEW_SECONDS:
        return None
    try:
        device = Device.objects.get(pk=device_id)
    except (Device.DoesNotExist, ValidationError, ValueError):
        return None
    if device.revoked:
        return None
    expected = sign(derive_device_key(str(device.pk)), "GET", AGENT_WS_PATH, timestamp, b"")
    if not hmac.compare_digest(expected.encode(), signature.encode("utf-8", "replace")):
        return None
    return device


def _connection_opened(device):
    Device.objects.filter(pk=device.pk).update(last_seen=timezone.now(), status=Device.Status.ONLINE)
    key = _connection_key(device.pk)
    cache.add(key, 0, timeout=CONNECTION_TTL_SECONDS)
    cache.incr(key)


def _connection_closed(device_id):
    key = _connection_key(device_id)
    try:
        remaining = cache.decr(key)
    except ValueError:
        remaining = 0
    if remaining <= 0:
        cache.delete(key)
        Device.objects.filter(pk=device_id).update(status=Device.Status.OFFLINE)


def _record_heartbeat(device_id, health):
    Device.objects.filter(pk=device_id).update(
        last_seen=timezone.now(), status=Device.Status.ONLINE, health=health
    )
    cache.touch(_connection_key(device_id), timeout=CONNECTION_TTL_SECONDS)


def _record_graceful_shutdown(device_id, at):
    Device.objects.filter(pk=device_id).update(last_graceful_shutdown_at=at)


def _json_size(value):
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode())


def _message_datetime(message, field):
    value = message.get(field)
    parsed = parse_datetime(value) if isinstance(value, str) else None
    return parsed if parsed is not None and timezone.is_aware(parsed) else None


class AgentConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        device = await database_sync_to_async(_authenticate_agent)(self.scope)
        if device is None:
            await self.close(code=AUTH_FAILURE_CLOSE_CODE)
            return

        self.device_id = str(device.pk)
        self.group_name = device_group_name(self.device_id)
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await database_sync_to_async(_connection_opened)(device)
        await self.accept()

    async def disconnect(self, code):
        device_id = getattr(self, "device_id", None)
        if device_id is None:
            return
        await self.channel_layer.group_discard(self.group_name, self.channel_name)
        await database_sync_to_async(_connection_closed)(device_id)

    async def receive(self, text_data=None, bytes_data=None, **kwargs):
        if text_data is None:
            logger.warning("Ignoring non-text agent WebSocket frame")
            return
        try:
            message = json.loads(text_data)
        except (json.JSONDecodeError, UnicodeDecodeError):
            logger.warning("Ignoring malformed agent WebSocket JSON")
            return
        if not isinstance(message, dict):
            logger.warning("Ignoring non-object agent WebSocket message")
            return

        message_type = message.get("type")
        if message_type == "heartbeat":
            await self._heartbeat(message)
        elif message_type == "graceful_shutdown":
            await self._graceful_shutdown(message)
        else:
            logger.warning("Ignoring unknown agent WebSocket message type %r", message_type)

    async def _heartbeat(self, message):
        if message.get("device_id") != self.device_id:
            logger.warning("Ignoring heartbeat for a different device")
            return
        if _message_datetime(message, "sent_at") is None:
            logger.warning("Ignoring heartbeat with an invalid sent_at")
            return
        health = message.get("health", {})
        if not isinstance(health, dict):
            logger.warning("Ignoring heartbeat with non-object health")
            return
        if _json_size(health) > MAX_HEALTH_BYTES:
            await self.close(code=1009)
            return

        await database_sync_to_async(_record_heartbeat)(self.device_id, health)
        await self.send(text_data=json.dumps({"type": "pong"}))

    async def _graceful_shutdown(self, message):
        if message.get("device_id") != self.device_id:
            logger.warning("Ignoring graceful shutdown for a different device")
            return
        at = _message_datetime(message, "at")
        if at is None:
            logger.warning("Ignoring graceful shutdown with an invalid at")
            return
        await database_sync_to_async(_record_graceful_shutdown)(self.device_id, at)

    async def agent_command(self, event):
        await self.send(
            text_data=json.dumps({"type": "commands", "commands": [event["command"]]})
        )
