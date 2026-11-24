"""Sign-in emails are case-insensitive: stored, looked up and throttled in one canonical form."""
from django.conf import settings


def canonical_email(value):
    return (value or "").strip().lower()


def axes_username(request, credentials=None):
    """AXES_USERNAME_CALLABLE: the lockout key, so ALICE@x and alice@x share one failure count."""
    field = settings.AXES_USERNAME_FORM_FIELD
    if credentials:
        value = credentials.get(field)
    else:
        value = getattr(request, "data", request.POST).get(field)
    return canonical_email(value) or None
