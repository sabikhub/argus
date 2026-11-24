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
