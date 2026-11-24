from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_GET

from dashboard.access import company_admin_only

# (URL name, title, one line about it). Each settings section adds itself here.
SECTIONS = [
    ("dashboard:settings_rules", _("Productivity rules"), _("Which apps and websites count as productive or unproductive.")),
    ("dashboard:settings_capture", _("Capture and privacy"), _("Screenshots, video, private apps and sites, stealth mode.")),
    ("dashboard:settings_retention", _("Retention"), _("How long recordings and other data are kept.")),
    ("dashboard:settings_uninstall", _("Uninstall password"), _("The password needed to remove Argus from a PC.")),
    ("dashboard:settings_devices", _("PCs"), _("Monitored PCs, their health, and revoking one.")),
    ("dashboard:settings_tokens", _("Enrolment tokens"), _("Tokens that let a new PC join.")),
    ("dashboard:settings_windows_accounts", _("Windows accounts"), _("Which employee each Windows sign-in belongs to.")),
    ("dashboard:settings_employees", _("Employees"), _("Names, departments, managers, and who is active.")),
    ("dashboard:settings_departments", _("Departments"), _("Departments, for rules, reports and managers.")),
    ("dashboard:settings_users", _("Users and roles"), _("Who can use this dashboard, and what they see.")),
    ("dashboard:settings_audit", _("Audit log"), _("Who viewed or changed what, and when.")),
]  # end SECTIONS


@company_admin_only
@require_GET
def settings_home(request):
    sections = [(reverse(name), title, text) for name, title, text in SECTIONS]
    return render(request, "dashboard/settings/index.html", {"nav": "settings", "sections": sections})
