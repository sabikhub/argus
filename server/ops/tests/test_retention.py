import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from analytics.models import DailySummary
from capture.models import Screenshot, VideoSegment
from monitoring.models import ActivityEvent, Employee, KeystrokeBlock, ScreenText, Session
from ops.retention import purge_company

pytestmark = pytest.mark.django_db
NOW = timezone.now()


def media(session, s3, model, age_days, key, **extra):
    s3.put_bytes(key, b"x", "application/octet-stream")
    when = NOW - timedelta(days=age_days)
    fields = {"taken_at": when} if model is Screenshot else {"start": when, "end": when}
    return model.objects.create(
        company=session.company, session=session, object_key=key, size=1, sha256=uuid.uuid4().hex * 2, **fields, **extra
    )


def captured(session, age_days):
    when = NOW - timedelta(days=age_days)
    common = {"company": session.company, "session": session}
    ActivityEvent.objects.create(**common, event_id=uuid.uuid4(), start=when, end=when, app="a")
    KeystrokeBlock.objects.create(**common, event_id=uuid.uuid4(), start=when, end=when, app="a", text="t")
    ScreenText.objects.create(**common, event_id=uuid.uuid4(), captured_at=when, source="screenshot", text="t")


def test_video_older_than_30_days_purged_with_objects(agent_session, s3):
    old = media(agent_session, s3, VideoSegment, 31, "v/old.mp4")
    VideoSegment.objects.filter(pk=old.pk).update(thumb_key="v/old.thumb.jpg")
    s3.put_bytes("v/old.thumb.jpg", b"t", "image/jpeg")
    keep = media(agent_session, s3, VideoSegment, 29, "v/new.mp4")
    result = purge_company(agent_session.company, now=NOW)
    assert result["video"] == 1
    assert list(VideoSegment.objects.values_list("pk", flat=True)) == [keep.pk]
    assert s3.object_size("v/old.mp4") is None
    assert s3.object_size("v/old.thumb.jpg") is None
    assert s3.object_size("v/new.mp4") == 1


def test_screenshots_kept_for_data_retention(agent_session, s3):
    media(agent_session, s3, Screenshot, 200, "s/keep.webp")
    media(agent_session, s3, Screenshot, 400, "s/drop.webp")
    purge_company(agent_session.company, now=NOW)
    assert list(Screenshot.objects.values_list("object_key", flat=True)) == ["s/keep.webp"]
    assert s3.object_size("s/drop.webp") is None


def test_rows_older_than_data_retention_purged(agent_session, s3):
    captured(agent_session, 400)
    captured(agent_session, 10)
    result = purge_company(agent_session.company, now=NOW)
    assert (result["activity"], result["keystrokes"], result["screen_text"]) == (1, 1, 1)
    assert ActivityEvent.objects.count() == KeystrokeBlock.objects.count() == ScreenText.objects.count() == 1


def test_old_summaries_and_closed_sessions_purged(agent_session, company, s3):
    emp = Employee.objects.create(company=company, name="Rahim")
    DailySummary.objects.create(company=company, employee=emp, date=(NOW - timedelta(days=400)).date())
    DailySummary.objects.create(company=company, employee=emp, date=NOW.date())
    Session.objects.filter(pk=agent_session.pk).update(ended_at=NOW - timedelta(days=400))
    result = purge_company(company, now=NOW)
    assert result["daily_summaries"] == 1
    assert result["sessions"] == 1
    assert DailySummary.objects.count() == 1


def test_other_company_untouched(agent_session, other_company, s3):
    other_company.video_retention_days = 1
    other_company.save()
    media(agent_session, s3, VideoSegment, 5, "v/mine.mp4")
    purge_company(other_company, now=NOW)
    assert VideoSegment.objects.count() == 1


def test_custom_retention_respected(agent_session, s3):
    company = agent_session.company
    company.video_retention_days = 7
    company.save()
    media(agent_session, s3, VideoSegment, 8, "v/8d.mp4")
    assert purge_company(company, now=NOW)["video"] == 1
