import subprocess
from datetime import timedelta
from unittest import mock

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError
from django.utils import timezone

from capture.models import Screenshot, VideoSegment
from capture.tasks import make_screenshot_thumb, make_video_thumb, sweep_missing_thumbs

pytestmark = pytest.mark.django_db


def tiny_mp4(path):
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=1",
         "-t", "2", "-pix_fmt", "yuv420p", str(path)],
        check=True,
    )
    return path.read_bytes()


def segment(session, key, age=timedelta(0)):
    when = timezone.now() - age
    return VideoSegment.objects.create(
        company=session.company, session=session, start=when, end=when, object_key=key, size=1, sha256="c" * 64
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


def test_ffmpeg_restricted_to_local_mp4(agent_session, s3):
    s3.put_bytes("1/video/z.mp4", b"not really mp4", "video/mp4")
    seg = segment(agent_session, "1/video/z.mp4")

    def fake_run(args, **kw):
        with open(args[-1], "wb") as fh:
            fh.write(b"jpg")

    with mock.patch("capture.tasks.subprocess.run", side_effect=fake_run) as run:
        make_video_thumb(seg.pk)
    args = run.call_args.args[0]
    assert args[:9] == ["ffmpeg", "-loglevel", "error", "-y", "-protocol_whitelist", "file", "-f", "mp4", "-i"]


def test_retry_only_for_transient_errors():
    retry_on = make_video_thumb.autoretry_for
    assert set(retry_on) == {ClientError, EndpointConnectionError, OSError}
    assert not issubclass(subprocess.CalledProcessError, retry_on)
    assert not issubclass(subprocess.TimeoutExpired, retry_on)


def test_bad_video_does_not_retry(agent_session, s3):
    s3.put_bytes("1/video/bad.mp4", b"garbage", "video/mp4")
    seg = segment(agent_session, "1/video/bad.mp4")
    result = make_video_thumb.apply(args=[seg.pk])
    assert isinstance(result.result, subprocess.CalledProcessError)
    assert result.state == "FAILURE"


def test_sweep_missing_thumbs_enqueues_old_segments_only(agent_session):
    old = segment(agent_session, "1/video/old.mp4", age=timedelta(minutes=30))
    segment(agent_session, "1/video/fresh.mp4")
    done = segment(agent_session, "1/video/done.mp4", age=timedelta(minutes=30))
    VideoSegment.objects.filter(pk=done.pk).update(thumb_key="done.jpg")
    with mock.patch("capture.tasks.make_video_thumb.delay") as delay:
        assert sweep_missing_thumbs() == 1
    delay.assert_called_once_with(old.pk)


def test_sweep_missing_thumbs_is_capped(agent_session):
    for i in range(3):
        segment(agent_session, f"1/video/{i}.mp4", age=timedelta(minutes=30 + i))
    with mock.patch("capture.tasks.SWEEP_THUMBS_LIMIT", 2), mock.patch("capture.tasks.make_video_thumb.delay") as delay:
        assert sweep_missing_thumbs() == 2
    assert delay.call_count == 2


# --- screenshots ----------------------------------------------------------------------------


@pytest.fixture
def no_shot_thumbs():
    with mock.patch("capture.tasks.make_screenshot_thumb.delay") as delay:
        yield delay


def tiny_webp(path, size="1280x800"):
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=1",
         "-frames:v", "1", "-c:v", "libwebp", str(path)],
        check=True,
    )
    return path.read_bytes()


def shot(session, key, age=timedelta(0)):
    return Screenshot.objects.create(
        company=session.company, session=session, taken_at=timezone.now() - age, object_key=key, size=1,
        sha256="d" * 64,
    )


def test_screenshot_thumbnail_is_a_320px_webp(agent_session, s3, tmp_path):
    s3.put_bytes("1/screenshot/a.webp", tiny_webp(tmp_path / "in.webp"), "image/webp")
    row = shot(agent_session, "1/screenshot/a.webp")
    make_screenshot_thumb(row.pk)
    row.refresh_from_db()
    assert row.thumb_key == "1/screenshot/a.thumb.webp"
    out = tmp_path / "thumb.webp"
    s3.download_to(row.thumb_key, str(out))
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name,width,height",
         "-of", "csv=p=0", str(out)],
        check=True, capture_output=True, text=True,
    )
    assert probe.stdout.strip() == "webp,320,200"


def test_screenshot_thumbnail_skips_missing_or_done(agent_session, s3):
    make_screenshot_thumb(999999)
    row = shot(agent_session, "1/screenshot/b.webp")
    Screenshot.objects.filter(pk=row.pk).update(thumb_key="done.webp")
    make_screenshot_thumb(row.pk)  # already done: no download attempted (the object does not exist)
    row.refresh_from_db()
    assert row.thumb_key == "done.webp"


def test_screenshot_ffmpeg_is_restricted_to_a_local_webp(agent_session, s3):
    s3.put_bytes("1/screenshot/c.webp", b"not really webp", "image/webp")
    row = shot(agent_session, "1/screenshot/c.webp")

    def fake_run(args, **kw):
        with open(args[-1], "wb") as fh:
            fh.write(b"webp")

    with mock.patch("capture.tasks.subprocess.run", side_effect=fake_run) as run:
        make_screenshot_thumb(row.pk)
    args = run.call_args.args[0]
    assert args[:9] == ["ffmpeg", "-loglevel", "error", "-y", "-protocol_whitelist", "file", "-f", "webp_pipe", "-i"]
    assert args[10:] == ["-frames:v", "1", "-vf", "scale=320:-2", "-c:v", "libwebp", "-f", "webp", args[-1]]
    assert run.call_args.kwargs == {"check": True, "timeout": 60}


def test_screenshot_thumb_retries_only_transient_errors():
    assert set(make_screenshot_thumb.autoretry_for) == {ClientError, EndpointConnectionError, OSError}


def test_bad_screenshot_does_not_retry(agent_session, s3):
    s3.put_bytes("1/screenshot/bad.webp", b"garbage", "image/webp")
    row = shot(agent_session, "1/screenshot/bad.webp")
    result = make_screenshot_thumb.apply(args=[row.pk])
    assert isinstance(result.result, subprocess.CalledProcessError) and result.state == "FAILURE"


def test_sweep_missing_thumbs_includes_old_screenshots(agent_session):
    old = shot(agent_session, "1/screenshot/old.webp", age=timedelta(minutes=30))
    shot(agent_session, "1/screenshot/fresh.webp")
    done = shot(agent_session, "1/screenshot/done.webp", age=timedelta(minutes=31))
    Screenshot.objects.filter(pk=done.pk).update(thumb_key="done.thumb.webp")
    with mock.patch("capture.tasks.make_video_thumb.delay"), mock.patch(
        "capture.tasks.make_screenshot_thumb.delay"
    ) as delay:
        assert sweep_missing_thumbs() == 1
    delay.assert_called_once_with(old.pk)
