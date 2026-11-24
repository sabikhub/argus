import pytest
from django.urls import reverse

from dashboard.tests.helpers import PASSWORD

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
