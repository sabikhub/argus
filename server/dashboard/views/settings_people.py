from django.contrib import messages
from django.db.models import BooleanField, Count, ExpressionWrapper, Q
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from audit.log import audit
from audit.models import AuditLog
from companies.models import Department
from dashboard.access import company_admin_only
from dashboard.scoping import get_scoped_or_404, scoped
from dashboard.services.people import DEPARTMENT_TAKEN, DepartmentForm, EmployeeForm, employee_fields, save_employee
from dashboard.services.saving import save_unique
from monitoring.models import Employee, WindowsAccount
from monitoring.services import map_windows_account


def _changed(request, target, section, op, **extra):
    audit(request, AuditLog.Action.SETTINGS_CHANGE, target=target, section=section, op=op, **extra)


# Windows accounts


@company_admin_only
@require_GET
def windows_accounts(request):
    """Unmapped accounts first, so new sign-ins are easy to spot."""
    mapped = ExpressionWrapper(Q(employee__isnull=False), output_field=BooleanField())
    accounts = (
        scoped(WindowsAccount.objects.select_related("employee"), request)
        .annotate(mapped=mapped)
        .order_by("mapped", "username", "pk")
    )
    employees = scoped(Employee.objects.filter(active=True), request).order_by("name")
    context = {"nav": "settings", "accounts": accounts, "employees": employees}
    return render(request, "dashboard/settings/windows_accounts.html", context)


def _chosen_employee(request):
    """The employee picked in the form: None for "not mapped", else one in scope (anything else is a 404)."""
    value = request.POST.get("employee", "")
    if not value:
        return None
    try:
        pk = int(value)
    except ValueError:
        raise Http404
    return get_scoped_or_404(Employee.objects.all(), request, pk=pk)


def _who(employee):
    return {"employee": employee.pk if employee else None, "name": employee.name if employee else ""}


@company_admin_only
@require_POST
def windows_account_map(request, pk):
    account = get_scoped_or_404(WindowsAccount.objects.select_related("employee", "company"), request, pk=pk)
    employee = _chosen_employee(request)
    before = account.employee
    if (employee.pk if employee else None) == account.employee_id:
        messages.info(request, _("Nothing changed."))
        return redirect("dashboard:settings_windows_accounts")
    map_windows_account(account, employee)
    audit(
        request, AuditLog.Action.WINDOWS_ACCOUNT_MAP, target=f"windows_account:{account.pk}", sid=account.sid,
        account=str(account), before=_who(before), **_who(employee),
    )
    if employee is None:
        messages.success(request, _("%(account)s is no longer mapped.") % {"account": account})
    else:
        messages.success(
            request,
            _("%(account)s now belongs to %(name)s. Its earlier activity moved too, and summaries are recalculated.")
            % {"account": account, "name": employee.name},
        )
    return redirect("dashboard:settings_windows_accounts")


# Employees


@company_admin_only
@require_GET
def employee_list(request):
    employees = (
        scoped(Employee.objects.select_related("department", "manager"), request)
        .annotate(account_count=Count("windows_accounts"))
        .order_by("-active", "name", "pk")
    )
    return render(request, "dashboard/settings/employees.html", {"nav": "settings", "employees": employees})


def _employee_form(request, employee):
    creating = employee.pk is None
    before = None if creating else employee_fields(employee)
    form = EmployeeForm(request.company, request.POST or None, instance=employee)
    if request.method == "POST" and form.is_valid():
        employee = save_employee(form, request.company)
        history = {"op": "create"} if creating else {"op": "update", "before": before}
        _changed(request, f"employee:{employee.pk}", "employees", **history, **employee_fields(employee))
        messages.success(request, _("%(name)s saved.") % {"name": employee.name})
        return redirect("dashboard:settings_employees")
    context = {"nav": "settings", "form": form, "subject": None if creating else employee}
    return render(request, "dashboard/settings/employee_form.html", context)


@company_admin_only
@require_http_methods(["GET", "POST"])
def employee_new(request):
    return _employee_form(request, Employee(company=request.company))


@company_admin_only
@require_http_methods(["GET", "POST"])
def employee_edit(request, pk):
    return _employee_form(request, get_scoped_or_404(Employee.objects.all(), request, pk=pk))


# Departments


@company_admin_only
@require_http_methods(["GET", "POST"])
def department_list(request):
    """The departments, and a form to add one."""
    form = DepartmentForm(request.company, request.POST or None, instance=Department(company=request.company))
    if request.method == "POST" and form.is_valid():
        department = save_unique(form, "name", DEPARTMENT_TAKEN)
        if department is not None:
            _changed(request, f"department:{department.pk}", "departments", "create", name=department.name)
            messages.success(request, _("%(name)s added.") % {"name": department.name})
            return redirect("dashboard:settings_departments")
    departments = (
        scoped(Department.objects.all(), request)
        .annotate(staff=Count("employees", distinct=True), manager_count=Count("managers", distinct=True))
        .order_by("name")
    )
    return render(request, "dashboard/settings/departments.html", {"nav": "settings", "form": form, "departments": departments})


@company_admin_only
@require_http_methods(["GET", "POST"])
def department_edit(request, pk):
    department = get_scoped_or_404(Department.objects.all(), request, pk=pk)
    before = department.name
    form = DepartmentForm(request.company, request.POST or None, instance=department)
    if request.method == "POST" and form.is_valid() and save_unique(form, "name", DEPARTMENT_TAKEN) is not None:
        _changed(request, f"department:{department.pk}", "departments", "rename", before=before, name=department.name)
        messages.success(request, _("Department renamed."))
        return redirect("dashboard:settings_departments")
    context = {"nav": "settings", "form": form, "department": department}
    return render(request, "dashboard/settings/department_form.html", context)


@company_admin_only
@require_POST
def department_delete(request, pk):
    """Refused while employees are in it: they must be moved first, on purpose."""
    department = get_scoped_or_404(Department.objects.all(), request, pk=pk)
    staff = scoped(Employee.objects.filter(department=department), request).count()
    if staff:
        messages.error(
            request,
            ngettext(
                "%(name)s still has %(n)d employee. Move them to another department first.",
                "%(name)s still has %(n)d employees. Move them to another department first.",
                staff,
            )
            % {"name": department.name, "n": staff},
        )
        return redirect("dashboard:settings_departments")
    _changed(request, f"department:{department.pk}", "departments", "delete", name=department.name)
    department.delete()
    messages.success(request, _("Department deleted."))
    return redirect("dashboard:settings_departments")
