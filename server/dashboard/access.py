"""Markers read by DashboardAccessMiddleware. Apply each one as the outermost decorator."""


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
