import pytest
from django.core.cache import cache


@pytest.fixture(autouse=True)
def private_cache(settings):
    """rollup_recent writes its finish time and takes a lock in the cache: keep both off the shared dev Redis."""
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "rollup"}}
    cache.clear()
    yield
    cache.clear()
