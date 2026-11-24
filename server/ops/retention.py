from datetime import timedelta

from django.utils import timezone

from analytics.models import DailySummary
from capture import storage
from capture.models import Screenshot, VideoSegment
from monitoring.models import ActivityEvent, KeystrokeBlock, ScreenText, Session

BATCH = 1000


def _purge_with_objects(queryset, key_fields):
    """Delete rows in batches, removing their S3 objects first so nothing is orphaned."""
    deleted = 0
    while True:
        rows = list(queryset.values("pk", *key_fields)[:BATCH])
        if not rows:
            return deleted
        storage.delete_keys([r[f] for r in rows for f in key_fields if r[f]])
        queryset.model.objects.filter(pk__in=[r["pk"] for r in rows]).delete()
        deleted += len(rows)


def _purge_rows(queryset):
    deleted = 0
    while True:
        pks = list(queryset.values_list("pk", flat=True)[:BATCH])
        if not pks:
            return deleted
        queryset.model.objects.filter(pk__in=pks).delete()
        deleted += len(pks)


def purge_company(company, now=None):
    """Apply the company's retention settings. Order matters: media before sessions (sessions cascade)."""
    now = now or timezone.now()
    video_cutoff = now - timedelta(days=company.video_retention_days)
    data_cutoff = now - timedelta(days=company.data_retention_days)
    c = {"company": company}
    return {
        "video": _purge_with_objects(VideoSegment.objects.filter(**c, end__lt=video_cutoff), ["object_key", "thumb_key"]),
        "screenshots": _purge_with_objects(Screenshot.objects.filter(**c, taken_at__lt=data_cutoff), ["object_key"]),
        "activity": _purge_rows(ActivityEvent.objects.filter(**c, end__lt=data_cutoff)),
        "keystrokes": _purge_rows(KeystrokeBlock.objects.filter(**c, end__lt=data_cutoff)),
        "screen_text": _purge_rows(ScreenText.objects.filter(**c, captured_at__lt=data_cutoff)),
        "daily_summaries": _purge_rows(DailySummary.objects.filter(**c, date__lt=data_cutoff.date())),
        "sessions": _purge_rows(Session.objects.filter(**c, ended_at__lt=data_cutoff)),
    }
