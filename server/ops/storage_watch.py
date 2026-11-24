from django.conf import settings
from django.core.cache import cache
from django.core.mail import send_mail
from django.db.models import Sum
from django.utils import timezone

from accounts.models import Role, User
from capture.models import Screenshot, VideoSegment

ALERT_CACHE_KEY = "argus:storage-alert-sent"
ALERT_REPEAT_SECONDS = 6 * 3600
# The last measurement, {used_bytes, ratio, at}, for the health page, which must not sum the media tables itself.
# The watch runs hourly; after a day without a run the page says "not measured yet" again.
USAGE_CACHE_KEY = "argus:storage-usage"
USAGE_CACHE_SECONDS = 24 * 3600


def storage_used_bytes():
    return sum(m.objects.aggregate(total=Sum("size"))["total"] or 0 for m in (Screenshot, VideoSegment))


def check_storage():
    """Email super admins (at most every 6 h) when media usage passes the alert ratio. Returns the usage ratio.

    The 6 h suppression starts only once an email has actually gone out: a failed send, or no
    super admin to send to, leaves the next hourly run free to try again.
    """
    used = storage_used_bytes()
    ratio = used / settings.ARGUS_STORAGE_CAPACITY_BYTES
    cache.set(USAGE_CACHE_KEY, {"used_bytes": used, "ratio": ratio, "at": timezone.now()}, USAGE_CACHE_SECONDS)
    if ratio < settings.ARGUS_STORAGE_ALERT_RATIO or cache.get(ALERT_CACHE_KEY):
        return ratio
    recipients = list(User.objects.filter(role=Role.SUPER_ADMIN, is_active=True).values_list("email", flat=True))
    if not recipients:
        return ratio
    send_mail(
        subject=f"[Argus] Storage {ratio:.0%} full",
        message=(
            f"Media storage is at {used / 1024**3:.1f} GB of "
            f"{settings.ARGUS_STORAGE_CAPACITY_BYTES / 1024**3:.0f} GB ({ratio:.0%}).\n"
            "Add disk space or shorten video retention."
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=recipients,
    )
    cache.set(ALERT_CACHE_KEY, 1, ALERT_REPEAT_SECONDS)
    return ratio
