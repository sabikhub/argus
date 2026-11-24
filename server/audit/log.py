from audit.ip import client_ip
from audit.models import AuditLog


def audit(request, action, target="", *, actor=None, company=None, **extra):
    """Append one AuditLog row for this request. `extra` must be JSON-serialisable.

    The user is `actor` when given (someone setting a password from an emailed link is not signed in),
    else request.user. The company is `company` when given (the super-admin console runs with no company
    chosen), else request.company (set by the dashboard middleware), else the user's own company.
    """
    user = actor if actor is not None else getattr(request, "user", None)
    if user is not None and not user.is_authenticated:
        user = None
    if company is None:
        company = getattr(request, "company", None)
    company_id = company.pk if company is not None else getattr(user, "company_id", None)
    return AuditLog.objects.create(
        company_id=company_id,
        user=user,
        action=action,
        target=str(target)[:255],
        ip=client_ip(request),
        extra=extra,
    )
