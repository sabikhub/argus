"""Agent protocol crypto.

device_key = hex(HMAC-SHA256(ARGUS_DEVICE_KEY_SECRET, device_id))  -- derived, never stored
signature  = hex(HMAC-SHA256(device_key, METHOD + "\n" + PATH + "\n" + TIMESTAMP + "\n" + hex(SHA256(body))))
PATH is the URL path without query string; TIMESTAMP is unix seconds as a decimal string.
"""
import hashlib
import hmac

from django.conf import settings


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def derive_device_key(device_id: str) -> str:
    return hmac.new(settings.ARGUS_DEVICE_KEY_SECRET.encode(), device_id.encode(), hashlib.sha256).hexdigest()


def sign(key: str, method: str, path: str, timestamp: str, body: bytes) -> str:
    message = "\n".join([method.upper(), path, timestamp, hashlib.sha256(body).hexdigest()]).encode()
    return hmac.new(key.encode(), message, hashlib.sha256).hexdigest()
