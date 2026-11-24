from datetime import date
from zoneinfo import ZoneInfo

from django.utils import timezone

# Nothing older exists (Argus started in 2026). The floor also keeps day - 1 and the UTC day bounds far
# from date.min, where they would overflow.
EARLIEST_DAY = date(2020, 1, 1)


def local_today(company, now=None):
    """Today's date in the company's time zone."""
    return (now or timezone.now()).astimezone(ZoneInfo(company.timezone)).date()


def parse_day(value, company, now=None):
    """`?date=YYYY-MM-DD` within [EARLIEST_DAY, today]. Missing, malformed, future or older values give
    company-local today."""
    today = local_today(company, now)
    if not value:
        return today
    try:
        day = date.fromisoformat(value)
    except ValueError:
        return today
    return day if EARLIEST_DAY <= day <= today else today


def iso_day(value):
    """A YYYY-MM-DD string as a date, or None when it is missing or malformed."""
    try:
        return date.fromisoformat(value or "")
    except ValueError:
        return None
