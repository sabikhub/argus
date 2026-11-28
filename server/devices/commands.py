"""Delivery of supported commands to connected agents.

The Windows actions themselves belong to Plan 6b. This module only publishes the
shared ``commands`` wire envelope; agents currently acknowledge lock and logoff
as "not supported yet" in their logs.
"""

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer

AGENT_COMMANDS = frozenset({"lock", "logoff", "screenshot_now"})


def device_group_name(device_id):
    return f"device_{device_id}"


def send_to_device(device_id, command):
    """Queue one command for every live socket belonging to a device."""
    if command not in AGENT_COMMANDS:
        raise ValueError(f"Unsupported agent command: {command!r}")
    channel_layer = get_channel_layer()
    async_to_sync(channel_layer.group_send)(
        device_group_name(device_id),
        {"type": "agent.command", "command": command},
    )
