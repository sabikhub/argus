from django.http import HttpResponseRedirect
from django.views.decorators.http import require_GET

from audit.log import audit
from audit.models import AuditLog
from capture import storage
from capture.models import Screenshot
from dashboard.scoping import get_scoped_or_404

PRESIGN_TTL = 300
# Shorter than the URL's lifetime, so a cached redirect never points at an expired signature.
BROWSER_CACHE_SECONDS = 240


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
        response = HttpResponseRedirect(storage.presign_get(shot.object_key, ttl=PRESIGN_TTL))
        response["Cache-Control"] = "no-store"
        return response
    key = (shot.thumb_key or shot.object_key) if request.GET.get("size") == "thumb" else shot.object_key
    response = HttpResponseRedirect(storage.presign_get(key, ttl=PRESIGN_TTL))
    response["Cache-Control"] = f"private, max-age={BROWSER_CACHE_SECONDS}"
    return response
