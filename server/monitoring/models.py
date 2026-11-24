from django.conf import settings
from django.db import models

from companies.tenancy import TenantModel


class Employee(TenantModel):
    EMPLOYEE_PATH = ""

    name = models.CharField(max_length=200)
    department = models.ForeignKey(
        "companies.Department", null=True, blank=True, on_delete=models.SET_NULL, related_name="employees"
    )
    manager = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="direct_reports"
    )
    active = models.BooleanField(default=True)

    def __str__(self):
        return self.name
