from celery import shared_task
from django.core.cache import cache

from analytics import rollup

# Beat starts rollup_recent every 10 minutes. A run that takes longer must not overlap the next one: the
# second would redo the same days and race the first on the dirty markers. The timeout frees the lock if a
# worker dies mid-run.
ROLLUP_LOCK_KEY = "argus:rollup-recent-lock"
ROLLUP_LOCK_SECONDS = 30 * 60


@shared_task(name="analytics.tasks.rollup_recent")
def rollup_recent():
    """Returns the summaries written, or None when another run still holds the lock."""
    if not cache.add(ROLLUP_LOCK_KEY, 1, ROLLUP_LOCK_SECONDS):
        return None
    try:
        return rollup.rollup_recent()
    finally:
        cache.delete(ROLLUP_LOCK_KEY)
