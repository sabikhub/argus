from devices.crypto import derive_device_key, sha256_hex, sign


def test_sha256_hex():
    assert sha256_hex("abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def test_derive_device_key_is_deterministic_and_depends_on_secret(settings):
    settings.ARGUS_DEVICE_KEY_SECRET = "s1"
    k1 = derive_device_key("device-1")
    assert k1 == derive_device_key("device-1")
    assert len(k1) == 64
    assert derive_device_key("device-2") != k1
    settings.ARGUS_DEVICE_KEY_SECRET = "s2"
    assert derive_device_key("device-1") != k1


def test_sign_covers_every_part():
    args = ("key", "POST", "/api/agent/events", "1700000000", b"{}")
    base = sign(*args)
    assert base == sign("key", "post", "/api/agent/events", "1700000000", b"{}")  # method case-insensitive
    variants = [
        sign("key2", "POST", "/api/agent/events", "1700000000", b"{}"),
        sign("key", "GET", "/api/agent/events", "1700000000", b"{}"),
        sign("key", "POST", "/api/agent/config", "1700000000", b"{}"),
        sign("key", "POST", "/api/agent/events", "1700000001", b"{}"),
        sign("key", "POST", "/api/agent/events", "1700000000", b"{ }"),
    ]
    assert all(v != base for v in variants)
