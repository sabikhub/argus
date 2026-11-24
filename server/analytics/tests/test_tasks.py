import pytest
from django.core.cache import cache

from analytics import tasks
from analytics.tasks import ROLLUP_LOCK_KEY

pytestmark = pytest.mark.django_db


def test_rollup_recent_runs_and_releases_its_lock(monkeypatch):
    seen = []
    monkeypatch.setattr(tasks.rollup, "rollup_recent", lambda: seen.append(cache.get(ROLLUP_LOCK_KEY)) or 7)
    assert tasks.rollup_recent() == 7
    assert seen == [1] and cache.get(ROLLUP_LOCK_KEY) is None


def test_an_overlapping_run_skips(monkeypatch):
    calls = []
    monkeypatch.setattr(tasks.rollup, "rollup_recent", lambda: calls.append(1) or 7)
    cache.add(ROLLUP_LOCK_KEY, 1, 60)  # another run is still going
    assert tasks.rollup_recent() is None
    assert calls == [] and cache.get(ROLLUP_LOCK_KEY) == 1  # the other run's lock is left alone


def test_the_lock_is_released_when_the_rollup_fails(monkeypatch):
    def fail():
        raise RuntimeError("database went away")

    monkeypatch.setattr(tasks.rollup, "rollup_recent", fail)
    with pytest.raises(RuntimeError):
        tasks.rollup_recent()
    assert cache.get(ROLLUP_LOCK_KEY) is None
