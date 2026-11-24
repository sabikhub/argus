from django.db.models import Q

from analytics.models import Category, ProductivityRule


class Classifier:
    """Classify (app, domain) pairs for one employee's department.

    Precedence: department rules before company rules; within each, the most specific domain suffix,
    then the app name. Anything unmatched is neutral.
    """

    def __init__(self, company_id, department_id):
        rules = ProductivityRule.objects.filter(company_id=company_id).filter(
            Q(department__isnull=True) | Q(department_id=department_id)
        )
        self._department = {}
        self._company = {}
        for r in rules:
            target = self._department if r.department_id else self._company
            target[(r.match_type, r.pattern)] = r.category

    def classify(self, app, domain):
        domain = (domain or "").strip().lower().rstrip(".")
        app = (app or "").lower()
        labels = domain.split(".") if domain else []
        for table in (self._department, self._company):
            for i in range(len(labels)):
                category = table.get(("domain", ".".join(labels[i:])))
                if category:
                    return category
            if app:
                category = table.get(("app", app))
                if category:
                    return category
        return Category.NEUTRAL
