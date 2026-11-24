import subprocess

import pytest
from django.utils import timezone

from capture.models import VideoSegment
from capture.tasks import make_video_thumb

pytestmark = pytest.mark.django_db


def tiny_mp4(path):
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=1",
         "-t", "2", "-pix_fmt", "yuv420p", str(path)],
        check=True,
    )
    return path.read_bytes()


def segment(session, key):
    now = timezone.now()
    return VideoSegment.objects.create(
        company=session.company, session=session, start=now, end=now, object_key=key, size=1, sha256="c" * 64
    )


def test_thumbnail_created(agent_session, s3, tmp_path):
    s3.put_bytes("1/video/x.mp4", tiny_mp4(tmp_path / "in.mp4"), "video/mp4")
    seg = segment(agent_session, "1/video/x.mp4")
    make_video_thumb(seg.pk)
    seg.refresh_from_db()
    assert seg.thumb_key == "1/video/x.thumb.jpg"
    assert s3.object_size(seg.thumb_key) > 0


def test_thumbnail_skips_missing_or_done(agent_session, s3):
    make_video_thumb(999999)  # missing row: no error
    seg = segment(agent_session, "1/video/y.mp4")
    VideoSegment.objects.filter(pk=seg.pk).update(thumb_key="already.jpg")
    make_video_thumb(seg.pk)  # already done: no download attempted
    seg.refresh_from_db()
    assert seg.thumb_key == "already.jpg"
