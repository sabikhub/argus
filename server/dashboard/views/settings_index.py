from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_GET

from dashboard.access import company_admin_only

# (URL name, title, one line about it). Each settings section adds itself here.
SECTIONS = [
    ("dashboard:settings_rules", _("Productivity rules"), _("Which apps and websites count as productive or unproductive.")),
]  # end SECTIONS


@company_admin_only
@require_GET
def settings_home(request):
    sections = [(reverse(name), title, text) for name, title, text in SECTIONS]
    return render(request, "dashboard/settings/index.html", {"nav": "settings", "sections": sections})
