import uuid
from datetime import date, datetime, timedelta, timezone as dt_tz
from unittest import mock

import pytest
from django.utils import timezone

from analytics.models import DailySummary
from capture.models import Screenshot, VideoSegment
from monitoring.models import ActivityEvent, Employee, KeystrokeBlock, ScreenText, Session
from ops.retention import purge_company
from ops.tasks import retention_purge

pytestmark = pytest.mark.django_db
NOW = timezone.now()


@pytest.fixture
def purge(django_capture_on_commit_callbacks):
    """purge_company with on_commit callbacks run, as they would be after a real commit (S3 deletes)."""

    def run(company, now=NOW):
        with django_capture_on_commit_callbacks(execute=True):
            return purge_company(company, now=now)

    return run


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


def test_video_older_than_30_days_purged_with_objects(agent_session, s3, purge):
    old = media(agent_session, s3, VideoSegment, 31, "v/old.mp4")
    VideoSegment.objects.filter(pk=old.pk).update(thumb_key="v/old.thumb.jpg")
    s3.put_bytes("v/old.thumb.jpg", b"t", "image/jpeg")
    keep = media(agent_session, s3, VideoSegment, 29, "v/new.mp4")
    result = purge(agent_session.company)
    assert result["video"] == 1
    assert list(VideoSegment.objects.values_list("pk", flat=True)) == [keep.pk]
    assert s3.object_size("v/old.mp4") is None
    assert s3.object_size("v/old.thumb.jpg") is None
    assert s3.object_size("v/new.mp4") == 1


def test_screenshots_kept_for_data_retention(agent_session, s3, purge):
    media(agent_session, s3, Screenshot, 200, "s/keep.webp")
    media(agent_session, s3, Screenshot, 400, "s/drop.webp")
    purge(agent_session.company)
    assert list(Screenshot.objects.values_list("object_key", flat=True)) == ["s/keep.webp"]
    assert s3.object_size("s/drop.webp") is None


def test_rows_older_than_data_retention_purged(agent_session, s3, purge):
    captured(agent_session, 400)
    captured(agent_session, 10)
    result = purge(agent_session.company)
    assert (result["activity"], result["keystrokes"], result["screen_text"]) == (1, 1, 1)
    assert ActivityEvent.objects.count() == KeystrokeBlock.objects.count() == ScreenText.objects.count() == 1


def test_old_summaries_and_closed_sessions_purged(agent_session, company, s3, purge):
    emp = Employee.objects.create(company=company, name="Rahim")
    DailySummary.objects.create(company=company, employee=emp, date=(NOW - timedelta(days=400)).date())
    DailySummary.objects.create(company=company, employee=emp, date=NOW.date())
    Session.objects.filter(pk=agent_session.pk).update(ended_at=NOW - timedelta(days=400))
    result = purge(company)
    assert result["daily_summaries"] == 1
    assert result["sessions"] == 1
    assert DailySummary.objects.count() == 1


def test_other_company_untouched(agent_session, other_company, s3, purge):
    other_company.video_retention_days = 1
    other_company.save()
    media(agent_session, s3, VideoSegment, 5, "v/mine.mp4")
    purge(other_company)
    assert VideoSegment.objects.count() == 1


def test_custom_retention_respected(agent_session, s3, purge):
    company = agent_session.company
    company.video_retention_days = 7
    company.save()
    media(agent_session, s3, VideoSegment, 8, "v/8d.mp4")
    assert purge(company)["video"] == 1


def test_media_of_purged_session_loses_its_objects(agent_session, s3, purge):
    # The screenshot itself is recent, but its session closed past data retention: the session cascade
    # deletes the row, and the object must go with it.
    media(agent_session, s3, Screenshot, 10, "s/cascade.webp")
    media(agent_session, s3, VideoSegment, 10, "v/cascade.mp4")
    Session.objects.filter(pk=agent_session.pk).update(ended_at=NOW - timedelta(days=400))
    assert purge(agent_session.company)["sessions"] == 1
    assert Screenshot.objects.count() == VideoSegment.objects.count() == 0
    assert s3.object_size("s/cascade.webp") is None
    assert s3.object_size("v/cascade.mp4") is None


