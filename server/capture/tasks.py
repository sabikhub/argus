import os
import subprocess
import tempfile
from datetime import timedelta

from botocore.exceptions import ClientError, EndpointConnectionError
from celery import shared_task
from django.utils import timezone

from capture import storage
from capture.models import Screenshot, VideoSegment

SWEEP_THUMBS_MIN_AGE = timedelta(minutes=10)
SWEEP_THUMBS_LIMIT = 500


# Retry only transient storage/IO failures. A CalledProcessError (ffmpeg rejected the file) or a
# TimeoutExpired will fail the same way again, so it must not retry.
@shared_task(
    name="capture.tasks.make_video_thumb",
    autoretry_for=(ClientError, EndpointConnectionError, OSError),
    retry_backoff=True,
    max_retries=3,
)
def make_video_thumb(segment_id):
    seg = VideoSegment.objects.filter(pk=segment_id).first()
    if seg is None or seg.thumb_key:
        return
    thumb_key = seg.object_key.rsplit(".", 1)[0] + ".thumb.jpg"
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "segment.mp4")
        dst = os.path.join(tmp, "thumb.jpg")
        storage.download_to(seg.object_key, src)
        # The file is agent-supplied: force the mp4 demuxer and forbid every protocol but local files,
        # so a crafted container cannot make ffmpeg open URLs or other inputs.
        subprocess.run(
            [
                "ffmpeg", "-loglevel", "error", "-y", "-protocol_whitelist", "file", "-f", "mp4", "-i", src,
                "-frames:v", "1", "-vf", "scale=320:-2", dst,
            ],
            check=True,
            timeout=60,
        )
        with open(dst, "rb") as fh:
            storage.put_bytes(thumb_key, fh.read(), "image/jpeg")
    VideoSegment.objects.filter(pk=seg.pk).update(thumb_key=thumb_key)


SCREENSHOT_THUMB_WIDTH = 320


# Same retry policy as make_video_thumb: transient storage/IO errors only.
@shared_task(
    name="capture.tasks.make_screenshot_thumb",
    autoretry_for=(ClientError, EndpointConnectionError, OSError),
    retry_backoff=True,
    max_retries=3,
)
def make_screenshot_thumb(screenshot_id):
    """A SCREENSHOT_THUMB_WIDTH px wide WebP next to the original, for the gallery grid."""
    shot = Screenshot.objects.filter(pk=screenshot_id).first()
    if shot is None or shot.thumb_key:
        return
    thumb_key = shot.object_key.rsplit(".", 1)[0] + ".thumb.webp"
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "shot.webp")
        dst = os.path.join(tmp, "thumb.webp")
        storage.download_to(shot.object_key, src)
        # Agent-supplied bytes: force the WebP demuxer and allow only local files (as for video).
        subprocess.run(
            [
                "ffmpeg", "-loglevel", "error", "-y", "-protocol_whitelist", "file", "-f", "webp_pipe", "-i", src,
                "-frames:v", "1", "-vf", f"scale={SCREENSHOT_THUMB_WIDTH}:-2", "-c:v", "libwebp", "-f", "webp", dst,
            ],
            check=True,
            timeout=60,
        )
        with open(dst, "rb") as fh:
            storage.put_bytes(thumb_key, fh.read(), "image/webp")
    Screenshot.objects.filter(pk=shot.pk).update(thumb_key=thumb_key)


@shared_task(name="capture.tasks.sweep_missing_thumbs")
def sweep_missing_thumbs():
    """Re-enqueue video and screenshot thumbnails that were never made (broker outage, worker crash).

    At most SWEEP_THUMBS_LIMIT of each kind per run. Returns how many were enqueued.
    """
    cutoff = timezone.now() - SWEEP_THUMBS_MIN_AGE
    jobs = (
        (VideoSegment.objects.filter(thumb_key="", end__lt=cutoff).order_by("end"), make_video_thumb),
        (Screenshot.objects.filter(thumb_key="", taken_at__lt=cutoff).order_by("taken_at"), make_screenshot_thumb),
    )
    total = 0
    for rows, task in jobs:
        ids = list(rows.values_list("pk", flat=True)[:SWEEP_THUMBS_LIMIT])
        for pk in ids:
            task.delay(pk)
        total += len(ids)
    return total
