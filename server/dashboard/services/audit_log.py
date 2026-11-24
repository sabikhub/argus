"""The audit log viewer: filters, pages and the CSV export."""
import json
from dataclasses import dataclass
from datetime import date
from zoneinfo import ZoneInfo

from django.utils.translation import gettext_lazy as _

from analytics.rollup import day_bounds
from audit.models import AuditLog
from dashboard.services.days import EARLIEST_DAY, iso_day, local_today

PAGE_SIZE = 50
AUDIT_CSV_HEADER = [_("Time"), _("User"), _("Action"), _("Action code"), _("Target"), _("IP address"), _("Details")]


@dataclass(frozen=True)
class AuditFilters:
    action: str = ""
    user_id: int | None = None
    start: date | None = None
    end: date | None = None

    def params(self):
        return {
            "action": self.action,
            "user": self.user_id or "",
            "from": self.start.isoformat() if self.start else "",
            "to": self.end.isoformat() if self.end else "",
        }


def parse_audit_filters(params, user_ids, company, now=None):
    """Filters from GET params. Unknown actions, users outside `user_ids` and bad dates mean "any". Dates are
    company-local whole days within [EARLIEST_DAY, today], swapped when reversed."""
    action = params.get("action", "")
    try:
        user_id = int(params.get("user"))
    except (TypeError, ValueError):
        user_id = None
    today = local_today(company, now)
    start, end = (
        day if day is not None and EARLIEST_DAY <= day <= today else None
        for day in (iso_day(params.get("from")), iso_day(params.get("to")))
    )
    if start and end and start > end:
        start, end = end, start
    return AuditFilters(
        action=action if action in AuditLog.Action.values else "",
        user_id=user_id if user_id in user_ids else None,
        start=start,
        end=end,
    )


def filter_audit(rows, filters, tz_name):
    """One company's rows narrowed by `filters`, newest first."""
    if filters.action:
        rows = rows.filter(action=filters.action)
    if filters.user_id is not None:
        rows = rows.filter(user_id=filters.user_id)
    if filters.start:
        rows = rows.filter(at__gte=day_bounds(filters.start, tz_name)[0])
    if filters.end:
        rows = rows.filter(at__lt=day_bounds(filters.end, tz_name)[1])
    return rows.select_related("user").order_by("-at", "-pk")


def audit_csv_rows(rows, tz_name):
    """CSV rows, read in chunks so a long log never sits in memory at once. Times are company-local."""
    tz = ZoneInfo(tz_name)
    for row in rows.iterator(chunk_size=2000):
        yield [
            row.at.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S"),
            row.user.email if row.user else "",
            row.get_action_display(),
            row.action,
            row.target,
            row.ip or "",
            json.dumps(row.extra, ensure_ascii=False, sort_keys=True),
        ]
