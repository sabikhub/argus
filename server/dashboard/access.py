"""Markers read by DashboardAccessMiddleware. Apply each one as the outermost decorator."""

from functools import wraps

from django.http import Http404

from accounts.models import Role


def public(view):
    """No sign-in needed (the sign-in page)."""
    view.dashboard_public = True
    return view


def otp_step(view):
    """Reachable when signed in but before the second factor. Needs no company."""
    view.dashboard_otp_step = True
    view.dashboard_no_company = True
    return view


def no_company(view):
    """Fully signed in, but runs before a company is chosen."""
    view.dashboard_no_company = True
    return view


def is_company_admin(user):
    """Company admins, and super admins working in a company. Managers are not."""
    return getattr(user, "role", None) in (Role.COMPANY_ADMIN, Role.SUPER_ADMIN)


def company_admin_only(view):
    """A normal decorator, not a marker: anyone else gets a 404, like any object outside their scope."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not is_company_admin(request.user):
            raise Http404
        return view(request, *args, **kwargs)

    return wrapper


def super_admin_only(view):
    """The super-admin console. Anyone else gets a 404, and it runs with no company chosen.

    Apply it as the outermost decorator: the wrapper carries the dashboard_no_company marker that
    DashboardAccessMiddleware reads.
    """

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if getattr(request.user, "role", None) != Role.SUPER_ADMIN:
            raise Http404
        return view(request, *args, **kwargs)

    wrapper.dashboard_no_company = True
    return wrapper
