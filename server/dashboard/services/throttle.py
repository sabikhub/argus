"""A fixed-window attempt counter in the cache, for forms django-axes does not cover."""
from django.core.cache import cache

PREFIX = "argus:throttle:"


def allow(key, limit, window):
    """Count one attempt for `key`. True while it is at most the `limit`-th attempt in the current window of
    `window` seconds; the window starts at the first attempt."""
    full = PREFIX + key
    cache.add(full, 0, window)
    try:
        count = cache.incr(full)
    except ValueError:  # the key expired between add() and incr()
        cache.set(full, 1, window)
        count = 1
    return count <= limit
