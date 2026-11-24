from alerts.models import Alert
from dashboard.scoping import scoped


def nav(request):
    """Sidebar numbers. `nav_open_alerts` is a callable, so the count query runs only when a template
    shows it (app pages), never on sign-in pages, which have no request.company."""
    if getattr(request, "company", None) is None:
        return {}
    return {"nav_open_alerts": lambda: scoped(Alert.objects.filter(acknowledged_at__isnull=True), request).count()}
