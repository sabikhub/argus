"""Reports: productivity, apps & websites, and attendance over a company-local date range.

Every function takes querysets the caller has already scoped (dashboard.scoping.scoped), so a manager's
report covers only their departments' employees. Sums run in SQL.
"""
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from django.db.models import Count, Exists, F, OuterRef, Q, Sum
from django.db.models.functions import Coalesce
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from analytics.models import DailySummary
from analytics.rollup import day_bounds
from dashboard.services.days import EARLIEST_DAY, iso_day, local_today
from dashboard.services.durations import clipped_duration
from dashboard.services.employees import productivity
from monitoring.activity import overlapping

MAX_DAYS = 92
DEFAULT_DAYS = 7
# Apps or websites per employee (or department) on the page and in the PDF. The CSV has them all.
TOP_PER_GROUP = 15
# Rows drawn in a PDF and on the page: attendance rows, or app plus website rows. The CSV has them all.
MAX_PDF_ROWS = 2000
MAX_PAGE_ROWS = 2000
KINDS = {
    "productivity": gettext_lazy("Productivity"),
    "apps": gettext_lazy("Apps & websites"),
    "attendance": gettext_lazy("Attendance"),
}
GROUPS = {"employee": gettext_lazy("By employee"), "department": gettext_lazy("By department")}
SUMMARY_FIELDS = ("productive_s", "unproductive_s", "neutral_s", "idle_s")
USAGE_FIELDS = ("app", "domain")
# (id, name) of the grouping, as seen from an ActivityEvent.
USAGE_GROUP_KEYS = {
    "employee": ("employee_id", "employee__name"),
    "department": ("employee__department_id", "employee__department__name"),
}


@dataclass(frozen=True)
class ReportQuery:
    kind: str
    start: date  # first day, inclusive
    end: date  # last day, inclusive
    group: str
    clamped: bool = False  # the asked-for range was longer than MAX_DAYS

    @property
    def days(self):
        return (self.end - self.start).days + 1

    def bounds(self, tz_name):
        """[start, end) of the whole range as UTC datetimes."""
        return day_bounds(self.start, tz_name)[0], day_bounds(self.end, tz_name)[1]

    def params(self):
        return {"kind": self.kind, "from": self.start.isoformat(), "to": self.end.isoformat(), "group": self.group}

    def filename(self, extension):
        return f"argus-{self.kind}-{self.start:%Y%m%d}-{self.end:%Y%m%d}.{extension}"


def parse_report(params, company, now=None):
    """`?kind=&from=&to=&group=`. Dates are company-local, within [EARLIEST_DAY, today], swapped when reversed,
    and cut to the last MAX_DAYS days. Defaults: productivity, the last DEFAULT_DAYS days, by employee."""
    today = local_today(company, now)
    kind = params.get("kind") if params.get("kind") in KINDS else "productivity"
    group = params.get("group") if params.get("group") in GROUPS else "employee"
    end = iso_day(params.get("to")) or today
    start = iso_day(params.get("from")) or end - timedelta(days=DEFAULT_DAYS - 1)
    start, end = (min(max(day, EARLIEST_DAY), today) for day in (start, end))
    if start > end:
        start, end = end, start
    clamped = (end - start).days + 1 > MAX_DAYS
    if clamped:
        start = end - timedelta(days=MAX_DAYS - 1)
    return ReportQuery(kind, start, end, group, clamped)


def _no_department(name):
    return name or _("No department")


def employee_labels(employees):
    """{pk: label} for employees in `employees` whose name another employee in it shares.

    The label adds the department, "Rahim (Pharmacy)", or the id when there is none, "Rahim #12". If two
    same-named employees share a department too, both get the id as well. Employees missing from the result
    are shown by their name. Built over the viewer's scope, so a name clash the viewer cannot see adds nothing.
    """
    employees = employees.order_by()
    shared = employees.values("name").annotate(n=Count("pk")).filter(n__gt=1).values("name")
    rows = list(employees.filter(name__in=shared).values_list("pk", "name", "department__name"))
    labels = {pk: f"{name} ({dept})" if dept else f"{name} #{pk}" for pk, name, dept in rows}
    seen = Counter(labels.values())
    return {pk: f"{label} #{pk}" if seen[label] > 1 else label for pk, label in labels.items()}


