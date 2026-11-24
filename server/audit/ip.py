import ipaddress
import logging

from django.conf import settings

log = logging.getLogger(__name__)
_warned_untrusted_proxy = False


def _parse(value):
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def _trusted(ip, networks):
    return any(ip in n for n in networks)


def _warn_untrusted_proxy(remote):
    """Once per process: X-Forwarded-For arrived from a private peer we do not trust, which usually means
    the reverse proxy's address is missing from ARGUS_TRUSTED_PROXIES and every client looks like the proxy."""
    global _warned_untrusted_proxy
    if _warned_untrusted_proxy:
        return
    _warned_untrusted_proxy = True
    log.warning(
        "X-Forwarded-For from private address %s ignored: it is not in ARGUS_TRUSTED_PROXIES. "
        "If it is the reverse proxy, add it, or every client IP will be recorded as the proxy's.",
        remote,
    )


def client_ip(request):
    """The client IP for audit rows and login throttling (also AXES_CLIENT_IP_CALLABLE).

    REMOTE_ADDR, unless the peer is a configured trusted proxy (Caddy). Then it is the right-most
    X-Forwarded-For hop that is not itself a trusted proxy. X-Forwarded-For from anyone else is ignored,
    because a client can put anything in it. settings.ARGUS_TRUSTED_PROXIES is already a tuple of
    ip_network (argus.proxies.parse_trusted_proxies).
    """
    remote = _parse(request.META.get("REMOTE_ADDR") or "")
    if remote is None:
        return None
    networks = settings.ARGUS_TRUSTED_PROXIES
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if not _trusted(remote, networks):
        if forwarded and remote.is_private:
            _warn_untrusted_proxy(remote)
        return str(remote)
    hops = [h for h in forwarded.split(",") if h.strip()]
    for hop in reversed(hops):
        ip = _parse(hop)
        if ip is None:
            break
        if not _trusted(ip, networks):
            return str(ip)
    return str(remote)
