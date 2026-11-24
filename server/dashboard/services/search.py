"""Search page: read the form, run monitoring.search.search() in the current company, label the hits."""
from dataclasses import dataclass
from datetime import date

from analytics.rollup import day_bounds
from dashboard.services.days import EARLIEST_DAY
from monitoring.search import KINDS, search

LIMIT = 50
MAX_QUERY = 200


@dataclass(frozen=True)
class SearchForm:
    q: str
    kind: str  # "", "screen" or "keys"
    employee_id: int | None
    date_from: date | None
    date_to: date | None

    @property
    def kinds(self):
        return (self.kind,) if self.kind else KINDS

    def audit_extra(self):
        return {
            "q": self.q,
            "kind": self.kind,
            "employee": self.employee_id,
            "from": self.date_from.isoformat() if self.date_from else None,
            "to": self.date_to.isoformat() if self.date_to else None,
        }


def _day(value, today):
    try:
        day = date.fromisoformat(value or "")
    except ValueError:
        return None
    return day if EARLIEST_DAY <= day <= today else None


def parse_search(params, employee_ids, today):
    """The form from GET params. Unknown kinds, employees outside `employee_ids` and bad or future dates
    are dropped; reversed dates are swapped."""
    q = (params.get("q") or "").strip()[:MAX_QUERY]
    kind = params.get("kind") if params.get("kind") in KINDS else ""
    try:
        employee_id = int(params.get("employee"))
    except (TypeError, ValueError):
        employee_id = None
    if employee_id not in employee_ids:
        employee_id = None
    date_from, date_to = _day(params.get("from"), today), _day(params.get("to"), today)
    if date_from and date_to and date_from > date_to:
        date_from, date_to = date_to, date_from
    return SearchForm(q, kind, employee_id, date_from, date_to)


@dataclass(frozen=True)
class Result:
    hit: object  # monitoring.search.SearchHit
    employee_name: str

    @property
    def video_t(self):
        return int(self.hit.video_offset_s or 0)


def run_search(user, company, form, names):
    """The newest LIMIT hits for the form, in `company`. `names` maps the viewer's employee ids to names."""
    if not form.q:
        return []
    start = day_bounds(form.date_from, company.timezone)[0] if form.date_from else None
    end = day_bounds(form.date_to, company.timezone)[1] if form.date_to else None
    hits = search(
        user, form.q, kinds=form.kinds, company_id=company.pk, employee_id=form.employee_id, start=start, end=end,
        limit=LIMIT,
    )
    return [Result(hit, names.get(hit.employee_id, "")) for hit in hits]
