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


def shot(session, sha="a" * 64):
    return Screenshot.objects.create(
        company=session.company, session=session, taken_at=timezone.now(), object_key=f"k/{sha}.webp", size=10, sha256=sha
    )


def test_screenshot_sha_unique_per_company(session):
    shot(session)
    with pytest.raises(IntegrityError):
        shot(session)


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
