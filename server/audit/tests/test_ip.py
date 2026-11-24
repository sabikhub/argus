from audit.ip import client_ip


def req(rf, remote, forwarded=None):
    meta = {"REMOTE_ADDR": remote}
    if forwarded is not None:
        meta["HTTP_X_FORWARDED_FOR"] = forwarded
    return rf.get("/", **meta)


def test_remote_addr_when_no_proxy_is_trusted(rf, settings):
    settings.ARGUS_TRUSTED_PROXIES = []
    assert client_ip(req(rf, "203.0.113.7", "1.2.3.4")) == "203.0.113.7"


def test_forwarded_for_from_an_untrusted_peer_is_ignored(rf, settings):
    settings.ARGUS_TRUSTED_PROXIES = ["172.18.0.5"]
    assert client_ip(req(rf, "203.0.113.7", "1.2.3.4")) == "203.0.113.7"


def test_trusted_proxy_gives_the_rightmost_untrusted_hop(rf, settings):
    settings.ARGUS_TRUSTED_PROXIES = ["172.18.0.0/16"]
    # A client can prepend anything; only the hop the proxy itself appended counts.
    assert client_ip(req(rf, "172.18.0.5", "6.6.6.6, 198.51.100.4")) == "198.51.100.4"
    assert client_ip(req(rf, "172.18.0.5", "198.51.100.4, 172.18.0.9")) == "198.51.100.4"


def test_trusted_proxy_without_a_usable_header_falls_back_to_the_proxy(rf, settings):
    settings.ARGUS_TRUSTED_PROXIES = ["172.18.0.5"]
    assert client_ip(req(rf, "172.18.0.5")) == "172.18.0.5"
    assert client_ip(req(rf, "172.18.0.5", "not-an-ip")) == "172.18.0.5"


def test_missing_remote_addr(rf):
    request = rf.get("/")
    del request.META["REMOTE_ADDR"]
    assert client_ip(request) is None
