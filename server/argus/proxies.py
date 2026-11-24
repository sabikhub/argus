import ipaddress

from django.core.exceptions import ImproperlyConfigured


def parse_trusted_proxies(value):
    """Comma-separated IPs or CIDRs -> tuple of ip_network. Called once, from settings.

    A malformed entry raises ImproperlyConfigured, so a typo stops the process at startup instead of
    failing every request that needs the client IP.
    """
    networks = []
    for part in (value or "").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            networks.append(ipaddress.ip_network(part, strict=False))
        except ValueError as exc:
            raise ImproperlyConfigured(f"ARGUS_TRUSTED_PROXIES: {part!r} is not an IP address or CIDR network") from exc
    return tuple(networks)
