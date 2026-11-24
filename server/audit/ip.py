import ipaddress

from django.conf import settings


def _parse(value):
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def _trusted_networks():
    return [ipaddress.ip_network(p, strict=False) for p in settings.ARGUS_TRUSTED_PROXIES]


def client_ip(request):
    """The client IP for audit rows and login throttling (also AXES_CLIENT_IP_CALLABLE).

    REMOTE_ADDR, unless the peer is a configured trusted proxy (Caddy). Then it is the right-most
    X-Forwarded-For hop that is not itself a trusted proxy. X-Forwarded-For from anyone else is ignored,
    because a client can put anything in it.
    """
    remote = _parse(request.META.get("REMOTE_ADDR") or "")
    if remote is None:
        return None
    networks = _trusted_networks()
    if not any(remote in n for n in networks):
        return str(remote)
    hops = [h for h in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if h.strip()]
    for hop in reversed(hops):
        ip = _parse(hop)
        if ip is None:
            break
        if not any(ip in n for n in networks):
            return str(ip)
    return str(remote)