def test_video_retention_longer_than_data_retention(agent_session, s3, purge):
    company = agent_session.company
    company.video_retention_days = 60
    company.data_retention_days = 30
    company.save()
    media(agent_session, s3, VideoSegment, 45, "v/45d.mp4")
    Session.objects.filter(pk=agent_session.pk).update(ended_at=NOW - timedelta(days=45))
    result = purge(company)
    assert result["video"] == 0  # within video retention...
    assert result["sessions"] == 1  # ...but the session expired, taking the segment with it
    assert VideoSegment.objects.count() == 0
    assert s3.object_size("v/45d.mp4") is None


def test_media_purge_deletes_each_object_once(agent_session, s3, purge):
    media(agent_session, s3, Screenshot, 400, "s/once.webp")
    with mock.patch("capture.signals.storage.delete_keys") as delete_keys:
        purge(agent_session.company)
    assert delete_keys.call_args_list == [mock.call(["s/once.webp"])]


def test_summary_cutoff_uses_company_local_date(agent_session, company, purge):
    # 20:00 UTC on Nov 24 is 02:00 on Nov 25 in Asia/Dhaka. With 1-day retention the cutoff is
    # 02:00 Nov 24 local, so the Nov 23 summary is expired (the UTC date would wrongly keep it).
    company.data_retention_days = 1
    company.save()
    emp = Employee.objects.create(company=company, name="Rahim")
    DailySummary.objects.create(company=company, employee=emp, date=date(2026, 11, 23))
    DailySummary.objects.create(company=company, employee=emp, date=date(2026, 11, 24))
    result = purge(company, now=datetime(2026, 11, 24, 20, 0, tzinfo=dt_tz.utc))
    assert result["daily_summaries"] == 1
    assert list(DailySummary.objects.values_list("date", flat=True)) == [date(2026, 11, 24)]


def test_retention_task_continues_after_a_company_fails(company, other_company, caplog):
    seen = []

    def fake_purge(c):
        seen.append(c.pk)
        if c.pk == company.pk:
            raise RuntimeError("boom")
        return {"video": 0}

    with mock.patch("ops.tasks.purge_company", side_effect=fake_purge):
        results = retention_purge()
    assert sorted(seen) == sorted([company.pk, other_company.pk])
    assert results[other_company.pk] == {"video": 0}
    assert company.pk not in results
    assert "boom" in caplog.text


def test_broker_visibility_timeout_covers_long_tasks(settings):
    assert settings.CELERY_BROKER_TRANSPORT_OPTIONS["visibility_timeout"] == 4 * 3600


def test_purges_old_alerts_and_tamper_events(agent_session, company):
    from alerts.models import Alert
    from monitoring.models import TamperEvent

    now = timezone.now()
    old, new = now - timedelta(days=400), now - timedelta(days=1)
    Alert.objects.create(company=company, type="tamper", severity="high", dedupe_key="old", created_at=old)
    Alert.objects.create(company=company, type="tamper", severity="high", dedupe_key="new", created_at=new)
    for at in (old, new):
        TamperEvent.objects.create(
            company=company, session=agent_session, event_id=uuid.uuid4(), at=at, kind="other", received_at=at
        )
    result = purge_company(company, now=now)
    assert result["alerts"] == 1 and result["tamper"] == 1
    assert list(Alert.objects.values_list("dedupe_key", flat=True)) == ["new"]
    assert TamperEvent.objects.count() == 1


def test_tamper_events_purged_by_receive_time_not_agent_time(agent_session, company):
    from monitoring.models import TamperEvent

    now = timezone.now()
    old = now - timedelta(days=400)
    # The agent's clock claims long ago, but the server received it yesterday: keep it.
    kept = TamperEvent.objects.create(
        company=company, session=agent_session, event_id=uuid.uuid4(), at=old, kind="clock_changed",
        received_at=now - timedelta(days=1),
    )
    # The agent's clock claims now, but the server received it long ago: purge it.
    TamperEvent.objects.create(
        company=company, session=agent_session, event_id=uuid.uuid4(), at=now, kind="other", received_at=old
    )
    assert purge_company(company, now=now)["tamper"] == 1
    assert list(TamperEvent.objects.values_list("pk", flat=True)) == [kept.pk]
