import uuid

import pytest
from django.db import IntegrityError
from django.utils import timezone

from capture.models import Screenshot, VideoSegment
from monitoring.models import Employee, Session, WindowsAccount
from monitoring.services import map_windows_account

pytestmark = pytest.mark.django_db


@pytest.fixture
def session(company, device):
    wa = WindowsAccount.objects.create(company=company, sid="S-1-5-21-1-2-3-1001", username="rahim")
    return Session.objects.create(
        company=company, device=device, windows_account=wa, client_session_id=uuid.uuid4(), started_at=timezone.now()
    )


def shot(session, sha="a" * 64, taken_at=None, monitor=0):
    return Screenshot.objects.create(
        company=session.company, session=session, taken_at=taken_at or timezone.now(), monitor=monitor,
        object_key=f"k/{uuid.uuid4().hex}.webp", size=10, sha256=sha,
    )


def test_identical_bytes_allowed_for_different_captures(session):
    shot(session)
    shot(session)
    assert Screenshot.objects.count() == 2


def test_screenshot_unique_per_session_time_monitor(session):
    when = timezone.now()
    shot(session, taken_at=when)
    shot(session, taken_at=when, monitor=1)
    with pytest.raises(IntegrityError):
        shot(session, sha="b" * 64, taken_at=when)


def test_video_unique_per_session_start_monitor(session):
    now = timezone.now()
    kw = {"company": session.company, "session": session, "start": now, "end": now, "size": 1}
    VideoSegment.objects.create(**kw, object_key="k/1.mp4", sha256="a" * 64)
    with pytest.raises(IntegrityError):
        VideoSegment.objects.create(**kw, object_key="k/2.mp4", sha256="b" * 64)


def test_sha256_is_indexed():
    assert Screenshot._meta.get_field("sha256").db_index
    assert VideoSegment._meta.get_field("sha256").db_index


def test_video_segment_defaults(session):
    now = timezone.now()
    seg = VideoSegment.objects.create(
        company=session.company, session=session, start=now, end=now, object_key="k/v.mp4", size=100, sha256="b" * 64
    )
    assert seg.thumb_key == ""
    assert seg.monitor == 0


def test_mapping_windows_account_backfills_media(session, company):
    s = shot(session)
    rahim = Employee.objects.create(company=company, name="Rahim")
    map_windows_account(session.windows_account, rahim)
    s.refresh_from_db()
    assert s.employee == rahim
