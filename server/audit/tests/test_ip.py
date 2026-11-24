import ipaddress
import logging

import pytest
from django.core.exceptions import ImproperlyConfigured

from argus.proxies import parse_trusted_proxies
from audit import ip as ip_module
from audit.ip import client_ip


def req(rf, remote, forwarded=None):
    meta = {"REMOTE_ADDR": remote}
    if forwarded is not None:
        meta["HTTP_X_FORWARDED_FOR"] = forwarded
    return rf.get("/", **meta)


def test_remote_addr_when_no_proxy_is_trusted(rf, settings):
    settings.ARGUS_TRUSTED_PROXIES = ()
    assert client_ip(req(rf, "203.0.113.7", "1.2.3.4")) == "203.0.113.7"


def test_forwarded_for_from_an_untrusted_peer_is_ignored(rf, settings):
    settings.ARGUS_TRUSTED_PROXIES = parse_trusted_proxies("172.18.0.5")
    assert client_ip(req(rf, "203.0.113.7", "1.2.3.4")) == "203.0.113.7"


def test_trusted_proxy_gives_the_rightmost_untrusted_hop(rf, settings):
    settings.ARGUS_TRUSTED_PROXIES = parse_trusted_proxies("172.18.0.0/16")
    # A client can prepend anything; only the hop the proxy itself appended counts.
    assert client_ip(req(rf, "172.18.0.5", "6.6.6.6, 198.51.100.4")) == "198.51.100.4"
    assert client_ip(req(rf, "172.18.0.5", "198.51.100.4, 172.18.0.9")) == "198.51.100.4"


def test_trusted_proxy_without_a_usable_header_falls_back_to_the_proxy(rf, settings):
    settings.ARGUS_TRUSTED_PROXIES = parse_trusted_proxies("172.18.0.5")
    assert client_ip(req(rf, "172.18.0.5")) == "172.18.0.5"
    assert client_ip(req(rf, "172.18.0.5", "not-an-ip")) == "172.18.0.5"


def test_missing_remote_addr(rf):
    request = rf.get("/")
    del request.META["REMOTE_ADDR"]
    assert client_ip(request) is None


def test_parse_trusted_proxies_builds_networks_once():
    assert parse_trusted_proxies("") == ()
    assert parse_trusted_proxies(" 172.18.0.5 , 10.0.0.0/8,,") == (
        ipaddress.ip_network("172.18.0.5/32"), ipaddress.ip_network("10.0.0.0/8"),
    )
    assert parse_trusted_proxies("10.1.2.3/8") == (ipaddress.ip_network("10.0.0.0/8"),)


@pytest.mark.parametrize("value", ["caddy", "10.0.0.0/33", "172.18.0.5, 1.2.3"])
def test_malformed_trusted_proxy_fails_at_startup(value):
    with pytest.raises(ImproperlyConfigured, match="ARGUS_TRUSTED_PROXIES"):
        parse_trusted_proxies(value)


def test_settings_hold_parsed_networks(settings):
    assert isinstance(settings.ARGUS_TRUSTED_PROXIES, tuple)


def test_forwarded_for_from_an_untrusted_private_peer_warns_once(rf, settings, caplog, monkeypatch):
    settings.ARGUS_TRUSTED_PROXIES = ()
    monkeypatch.setattr(ip_module, "_warned_untrusted_proxy", False)
    with caplog.at_level(logging.WARNING, logger="audit.ip"):
        assert client_ip(req(rf, "172.18.0.5", "198.51.100.4")) == "172.18.0.5"
        client_ip(req(rf, "172.18.0.5", "198.51.100.4"))
        client_ip(req(rf, "203.0.113.7", "198.51.100.4"))  # public peer: no warning
    warnings = [r for r in caplog.records if "ARGUS_TRUSTED_PROXIES" in r.getMessage()]
    assert len(warnings) == 1


def test_no_warning_without_forwarded_for(rf, settings, caplog, monkeypatch):
    settings.ARGUS_TRUSTED_PROXIES = ()
    monkeypatch.setattr(ip_module, "_warned_untrusted_proxy", False)
    with caplog.at_level(logging.WARNING, logger="audit.ip"):
        client_ip(req(rf, "172.18.0.5"))
    assert not caplog.records
