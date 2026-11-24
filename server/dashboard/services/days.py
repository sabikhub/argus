from datetime import date
from zoneinfo import ZoneInfo

from django.utils import timezone


def local_today(company, now=None):
    """Today's date in the company's time zone."""
    return (now or timezone.now()).astimezone(ZoneInfo(company.timezone)).date()


def parse_day(value, company, now=None):
    """`?date=YYYY-MM-DD`. Missing, malformed or future values give company-local today."""
    today = local_today(company, now)
    if not value:
        return today
    try:
        day = date.fromisoformat(value)
    except ValueError:
        return today
    return min(day, today)
