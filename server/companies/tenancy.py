from django.db import models


class TenantModel(models.Model):
    """Base for every row that belongs to one client company.

    Subclasses may set EMPLOYEE_PATH to let managers be scoped to their
    departments: "" means the model *is* the employee, "employee" means the
    model has an `employee` FK, None means no employee scoping.
    """

    EMPLOYEE_PATH = None

    company = models.ForeignKey("companies.Company", on_delete=models.CASCADE, related_name="+")

    class Meta:
        abstract = True


def scope_for_user(queryset, user):
    """Limit a tenant queryset to what `user` may see. The single source of truth for tenant isolation."""
    if user is None or not getattr(user, "is_authenticated", False):
        return queryset.none()
    role = getattr(user, "role", None)
    if role == "super_admin":
        return queryset
    if role not in ("company_admin", "manager") or getattr(user, "company_id", None) is None:
        return queryset.none()
    queryset = queryset.filter(company_id=user.company_id)
    if role == "manager":
        path = getattr(queryset.model, "EMPLOYEE_PATH", None)
        if path is not None:
            lookup = f"{path}__department__in" if path else "department__in"
            queryset = queryset.filter(**{lookup: user.managed_departments.all()})
    return queryset
