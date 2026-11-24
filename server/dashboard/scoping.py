"""The one way dashboard code reads tenant rows.

Every query is scope_for_user(qs, user).filter(company=request.company): role scoping (managers see
their departments only), then the company being worked in. Anything outside that is a 404.
"""
from django.shortcuts import get_object_or_404

from accounts.models import Role
from companies.models import Company, Department
from companies.tenancy import scope_for_user

SESSION_COMPANY_KEY = "dashboard_company_id"


def resolve_company(request):
    """Company users work in their own company; super admins in the one chosen at /app/switch-company."""
    user = request.user
    if user.role == Role.SUPER_ADMIN:
        company_id = request.session.get(SESSION_COMPANY_KEY)
        return Company.objects.filter(pk=company_id).first() if company_id else None
    return user.company if user.company_id else None


def set_company(request, company):
    request.session[SESSION_COMPANY_KEY] = company.pk
    request.company = company


def scoped(queryset, request):
    return scope_for_user(queryset, request.user).filter(company=request.company)


def get_scoped_or_404(queryset, request, **lookup):
    return get_object_or_404(scoped(queryset, request), **lookup)


def departments_for(request):
    """Departments the viewer may filter by: all of the company's, or a manager's own."""
    departments = Department.objects.filter(company=request.company)
    if request.user.role == Role.MANAGER:
        departments = departments.filter(pk__in=request.user.managed_departments.values("pk"))
    return departments.order_by("name")
