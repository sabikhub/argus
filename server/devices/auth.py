import hmac
import time

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import BasePermission

from devices.crypto import derive_device_key, sign
from devices.models import Device


class DeviceUser:
    """Stand-in for request.user on agent requests. Has no role, so scope_for_user() gives it nothing."""

    is_authenticated = True
    is_anonymous = False

    def __init__(self, device):
        self.device = device


class DeviceAuthentication(BaseAuthentication):
    keyword = "Device"

    def authenticate(self, request):
        header = request.headers.get("Authorization", "")
        if not header.startswith(self.keyword + " "):
            return None
        device_id, sep, signature = header[len(self.keyword) + 1 :].partition(":")
        if not sep or not device_id or not signature:
            raise AuthenticationFailed("Malformed device credentials.")
        timestamp = request.headers.get("X-Timestamp", "")
        try:
            ts = int(timestamp)
        except ValueError:
            raise AuthenticationFailed("Missing or invalid timestamp.")
        if abs(time.time() - ts) > settings.ARGUS_AGENT_CLOCK_SKEW_SECONDS:
            raise AuthenticationFailed("Timestamp outside allowed window.")
        try:
            device = Device.objects.select_related("company").get(pk=device_id)
        except (Device.DoesNotExist, ValidationError, ValueError):
            raise AuthenticationFailed("Unknown device.")
        if device.revoked:
            raise AuthenticationFailed("Device revoked.")
        expected = sign(derive_device_key(str(device.pk)), request.method, request.path, timestamp, request.body)
        if not hmac.compare_digest(expected, signature):
            raise AuthenticationFailed("Bad signature.")
        Device.objects.filter(pk=device.pk).update(last_seen=timezone.now())
        return DeviceUser(device), device

    def authenticate_header(self, request):
        return self.keyword


class IsDevice(BasePermission):
    def has_permission(self, request, view):
        return isinstance(request.auth, Device)
