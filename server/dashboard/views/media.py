from datetime import timedelta

from django.http import Http404, HttpResponseRedirect
from django.utils import timezone
from django.views.decorators.http import require_GET

from audit.log import audit
from audit.models import AuditLog
from capture import storage
from capture.models import Screenshot, VideoSegment
from dashboard.scoping import get_scoped_or_404

PRESIGN_TTL = 300
# Shorter than the URL's lifetime, so a cached redirect never points at an expired signature.
BROWSER_CACHE_SECONDS = 240
# One playback can request the video URL more than once (a range probe, then the data). One audit row per
# viewer and segment per minute is enough to answer "who watched this, and when".
VIDEO_AUDIT_WINDOW = timedelta(seconds=60)


def _presigned(key, cache_control):
    response = HttpResponseRedirect(storage.presign_get(key, ttl=PRESIGN_TTL))
    response["Cache-Control"] = cache_control
    return response


@require_GET
def screenshot(request, pk):
    """Scoped lookup, then a 302 to a 5-minute presigned URL. The bucket itself stays private.

    - `?open=1` (the full-size lightbox): the full image, a SCREENSHOT_VIEW audit row, and `no-store`,
      so every open comes back here and is logged.
    - `?size=thumb` (the gallery grid): the 320 px thumbnail, or the full image until one exists.
    - no parameters: the full image.
    The last two write no audit row (the Screenshots tab audits the whole day once) and may be cached briefly.
    """
    shot = get_scoped_or_404(Screenshot.objects.all(), request, pk=pk)
    if request.GET.get("open") == "1":
        audit(request, AuditLog.Action.SCREENSHOT_VIEW, target=f"screenshot:{shot.pk}", employee=shot.employee_id)
        return _presigned(shot.object_key, "no-store")
    key = (shot.thumb_key or shot.object_key) if request.GET.get("size") == "thumb" else shot.object_key
    return _presigned(key, f"private, max-age={BROWSER_CACHE_SECONDS}")


@require_GET
def video(request, pk):
    """The MP4 for the player: scoped lookup, a VIDEO_VIEW audit row, then a 302 to a 5-minute presigned URL.

    `no-store`, so every new playback comes back here. A repeat within VIDEO_AUDIT_WINDOW by the same
    viewer is redirected without a second row.
    """
    seg = get_scoped_or_404(VideoSegment.objects.all(), request, pk=pk)
    target = f"video:{seg.pk}"
    recent = AuditLog.objects.filter(
        company=request.company,
        user=request.user,
        action=AuditLog.Action.VIDEO_VIEW,
        target=target,
        at__gte=timezone.now() - VIDEO_AUDIT_WINDOW,
    )
    if not recent.exists():
        audit(request, AuditLog.Action.VIDEO_VIEW, target=target, employee=seg.employee_id, monitor=seg.monitor)
    return _presigned(seg.object_key, "no-store")


@require_GET
def video_thumb(request, pk):
    """The segment's first-frame JPEG (made by capture.tasks.make_video_thumb). Not audited: it shows a
    single frame, like a gallery thumbnail. 404 until the thumbnail exists; the page shows a placeholder."""
    seg = get_scoped_or_404(VideoSegment.objects.all(), request, pk=pk)
    if not seg.thumb_key:
        raise Http404
    return _presigned(seg.thumb_key, f"private, max-age={BROWSER_CACHE_SECONDS}")
