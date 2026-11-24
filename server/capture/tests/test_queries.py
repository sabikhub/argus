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
