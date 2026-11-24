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


@pytest.fixture
def two_sessions(agent_session):
    import uuid

    from monitoring.models import Session

    other = Session.objects.create(
        company=agent_session.company, device=agent_session.device, windows_account=agent_session.windows_account,
        client_session_id=uuid.uuid4(), started_at=agent_session.started_at,
    )
    return agent_session, other


def test_batched_lookups_match_the_per_hit_functions(two_sessions):
    from capture.queries import nearest_screenshots, videos_at

    a, b = two_sessions
    t0 = timezone.now().replace(microsecond=0)
    s = lambda n: t0 + timedelta(seconds=n)  # noqa: E731
    # Screenshots: same instant on two monitors, equidistant before/after pairs, window edges, a lone shot far away.
    for n, monitor in [(0, 1), (0, 0), (60, 0), (100, 1), (140, 0), (400, 0), (1000, 2), (1000, 1)]:
        shot(a, s(n), monitor)
    for n, monitor in [(30, 0), (90, 1), (90, 0), (600, 0)]:
        shot(b, s(n), monitor)
    # Segments: back to back, overlapping across monitors, a gap, and a monitor-1 segment covering a monitor-0 gap.
    for start, end, monitor in [(0, 300, 0), (300, 600, 0), (100, 700, 1), (800, 900, 0), (850, 1200, 1)]:
        seg(a, s(start), s(end), monitor)
    for start, end, monitor in [(50, 150, 0), (150, 400, 2), (140, 160, 1)]:
        seg(b, s(start), s(end), monitor)

    edges = [-121, -120, -1, 0, 1, 20, 30, 50, 80, 120, 150, 160, 260, 300, 520, 599, 600, 700, 880, 1120, 1121, 1200]
    points = [(session.pk, s(n)) for session in (a, b) for n in list(range(-200, 1400, 7)) + edges]
    points += [(a.pk, s(30) + timedelta(milliseconds=500))]  # sub-second instants

    assert nearest_screenshots(points) == [nearest_screenshot(sid, at) for sid, at in points]
    assert videos_at(points) == [video_at(sid, at) for sid, at in points]
    assert any(pk is not None for pk in nearest_screenshots(points))
    assert any(pk is None for pk, _ in videos_at(points)) and any(pk for pk, _ in videos_at(points))


def test_batched_lookups_of_nothing_run_no_query(django_assert_num_queries):
    from capture.queries import nearest_screenshots, videos_at

    with django_assert_num_queries(0):
        assert nearest_screenshots([]) == [] and videos_at([]) == []
