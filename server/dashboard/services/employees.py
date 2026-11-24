from dataclasses import dataclass

from dashboard.services.presence import Presence, presence_for


@dataclass(frozen=True)
class EmployeeRow:
    employee: object
    presence: Presence
    active_s: int
    productivity: float | None


def productivity(productive_s, unproductive_s, neutral_s):
    """productive / (productive + unproductive + neutral) as a percentage, or None when there is no active time."""
    total = productive_s + unproductive_s + neutral_s
    return productive_s * 100 / total if total else None


def employee_rows(employees, summaries, now=None):
    """One row per employee, in order. `employees` and `summaries` (one day) must already be scoped."""
    presences = presence_for(employees, now)
    by_employee = {s.employee_id: s for s in summaries.filter(employee_id__in=[p.employee.pk for p in presences])}
    rows = []
    for p in presences:
        s = by_employee.get(p.employee.pk)
        prod, unprod, neutral = (s.productive_s, s.unproductive_s, s.neutral_s) if s else (0, 0, 0)
        rows.append(EmployeeRow(p.employee, p, prod + unprod + neutral, productivity(prod, unprod, neutral)))
    return rows
