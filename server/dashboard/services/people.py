"""Employees and departments on the settings pages."""
from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from accounts.models import User
from companies.models import Department
from dashboard.services.recompute import mark_recent_days_dirty
from monitoring.models import Employee

DEPARTMENT_TAKEN = _("There is already a department with this name.")


def _tidy(name):
    return " ".join((name or "").split())


class EmployeeForm(forms.ModelForm):
    class Meta:
        model = Employee
        fields = ["name", "department", "manager", "active"]
        labels = {"name": _("Name"), "department": _("Department"), "manager": _("Manager"), "active": _("Active")}
        help_texts = {
            "manager": _("The dashboard user responsible for this employee."),
            "active": _("Inactive employees leave the overview and the employee list. Their data is kept."),
        }

    def __init__(self, company, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["department"].queryset = Department.objects.filter(company=company).order_by("name")
        self.fields["department"].empty_label = _("No department")
        self.fields["manager"].queryset = User.objects.filter(company=company, is_active=True).order_by("email")
        self.fields["manager"].empty_label = _("No manager")

    def clean_name(self):
        return _tidy(self.cleaned_data["name"])


def employee_fields(employee):
    """The employee as audit `extra`."""
    return {
        "name": employee.name,
        "department": employee.department_id,
        "manager": employee.manager_id,
        "active": employee.active,
    }


def save_employee(form, company):
    """Save a valid EmployeeForm. Productivity rules can differ per department, so moving an existing employee
    to another department recomputes their last 31 days."""
    moved = form.instance.pk is not None and "department" in form.changed_data
    employee = form.save()
    if moved:
        mark_recent_days_dirty(company, employee_ids=[employee.pk])
    return employee


class DepartmentForm(forms.ModelForm):
    class Meta:
        model = Department
        fields = ["name"]
        labels = {"name": _("Name")}

    def __init__(self, company, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.company = company

    def clean_name(self):
        """Names are unique per company, ignoring case and extra spaces."""
        name = _tidy(self.cleaned_data["name"])
        clash = Department.objects.filter(company=self.company, name__iexact=name)
        if self.instance.pk:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise ValidationError(DEPARTMENT_TAKEN)
        return name
