import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from capture.models import Screenshot, VideoSegment
from ops.orphans import sweep_orphans
from ops.tasks import sweep_orphans as sweep_orphans_task

pytestmark = pytest.mark.django_db


@pytest.fixture
def objects(agent_session, s3):
    for key in ("s/ref.webp", "s/ref.thumb.webp", "v/ref.mp4", "v/ref.thumb.jpg", "x/orphan.bin"):
        s3.put_bytes(key, b"x", "application/octet-stream")
    now = timezone.now()
    Screenshot.objects.create(
        company=agent_session.company, session=agent_session, taken_at=now, object_key="s/ref.webp",
        thumb_key="s/ref.thumb.webp", size=1, sha256=uuid.uuid4().hex * 2,
    )
    VideoSegment.objects.create(
        company=agent_session.company, session=agent_session, start=now, end=now, object_key="v/ref.mp4",
        thumb_key="v/ref.thumb.jpg", size=1, sha256=uuid.uuid4().hex * 2,
    )
    return s3


def test_young_orphan_kept(objects):
    assert sweep_orphans(min_age_hours=24) == 0
    assert objects.object_size("x/orphan.bin") == 1


def test_old_orphan_deleted_and_referenced_kept(objects):
    later = timezone.now() + timedelta(hours=25)
    assert sweep_orphans(min_age_hours=24, now=later) == 1
    assert objects.object_size("x/orphan.bin") is None
    for key in ("s/ref.webp", "s/ref.thumb.webp", "v/ref.mp4", "v/ref.thumb.jpg"):
        assert objects.object_size(key) == 1


def test_min_age_zero_sweeps_immediately(objects):
    assert sweep_orphans(min_age_hours=0, now=timezone.now() + timedelta(seconds=5)) == 1
    assert objects.object_size("x/orphan.bin") is None


def test_task_wraps_sweep(objects):
    assert sweep_orphans_task() == 0
