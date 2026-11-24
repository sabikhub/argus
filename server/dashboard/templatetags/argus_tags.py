import json
import re

from django import template
from django.utils.html import escape
from django.utils.safestring import mark_safe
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


_MARKED = re.compile("«([^«»]*)»")


@register.filter
def snippet(text):
    """A search headline as HTML: the whole text is escaped first, then each «match» pair becomes
    <mark>match</mark>. The text was typed or shown on the monitored PC, so escaping must come before any
    markup is added. A lone « or » stays as text."""
    return mark_safe(_MARKED.sub(r"<mark>\1</mark>", escape(text or "")))


@register.filter
def json_text(value):
    """A JSON value as compact, sorted text for a table cell. It is plain text: autoescape still applies."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True)
