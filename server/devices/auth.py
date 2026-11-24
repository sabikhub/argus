import hmac
import time

from django.conf import settings
from django.core.exceptions import RequestDataTooBig, ValidationError
from django.utils import timezone
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import APIException, AuthenticationFailed
from rest_framework.permissions import BasePermission

from devices.crypto import derive_device_key, sign
from devices.models import Device


INVALID_CREDENTIALS = "Invalid device credentials."


class PayloadTooLarge(APIException):
    status_code = 413
    default_detail = "Request body too large; split the batch."
    default_code = "payload_too_large"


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
            raise AuthenticationFailed(INVALID_CREDENTIALS)
        if device.revoked:
            raise AuthenticationFailed(INVALID_CREDENTIALS)
        try:
            body = request.body
        except RequestDataTooBig:
            raise PayloadTooLarge()
        expected = sign(derive_device_key(str(device.pk)), request.method, request.path, timestamp, body)
        # Compare as bytes: compare_digest raises TypeError on non-ASCII str input.
        if not hmac.compare_digest(expected.encode(), signature.encode("utf-8", "replace")):
            raise AuthenticationFailed(INVALID_CREDENTIALS)
        Device.objects.filter(pk=device.pk).update(last_seen=timezone.now(), status=Device.Status.ONLINE)
        return DeviceUser(device), device

    def authenticate_header(self, request):
        return self.keyword


class IsDevice(BasePermission):
    def has_permission(self, request, view):
        return isinstance(request.auth, Device)
