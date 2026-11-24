import re

import pytest
from django.contrib.staticfiles import finders
from django.template.loader import get_template
from django.urls import reverse

from audit.models import AuditLog
from dashboard.tests.helpers import (
    PASSWORD,
    add_alert,
    add_device,
    add_productivity_rule,
    add_token,
    make_staff,
)

pytestmark = pytest.mark.django_db
VIEWPORT = b'<meta name="viewport" content="width=device-width, initial-scale=1">'
EMPLOYEE_PAGES = ["dashboard:employee_timeline", "dashboard:employee_activity", "dashboard:employee_screenshots"]


def test_sign_in_and_setup_pages_are_mobile_ready(client, company_admin):
    assert VIEWPORT in client.get("/app/login").content
    client.post("/app/login", {"username": company_admin.email, "password": PASSWORD})
    assert VIEWPORT in client.get("/app/2fa/setup").content


def test_company_picker_is_mobile_ready(super_client, company):
    assert VIEWPORT in super_client.get("/app/switch-company").content


@pytest.mark.parametrize("name", ["dashboard:overview", "dashboard:employees"] + EMPLOYEE_PAGES)
def test_app_pages_have_viewport_and_an_accessible_menu_button(admin_client, world, name):
    url = reverse(name, args=[world.rahim.pk]) if name in EMPLOYEE_PAGES else reverse(name)
    html = admin_client.get(url).content
    assert VIEWPORT in html
    assert b'data-nav-toggle aria-controls="sidebar" aria-expanded="false"' in html


def test_employee_list_uses_card_tables(admin_client, world):
    assert b'class="table stack"' in admin_client.get(reverse("dashboard:employees")).content


def test_employee_name_links_are_tap_targets(admin_client, world):
    html = admin_client.get(reverse("dashboard:employees")).content.decode()
    assert f'<a class="cell-link" href="/app/employees/{world.rahim.pk}/">Rahim</a>' in html


MENU_BUTTON = b'data-nav-toggle aria-controls="sidebar" aria-expanded="false"'
PLAN_4B_EMPLOYEE_PAGES = ["dashboard:employee_recordings", "dashboard:employee_keystrokes"]
PLAN_4B_PAGES = ["dashboard:search", "dashboard:alerts", "dashboard:alert_rules"]
PLAN_4B_TEMPLATES = [
    "dashboard/employees/recordings.html", "dashboard/employees/keystrokes.html", "dashboard/employees/timeline.html",
    "dashboard/search.html", "dashboard/alerts/list.html", "dashboard/alerts/detail.html", "dashboard/alerts/_ack.html",
    "dashboard/alerts/rules.html", "dashboard/alerts/rule_type.html", "dashboard/alerts/rule_form.html",
    "dashboard/partials/field.html", "dashboard/partials/lightbox.html",
]
# A `width:` in px (min-width and max-width are fine: they never force the page wider).
FIXED_WIDTH = re.compile(r"(?<![-\w])width:\s*\d+(?:\.\d+)?px")


def _css():
    with open(finders.find("dashboard/argus.css"), encoding="utf-8") as fh:
        return fh.read()


@pytest.mark.parametrize("name", PLAN_4B_EMPLOYEE_PAGES + PLAN_4B_PAGES)
def test_plan_4b_pages_have_viewport_and_the_menu_button(admin_client, world, name):
    url = reverse(name, args=[world.rahim.pk]) if name in PLAN_4B_EMPLOYEE_PAGES else reverse(name)
    html = admin_client.get(url).content
    assert VIEWPORT in html and MENU_BUTTON in html


def test_alert_detail_and_rule_forms_are_mobile_ready(admin_client, world):
    alert = add_alert(world.rahim)
    for url in (f"/app/alerts/{alert.pk}", "/app/alerts/rules/new", "/app/alerts/rules/new?type=device_offline"):
        html = admin_client.get(url).content
        assert VIEWPORT in html and MENU_BUTTON in html, url


def test_plan_4b_tables_collapse_to_cards(admin_client, world):
    add_alert(world.rahim)
    for url in ("/app/alerts", "/app/alerts/rules"):
        assert b'class="table stack"' in admin_client.get(url).content, url


def test_plan_4b_css_sets_no_fixed_pixel_widths():
    css = _css()
    assert FIXED_WIDTH.findall(css[css.index("/* Plan 4b.") :]) == []


def test_plan_4b_templates_set_no_inline_pixel_widths():
    for name in PLAN_4B_TEMPLATES:
        with open(get_template(name).origin.name, encoding="utf-8") as fh:
            for style in re.findall(r'style="([^"]*)"', fh.read()):
                assert not FIXED_WIDTH.search(style), (name, style)


def test_player_is_full_width_and_the_event_strip_scrolls_inside_itself():
    css = _css()
    assert ".video { display: block; width: 100%;" in css
    strip = re.search(r"\.event-strip \{([^}]*)\}", css).group(1)
    assert "overflow-x: auto" in strip and "max-width: 100%" in strip
    assert "overflow-x: hidden" in re.search(r"\nbody \{([^}]*)\}", css).group(1)
    assert "min-height: var(--tap)" in re.search(r"\.check \{([^}]*)\}", css).group(1)


