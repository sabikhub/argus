from datetime import timedelta

from django.utils import timezone

from capture import storage
from capture.models import Screenshot, VideoSegment


def _referenced(keys):
    keys = list(keys)
    return (
        set(Screenshot.objects.filter(object_key__in=keys).values_list("object_key", flat=True))
        | set(Screenshot.objects.filter(thumb_key__in=keys).values_list("thumb_key", flat=True))
        | set(VideoSegment.objects.filter(object_key__in=keys).values_list("object_key", flat=True))
        | set(VideoSegment.objects.filter(thumb_key__in=keys).values_list("thumb_key", flat=True))
    )


def sweep_orphans(min_age_hours=24, now=None):
    """Delete bucket objects older than min_age_hours that no media row references. Returns the count.

    The age floor protects uploads in flight (PUT done, upload-done not yet called) and thumbnails
    being written. Leftovers come from failed post-commit deletes, abandoned uploads and crashes.
    """
    cutoff = (now or timezone.now()) - timedelta(hours=min_age_hours)
    client = storage.internal_client()
    deleted = 0
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=storage.bucket_name()):
        old = [o["Key"] for o in page.get("Contents", []) if o["LastModified"] < cutoff]
        if not old:
            continue
        referenced = _referenced(old)
        orphans = [k for k in old if k not in referenced]
        storage.delete_keys(orphans)
        deleted += len(orphans)
    return deleted
