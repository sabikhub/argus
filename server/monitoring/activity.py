from datetime import timedelta

from django.conf import settings


def max_activity():
    """The longest an ActivityEvent can be (the ingest serializer rejects anything longer)."""
    return timedelta(seconds=settings.ARGUS_MAX_ACTIVITY_SECONDS)


def overlapping(events, start, end):
    """Activity events that overlap [start, end).

    `start < end and end > start` alone leaves start unbounded below, so Postgres scans every earlier
    event on the start index. Events are never longer than max_activity(), so start >= start - that
    is implied and gives the scan a lower edge.
    """
    return events.filter(start__gte=start - max_activity(), start__lt=end, end__gt=start)