@dataclass(frozen=True)
class ProductivityRow:
    label: str
    employees: int
    productive_s: int
    unproductive_s: int
    neutral_s: int
    idle_s: int
    group_id: int | None = None  # the employee's or the department's pk; None for "No department" and the total

    @property
    def active_s(self):
        return self.productive_s + self.unproductive_s + self.neutral_s

    @property
    def productivity(self):
        return productivity(self.productive_s, self.unproductive_s, self.neutral_s)


def _reportable(employees, query):
    """Active employees, plus inactive ones that have a summary in the range."""
    has_time = DailySummary.objects.filter(employee=OuterRef("pk"), date__gte=query.start, date__lte=query.end)
    return employees.filter(Q(active=True) | Exists(has_time))


def productivity_rows(employees, query, labels=None):
    """One row per employee (or department), summed from DailySummary in SQL. Every reportable employee has a
    row, with zeros when nothing was recorded. `labels` ({employee pk: label}, see employee_labels) tells
    same-named employees apart."""
    labels = labels or {}
    in_range = Q(daily_summaries__date__gte=query.start, daily_summaries__date__lte=query.end)
    sums = {f: Coalesce(Sum(f"daily_summaries__{f}", filter=in_range), 0) for f in SUMMARY_FIELDS}
    employees = _reportable(employees, query)
    if query.group == "department":
        rows = (
            employees.values("department_id", "department__name")
            .annotate(n=Count("pk", distinct=True), **sums)
            .order_by(F("department__name").asc(nulls_last=True))
        )
        return [
            ProductivityRow(
                _no_department(r["department__name"]), r["n"], *(r[f] for f in SUMMARY_FIELDS), r["department_id"]
            )
            for r in rows
        ]
    rows = employees.values("pk", "name").annotate(**sums).order_by("name", "pk")
    return [
        ProductivityRow(labels.get(r["pk"], r["name"]), 1, *(r[f] for f in SUMMARY_FIELDS), r["pk"]) for r in rows
    ]


def total_row(rows):
    return ProductivityRow(
        _("Total"), sum(r.employees for r in rows), *(sum(getattr(r, f) for r in rows) for f in SUMMARY_FIELDS)
    )


@dataclass(frozen=True)
class UsageRow:
    group: str  # the employee's or the department's name (with a suffix for a shared employee name)
    label: str  # the app or the domain
    seconds: int
    group_id: int | None = None  # the employee's or the department's pk; None for "No department"


def usage_rows(events, field, query, tz_name, limit_per_group=None, labels=None):
    """Non-idle seconds per (employee or department, app or domain) over the range, each event clipped to it.
    Summed in SQL. Groups in name order (then id); within a group, largest first, at most `limit_per_group`.
    `labels` as in productivity_rows."""
    labels = labels or {}
    if field not in USAGE_FIELDS:
        raise ValueError(f"usage_rows field must be one of {USAGE_FIELDS}, not {field!r}")
    start, end = query.bounds(tz_name)
    key_id, key_name = USAGE_GROUP_KEYS[query.group]
    rows = (
        overlapping(events.filter(idle=False, employee__isnull=False), start, end)
        .exclude(**{field: ""})
        .values(key_id, key_name, field)
        .annotate(total=Sum(clipped_duration(start, end)))
        .order_by(F(key_name).asc(nulls_last=True), key_id, "-total", field)
    )
    out, shown = [], {}
    for r in rows:
        seconds = int(r["total"].total_seconds())
        group_id = r[key_id]
        if seconds <= 0 or (limit_per_group is not None and shown.get(group_id, 0) >= limit_per_group):
            continue
        shown[group_id] = shown.get(group_id, 0) + 1
        if query.group == "employee":
            group = labels.get(group_id, r[key_name])
        else:
            group = _no_department(r[key_name])
        out.append(UsageRow(group, r[field], seconds, group_id))
    return out


@dataclass(frozen=True)
class AttendanceRow:
    employee: str
    department: str
    date: date
    first: datetime
    last: datetime
    active_s: int
    idle_s: int
    employee_id: int | None = None


