from datetime import timedelta

import pytest
from django.utils import timezone

from capture.models import Screenshot, VideoSegment
from capture.queries import nearest_screenshot, video_at

pytestmark = pytest.mark.django_db


def shot(session, at, monitor=0):
    return Screenshot.objects.create(
        company=session.company, session=session, taken_at=at, monitor=monitor,
        object_key=f"k/{at.timestamp()}-{monitor}", size=1, sha256="0" * 64,
    )


def test_nearest_screenshot_picks_closest_within_window(agent_session):
    t = timezone.now()
    shot(agent_session, t - timedelta(seconds=50))
    near = shot(agent_session, t + timedelta(seconds=10))
    assert nearest_screenshot(agent_session.pk, t) == near.pk
    assert nearest_screenshot(agent_session.pk, t + timedelta(minutes=10)) is None


def test_video_at_returns_segment_and_offset(agent_session):
    t = timezone.now()
    seg = VideoSegment.objects.create(
        company=agent_session.company, session=agent_session, start=t, end=t + timedelta(minutes=5),
        monitor=0, object_key="v/1", size=1, sha256="0" * 64,
    )
    assert video_at(agent_session.pk, t + timedelta(seconds=90)) == (seg.pk, 90.0)
    assert video_at(agent_session.pk, t + timedelta(minutes=6)) == (None, None)


def seg(session, start, end, monitor=0):
    return VideoSegment.objects.create(
        company=session.company, session=session, start=start, end=end,
        monitor=monitor, object_key=f"v/{start.timestamp()}-{monitor}", size=1, sha256="0" * 64,
    )


def test_video_at_back_to_back_segments_the_shared_instant_belongs_to_the_later_one(agent_session):
    t = timezone.now()
    seg(agent_session, t, t + timedelta(minutes=5))
    later = seg(agent_session, t + timedelta(minutes=5), t + timedelta(minutes=10))
    assert video_at(agent_session.pk, t + timedelta(minutes=5)) == (later.pk, 0.0)


def test_video_at_the_end_of_the_last_segment_is_not_covered(agent_session):
    t = timezone.now()
    seg(agent_session, t, t + timedelta(minutes=5))
    assert video_at(agent_session.pk, t + timedelta(minutes=5)) == (None, None)


def test_video_at_prefers_the_lowest_monitor(agent_session):
    t = timezone.now()
    seg(agent_session, t, t + timedelta(minutes=5), monitor=1)
    primary = seg(agent_session, t + timedelta(seconds=30), t + timedelta(minutes=5), monitor=0)
    assert video_at(agent_session.pk, t + timedelta(minutes=1)) == (primary.pk, 30.0)
