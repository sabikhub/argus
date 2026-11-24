import os
import subprocess
import tempfile

from celery import shared_task

from capture import storage
from capture.models import VideoSegment


@shared_task(name="capture.tasks.make_video_thumb", autoretry_for=(Exception,), retry_backoff=True, max_retries=3)
def make_video_thumb(segment_id):
    seg = VideoSegment.objects.filter(pk=segment_id).first()
    if seg is None or seg.thumb_key:
        return
    thumb_key = seg.object_key.rsplit(".", 1)[0] + ".thumb.jpg"
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "segment.mp4")
        dst = os.path.join(tmp, "thumb.jpg")
        storage.download_to(seg.object_key, src)
        subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-y", "-i", src, "-frames:v", "1", "-vf", "scale=320:-2", dst],
            check=True,
            timeout=60,
        )
        with open(dst, "rb") as fh:
            storage.put_bytes(thumb_key, fh.read(), "image/jpeg")
    VideoSegment.objects.filter(pk=seg.pk).update(thumb_key=thumb_key)