PLAN_4C_ADMIN_PAGES = [
    "/app/reports", "/app/reports?kind=apps", "/app/reports?kind=attendance", "/app/settings/",
    "/app/settings/productivity", "/app/settings/capture", "/app/settings/retention", "/app/settings/uninstall-password",
    "/app/settings/devices", "/app/settings/tokens", "/app/settings/windows-accounts", "/app/settings/employees",
    "/app/settings/employees/new", "/app/settings/departments", "/app/settings/users", "/app/settings/users/invite",
    "/app/settings/audit", "/app/account/password",
]
PLAN_4C_CONSOLE_PAGES = ["/app/superadmin/", "/app/superadmin/companies/new", "/app/superadmin/health"]
PLAN_4C_AUTH_PAGES = ["/app/password/forgot", "/app/password/forgot/sent"]
PLAN_4C_TEMPLATES = [
    "dashboard/reports/page.html", "dashboard/reports/_productivity.html", "dashboard/reports/_productivity_row.html",
    "dashboard/reports/_usage.html", "dashboard/reports/_attendance.html", "dashboard/partials/form_fields.html",
    "dashboard/settings/_back.html", "dashboard/settings/index.html", "dashboard/settings/rules.html",
    "dashboard/settings/rule_form.html", "dashboard/settings/capture.html", "dashboard/settings/retention.html",
    "dashboard/settings/uninstall.html", "dashboard/settings/devices.html", "dashboard/settings/tokens.html",
    "dashboard/settings/token_issued.html", "dashboard/settings/windows_accounts.html",
    "dashboard/settings/employees.html", "dashboard/settings/employee_form.html", "dashboard/settings/departments.html",
    "dashboard/settings/department_form.html", "dashboard/settings/users.html", "dashboard/settings/user_invite.html",
    "dashboard/settings/user_form.html", "dashboard/settings/audit.html", "dashboard/account/password.html",
    "dashboard/auth/password_forgot.html", "dashboard/auth/password_forgot_sent.html",
    "dashboard/auth/password_throttled.html", "dashboard/auth/password_set.html", "dashboard/superadmin/companies.html",
    "dashboard/superadmin/company_new.html", "dashboard/superadmin/company_edit.html", "dashboard/superadmin/health.html",
]


@pytest.mark.parametrize("url", PLAN_4C_ADMIN_PAGES)
def test_plan_4c_pages_have_viewport_and_the_menu_button(admin_client, world, url):
    html = admin_client.get(url).content
    assert VIEWPORT in html and MENU_BUTTON in html, url


@pytest.mark.parametrize("url", PLAN_4C_CONSOLE_PAGES)
def test_console_pages_have_viewport_and_the_menu_button(super_client, company, url):
    html = super_client.get(url).content
    assert VIEWPORT in html and MENU_BUTTON in html, url


@pytest.mark.parametrize("url", PLAN_4C_AUTH_PAGES)
def test_password_pages_are_mobile_ready(client, url):
    assert VIEWPORT in client.get(url).content


def test_object_pages_and_the_token_page_are_mobile_ready(admin_client, world):
    rule = add_productivity_rule(world.company)
    member = make_staff(world.company)
    for url in (
        f"/app/settings/productivity/{rule.pk}", f"/app/settings/employees/{world.rahim.pk}",
        f"/app/settings/departments/{world.sales.pk}", f"/app/settings/users/{member.pk}",
    ):
        html = admin_client.get(url).content
        assert VIEWPORT in html and MENU_BUTTON in html, url
    html = admin_client.post("/app/settings/tokens", {"days": 7, "max_uses": 10}).content
    assert VIEWPORT in html and MENU_BUTTON in html


def test_plan_4c_tables_collapse_to_cards(admin_client, world):
    add_device(world.company)
    add_token(world.company)
    add_productivity_rule(world.company)
    AuditLog.objects.create(company=world.company, action=AuditLog.Action.SEARCH)
    for url in (
        "/app/reports", "/app/settings/productivity", "/app/settings/devices", "/app/settings/tokens",
        "/app/settings/windows-accounts", "/app/settings/employees", "/app/settings/departments",
        "/app/settings/users", "/app/settings/audit",
    ):
        assert b'class="table stack"' in admin_client.get(url).content, url


def test_plan_4c_css_sets_no_fixed_pixel_widths():
    css = _css()
    assert FIXED_WIDTH.findall(css[css.index("/* Plan 4c.") :]) == []


def test_plan_4c_templates_set_no_inline_pixel_widths():
    for name in PLAN_4C_TEMPLATES:
        with open(get_template(name).origin.name, encoding="utf-8") as fh:
            for style in re.findall(r'style="([^"]*)"', fh.read()):
                assert not FIXED_WIDTH.search(style), (name, style)


def test_wide_things_scroll_inside_their_own_box():
    css = _css()
    code = re.search(r"\n\.code \{([^}]*)\}", css).group(1)
    assert "overflow-x: auto" in code and "max-width: 100%" in code
    assert "display: block" in re.search(r"\.stack tfoot \{([^}]*)\}", css).group(1)
    assert "min-height: var(--tap)" in re.search(r"\.auth-links a \{([^}]*)\}", css).group(1)
    assert "min-width: 0" in re.search(r"\.map-form select \{([^}]*)\}", css).group(1)
