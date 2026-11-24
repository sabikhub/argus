from audit.ip import client_ip
from audit.models import AuditLog


def audit(request, action, target="", **extra):
    """Append one AuditLog row for this request. `extra` must be JSON-serialisable.

    The company is request.company (set by the dashboard middleware) or else the user's own company.
    """
    user = getattr(request, "user", None)
    if user is not None and not user.is_authenticated:
        user = None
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
