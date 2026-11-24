from datetime import timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone

from alerts.models import Alert
from analytics.models import DailySummary
from capture.models import Screenshot, VideoSegment
from monitoring.models import ActivityEvent, KeystrokeBlock, ScreenText, Session, TamperEvent

BATCH = 1000


def _purge_rows(queryset):
    """Delete rows in batches. Media rows remove their S3 objects via capture.signals on commit."""
    deleted = 0
    while True:
        pks = list(queryset.values_list("pk", flat=True)[:BATCH])
        if not pks:
            return deleted
        queryset.model.objects.filter(pk__in=pks).delete()
        deleted += len(pks)


def purge_company(company, now=None):
    """Apply the company's retention settings.

    Sessions are purged last; their cascade also removes any media and rows still attached
    (e.g. video kept longer than data retention), and the media signal deletes those objects too.
    """
    now = now or timezone.now()
    video_cutoff = now - timedelta(days=company.video_retention_days)
    data_cutoff = now - timedelta(days=company.data_retention_days)
    local_data_cutoff = data_cutoff.astimezone(ZoneInfo(company.timezone)).date()
    c = {"company": company}
    return {
        "video": _purge_rows(VideoSegment.objects.filter(**c, end__lt=video_cutoff)),
        "screenshots": _purge_rows(Screenshot.objects.filter(**c, taken_at__lt=data_cutoff)),
        "activity": _purge_rows(ActivityEvent.objects.filter(**c, end__lt=data_cutoff)),
        "keystrokes": _purge_rows(KeystrokeBlock.objects.filter(**c, end__lt=data_cutoff)),
        "screen_text": _purge_rows(ScreenText.objects.filter(**c, captured_at__lt=data_cutoff)),
        "daily_summaries": _purge_rows(DailySummary.objects.filter(**c, date__lt=local_data_cutoff)),
        # By server receive time: `at` comes from the agent's clock, which tampering may have changed.
        "tamper": _purge_rows(TamperEvent.objects.filter(**c, received_at__lt=data_cutoff)),
        "alerts": _purge_rows(Alert.objects.filter(**c, created_at__lt=data_cutoff)),
        "sessions": _purge_rows(Session.objects.filter(**c, ended_at__lt=data_cutoff)),
    }