def attendance_rows(summaries, query, labels=None):
    """One row per employee per day with activity: first and last activity and active (non-idle) time.
    `labels` as in productivity_rows."""
    labels = labels or {}
    rows = summaries.filter(
        date__gte=query.start, date__lte=query.end, first_activity__isnull=False
    ).select_related("employee__department")
    if query.group == "department":
        rows = rows.order_by(F("employee__department__name").asc(nulls_last=True), "employee__name", "employee_id", "date")
    else:
        rows = rows.order_by("employee__name", "employee_id", "date")
    return [
        AttendanceRow(
            labels.get(s.employee_id, s.employee.name),
            s.employee.department.name if s.employee.department_id else "",
            s.date,
            s.first_activity,
            s.last_activity,
            s.productive_s + s.unproductive_s + s.neutral_s,
            s.idle_s,
            s.employee_id,
        )
        for s in rows
    ]


def report_data(query, employees, events, summaries, tz_name, limit_per_group=None):
    """What the page, the CSV and the PDF show. All three querysets must already be scoped."""
    labels = employee_labels(employees) if query.group == "employee" or query.kind == "attendance" else {}
    if query.kind == "productivity":
        rows = productivity_rows(employees, query, labels)
        return {"rows": rows, "total": total_row(rows)}
    if query.kind == "apps":
        return {
            "apps": usage_rows(events, "app", query, tz_name, limit_per_group, labels),
            "domains": usage_rows(events, "domain", query, tz_name, limit_per_group, labels),
        }
    return {"rows": attendance_rows(summaries, query, labels)}


def row_count(query, data):
    if query.kind == "apps":
        return len(data["apps"]) + len(data["domains"])
    return len(data["rows"])


def cut_rows(query, data, limit):
    """At most `limit` attendance rows, or app plus website rows together. Returns (data, whether rows were cut).

    When apps and websites must be cut, each list keeps at least half of the limit unless the other needs less.
    Productivity has one row per employee and is never cut.
    """
    if query.kind == "attendance" and len(data["rows"]) > limit:
        return {**data, "rows": data["rows"][:limit]}, True
    if query.kind == "apps":
        apps, domains = data["apps"], data["domains"]
        if len(apps) + len(domains) > limit:
            keep_apps = min(len(apps), max(limit - len(domains), limit // 2))
            return {**data, "apps": apps[:keep_apps], "domains": domains[: limit - keep_apps]}, True
    return data, False


def cut_for_pdf(query, data, limit=None):
    """The PDF draws at most MAX_PDF_ROWS rows (see cut_rows)."""
    return cut_rows(query, data, MAX_PDF_ROWS if limit is None else limit)


def hours(seconds):
    return round(seconds / 3600, 2)


def _clock(moment, tz):
    return moment.astimezone(tz).strftime("%H:%M") if moment else ""


def csv_table(query, data, tz_name):
    """(header, rows) for the CSV export. Durations are hours with two decimals; times are company-local."""
    by_department = query.group == "department"
    group = _("Department") if by_department else _("Employee")
    group_id = _("Department ID") if by_department else _("Employee ID")
    if query.kind == "productivity":
        header = [group, group_id, _("Employees")] if by_department else [group, group_id]
        header += [
            _("Productive (h)"), _("Unproductive (h)"), _("Neutral (h)"), _("Idle (h)"), _("Active (h)"),
            _("Productivity %"),
        ]
        rows = []
        for r in [*data["rows"], data["total"]]:
            cells = [r.label, r.group_id, r.employees] if by_department else [r.label, r.group_id]
            cells += [hours(r.productive_s), hours(r.unproductive_s), hours(r.neutral_s), hours(r.idle_s), hours(r.active_s)]
            cells.append("" if r.productivity is None else round(r.productivity, 1))
            rows.append(cells)
        return header, rows
    if query.kind == "apps":
        header = [group, group_id, _("Type"), _("Name"), _("Hours")]
        rows = [[r.group, r.group_id, _("Application"), r.label, hours(r.seconds)] for r in data["apps"]]
        rows += [[r.group, r.group_id, _("Website"), r.label, hours(r.seconds)] for r in data["domains"]]
        return header, rows
    tz = ZoneInfo(tz_name)
    header = [_("Employee"), _("Employee ID"), _("Department"), _("Date"), _("First activity"), _("Last activity"), _("Active (h)"), _("Idle (h)")]
    rows = [
        [r.employee, r.employee_id, r.department, r.date.isoformat(), _clock(r.first, tz), _clock(r.last, tz), hours(r.active_s), hours(r.idle_s)]
        for r in data["rows"]
    ]
    return header, rows
