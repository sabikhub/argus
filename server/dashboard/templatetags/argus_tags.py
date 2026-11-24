from django import template
from django.utils.translation import gettext as _

register = template.Library()


@register.filter
def hm(seconds):
    """Seconds as "3h 05m", or "12m" under an hour. Empty or negative gives "0m"."""
    try:
        total = max(int(seconds or 0), 0)
    except (TypeError, ValueError):
        return ""
    hours, rest = divmod(total, 3600)
    mins = rest // 60
    if hours:
        return _("%(hours)dh %(minutes)02dm") % {"hours": hours, "minutes": mins}
    return _("%(minutes)dm") % {"minutes": mins}


@register.filter
def pct(value):
    """A percentage rounded to a whole number, or an em dash when there was nothing to divide."""
    if value is None:
        return "—"
    return f"{round(value)}%"


@register.filter
def minutes(delta):
    """Whole minutes in a timedelta (the lockout page shows the cool-off)."""
    try:
        return int(delta.total_seconds() // 60)
    except AttributeError:
        return ""
