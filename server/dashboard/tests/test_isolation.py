import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts.models import Role
from alerts.models import Alert
from dashboard.scoping import SESSION_COMPANY_KEY
from dashboard.tests.helpers import (
    add_alert,
    add_department,
    add_device,
    add_productivity_rule,
    add_rule,
    add_shot,
    add_token,
    add_video,
    add_windows_account,
    login_as,
    make_employee,
    make_staff,
)

pytestmark = pytest.mark.django_db


def employee_url(name):
    """build(employee) for a URL whose only argument is the employee's pk."""
    return lambda employee: reverse(name, args=[employee.pk])


def screenshot_url(employee):
    return reverse("dashboard:screenshot_media", args=[add_shot(employee, timezone.now()).pk])


def video_url(employee):
    return reverse("dashboard:video_media", args=[add_video(employee, timezone.now()).pk])


def video_thumb_url(employee):
    return reverse("dashboard:video_thumb", args=[add_video(employee, timezone.now(), thumb_key="t/seg.thumb.jpg").pk])


def recording_events_url(employee):
    segment = add_video(employee, timezone.now())
    return reverse("dashboard:recording_events", args=[employee.pk]) + f"?segment={segment.pk}"


def alert_url(name):
    """build(employee) for a URL about a fresh alert of that employee."""
    return lambda employee: reverse(name, args=[add_alert(employee).pk])


# URLs about one employee's data: name -> (HTTP method, build(employee) -> URL, status for a viewer in scope).
# build() creates fresh rows on every call, so a test may call it more than once.
OBJECT_URLS = {
    "dashboard:employee_timeline": ("get", employee_url("dashboard:employee_timeline"), 200),
    "dashboard:employee_activity": ("get", employee_url("dashboard:employee_activity"), 200),
    "dashboard:employee_screenshots": ("get", employee_url("dashboard:employee_screenshots"), 200),
    "dashboard:employee_recordings": ("get", employee_url("dashboard:employee_recordings"), 200),
    "dashboard:recording_events": ("get", recording_events_url, 200),
    "dashboard:screenshot_media": ("get", screenshot_url, 302),
    "dashboard:video_media": ("get", video_url, 302),
    "dashboard:video_thumb": ("get", video_thumb_url, 302),
    "dashboard:employee_seek": ("get", employee_url("dashboard:employee_seek"), 302),
    "dashboard:employee_keystrokes": ("get", employee_url("dashboard:employee_keystrokes"), 200),
    "dashboard:alert_detail": ("get", alert_url("dashboard:alert_detail"), 200),
    "dashboard:alert_ack": ("post", alert_url("dashboard:alert_ack"), 302),
}  # end OBJECT_URLS
# Pages listing many employees (each shows employee names).
LIST_URLS = [
    "dashboard:overview",
    "dashboard:overview_partial",
    "dashboard:employees",
    "dashboard:search",
    "dashboard:alerts",
    "dashboard:reports",
]  # end LIST_URLS
# Sign-in, 2FA, company switching and passwords are covered by their own modules
# (test_auth, test_twofactor, test_tenant, test_passwords).
ACCOUNT_URLS = {
    "dashboard:login",
    "dashboard:logout",
    "dashboard:otp_setup",
    "dashboard:otp_verify",
    "dashboard:switch_company",
    "dashboard:account_password",
    "dashboard:password_forgot",
    "dashboard:password_forgot_sent",
    "dashboard:password_reset_confirm",
}  # end ACCOUNT_URLS
# URLs with their own scoping tests: bulk acknowledge is covered by test_alerts_pages.py
# (test_bulk_acknowledge_touches_only_alerts_in_scope) and by the anonymous test at the end of this file.
SPECIAL_URLS = {
    "dashboard:alerts_bulk_ack",
}  # end SPECIAL_URLS


def admin_url(name, query=""):
    """build(company) for an admin URL with no object argument."""
    return lambda company: reverse(name) + query


def admin_object_url(name, make):
    """build(company) for an admin URL about a fresh object that make(company) creates in that company."""
    return lambda company: reverse(name, args=[make(company).pk])


# Company-admin-only URLs: name -> (method, build(company) -> URL, status for an admin, about one object?)
# "About one object" URLs are also checked against another company's object and for a super admin.
ADMIN_URLS = {
    "dashboard:alert_rules": ("get", admin_url("dashboard:alert_rules"), 200, False),
    "dashboard:alert_rule_new": ("get", admin_url("dashboard:alert_rule_new", "?type=keyword_keys"), 200, False),
    "dashboard:alert_rule_edit": ("get", admin_object_url("dashboard:alert_rule_edit", add_rule), 200, True),
    "dashboard:alert_rule_toggle": ("post", admin_object_url("dashboard:alert_rule_toggle", add_rule), 302, True),
    "dashboard:alert_rule_delete": ("post", admin_object_url("dashboard:alert_rule_delete", add_rule), 302, True),
    "dashboard:settings": ("get", admin_url("dashboard:settings"), 200, False),
    "dashboard:settings_rules": ("get", admin_url("dashboard:settings_rules"), 200, False),
    "dashboard:settings_rule_edit": (
        "get", admin_object_url("dashboard:settings_rule_edit", add_productivity_rule), 200, True,
    ),
    "dashboard:settings_rule_delete": (
        "post", admin_object_url("dashboard:settings_rule_delete", add_productivity_rule), 302, True,
    ),
    "dashboard:settings_capture": ("get", admin_url("dashboard:settings_capture"), 200, False),
    "dashboard:settings_retention": ("get", admin_url("dashboard:settings_retention"), 200, False),
    "dashboard:settings_uninstall": ("get", admin_url("dashboard:settings_uninstall"), 200, False),
    "dashboard:settings_devices": ("get", admin_url("dashboard:settings_devices"), 200, False),
    "dashboard:settings_device_revoke": (
        "post", admin_object_url("dashboard:settings_device_revoke", add_device), 302, True,
    ),
    "dashboard:settings_tokens": ("get", admin_url("dashboard:settings_tokens"), 200, False),
    "dashboard:settings_token_revoke": ("post", admin_object_url("dashboard:settings_token_revoke", add_token), 302, True),
    "dashboard:settings_windows_accounts": ("get", admin_url("dashboard:settings_windows_accounts"), 200, False),
    "dashboard:settings_windows_account_map": (
        "post", admin_object_url("dashboard:settings_windows_account_map", add_windows_account), 302, True,
    ),
    "dashboard:settings_employees": ("get", admin_url("dashboard:settings_employees"), 200, False),
    "dashboard:settings_employee_new": ("get", admin_url("dashboard:settings_employee_new"), 200, False),
    "dashboard:settings_employee_edit": (
        "get", admin_object_url("dashboard:settings_employee_edit", lambda company: make_employee(company, "Temp")), 200, True,
    ),
    "dashboard:settings_departments": ("get", admin_url("dashboard:settings_departments"), 200, False),
    "dashboard:settings_department_edit": (
        "get", admin_object_url("dashboard:settings_department_edit", add_department), 200, True,
    ),
    "dashboard:settings_department_delete": (
        "post", admin_object_url("dashboard:settings_department_delete", add_department), 302, True,
    ),
    "dashboard:settings_users": ("get", admin_url("dashboard:settings_users"), 200, False),
    "dashboard:settings_user_invite": ("get", admin_url("dashboard:settings_user_invite"), 200, False),
    "dashboard:settings_user_edit": ("get", admin_object_url("dashboard:settings_user_edit", make_staff), 200, True),
    "dashboard:settings_user_active": ("post", admin_object_url("dashboard:settings_user_active", make_staff), 302, True),
    "dashboard:settings_user_reset_2fa": (
        "post", admin_object_url("dashboard:settings_user_reset_2fa", make_staff), 302, True,
    ),
    "dashboard:settings_audit": ("get", admin_url("dashboard:settings_audit"), 200, False),
    "dashboard:settings_audit_csv": ("get", admin_url("dashboard:settings_audit_csv"), 200, False),
}  # end ADMIN_URLS
ADMIN_OBJECT_URLS = [name for name, case in ADMIN_URLS.items() if case[3]]


def admin_hit(client, name, company):
    method, build, _, _ = ADMIN_URLS[name]
    return getattr(client, method)(build(company))


def csv_body(response):
    assert response.status_code == 200
    return b"".join(response.streaming_content).decode("utf-8-sig")


# Report exports: name -> body(response) as text. Covered by the scoped and anonymous tests at the end.
REPORT_EXPORTS = {
    "dashboard:report_csv": csv_body,
    "dashboard:report_pdf": lambda response: response.content.decode(),
}  # end REPORT_EXPORTS


# Super-admin console: name -> (method, build(company) -> URL, status for a super admin with no company chosen).
SUPER_URLS = {
    "dashboard:superadmin": ("get", lambda company: reverse("dashboard:superadmin"), 200),
    "dashboard:superadmin_company_new": ("get", lambda company: reverse("dashboard:superadmin_company_new"), 200),
    "dashboard:superadmin_company": (
        "get", lambda company: reverse("dashboard:superadmin_company", args=[company.pk]), 200,
    ),
    "dashboard:superadmin_company_invite": (
        "post", lambda company: reverse("dashboard:superadmin_company_invite", args=[company.pk]), 200,
    ),
    "dashboard:superadmin_health": ("get", lambda company: reverse("dashboard:superadmin_health"), 200),
}  # end SUPER_URLS


def super_hit(client, name, company):
    method, build, _ = SUPER_URLS[name]
    return getattr(client, method)(build(company))


def all_suite_urls():
    return (
        set(OBJECT_URLS) | set(LIST_URLS) | set(ADMIN_URLS) | ACCOUNT_URLS | SPECIAL_URLS | set(REPORT_EXPORTS)
        | set(SUPER_URLS)
    )


@pytest.fixture(autouse=True)
def fake_presign(monkeypatch):
    monkeypatch.setattr("capture.storage.presign_get", lambda key, ttl=300: "https://s3.test/signed")


@pytest.fixture(autouse=True)
def fake_pdf(monkeypatch):
    """The PDF export's bytes are its HTML here, so the scoped-names test can read them."""
    monkeypatch.setattr("dashboard.views.reports.html_to_pdf", lambda html: b"%PDF-" + html.encode())


def hit(client, name, employee):
    method, build, _ = OBJECT_URLS[name]
    return getattr(client, method)(build(employee))


def ok_status(name):
    return OBJECT_URLS[name][2]


def manager_client(make_user, world, company):
    client = Client()
    return login_as(client, make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy]))


def choose_company(client, company):
    session = client.session
    session[SESSION_COMPANY_KEY] = company.pk
    session.save()


def test_every_dashboard_url_is_in_this_suite():
    from dashboard.urls import urlpatterns

    assert {f"dashboard:{p.name}" for p in urlpatterns} == all_suite_urls()


@pytest.mark.parametrize("name", list(OBJECT_URLS))
def test_other_company_object_is_404(admin_client, world, name):
    assert hit(admin_client, name, world.rahim).status_code == ok_status(name)
    assert hit(admin_client, name, world.outsider).status_code == 404


@pytest.mark.parametrize("name", list(OBJECT_URLS))
def test_manager_outside_their_departments_gets_404(make_user, world, company, name):
    client = manager_client(make_user, world, company)
    assert hit(client, name, world.rahim).status_code == ok_status(name)
    assert hit(client, name, world.karim).status_code == 404


@pytest.mark.parametrize("name", list(OBJECT_URLS))
def test_super_admin_sees_only_the_chosen_company(super_client, world, other_company, name):
    choose_company(super_client, world.company)
    assert hit(super_client, name, world.outsider).status_code == 404
    choose_company(super_client, other_company)
    assert hit(super_client, name, world.outsider).status_code == ok_status(name)


@pytest.mark.parametrize("name", LIST_URLS)
def test_list_pages_show_only_scoped_employees(admin_client, make_user, world, company, name):
    admin_html = admin_client.get(reverse(name)).content.decode()
    assert "Rahim" in admin_html and "Karim" in admin_html and "Outsider" not in admin_html
    manager_html = manager_client(make_user, world, company).get(reverse(name)).content.decode()
    assert "Rahim" in manager_html and "Karim" not in manager_html and "Outsider" not in manager_html


ANONYMOUS_PAGES = ["dashboard:switch_company", "dashboard:account_password"]  # end ANONYMOUS_PAGES


@pytest.mark.parametrize("name", list(OBJECT_URLS) + LIST_URLS + ANONYMOUS_PAGES)
def test_anonymous_is_sent_to_sign_in(client, world, name):
    r = hit(client, name, world.rahim) if name in OBJECT_URLS else client.get(reverse(name))
    assert r.status_code == 302 and r.url.startswith("/app/login?next=")


def test_media_open_form_is_scoped_too(admin_client, client, make_user, world, company):
    """The lightbox form (?open=1) writes an audit row, so it must be as tightly scoped as the plain form."""
    from audit.models import AuditLog

    own = reverse("dashboard:screenshot_media", args=[add_shot(world.rahim, timezone.now()).pk])
    foreign = reverse("dashboard:screenshot_media", args=[add_shot(world.outsider, timezone.now()).pk])
    assert admin_client.get(foreign + "?open=1").status_code == 404
    assert not AuditLog.objects.filter(action=AuditLog.Action.SCREENSHOT_VIEW).exists()
    assert admin_client.get(own + "?open=1").status_code == 302
    assert AuditLog.objects.filter(action=AuditLog.Action.SCREENSHOT_VIEW).count() == 1

    login_as(client, make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy]))
    karim_shot = reverse("dashboard:screenshot_media", args=[add_shot(world.karim, timezone.now()).pk])
    assert client.get(karim_shot + "?open=1").status_code == 404
    assert AuditLog.objects.filter(action=AuditLog.Action.SCREENSHOT_VIEW).count() == 1


def test_media_thumb_form_is_scoped_too(admin_client, client, make_user, world, company):
    foreign = add_shot(world.outsider, timezone.now())
    foreign.thumb_key = "x/thumb.webp"
    foreign.save()
    assert admin_client.get(reverse("dashboard:screenshot_media", args=[foreign.pk]) + "?size=thumb").status_code == 404
    login_as(client, make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy]))
    karim_shot = reverse("dashboard:screenshot_media", args=[add_shot(world.karim, timezone.now()).pk])
    assert client.get(karim_shot + "?size=thumb").status_code == 404
    rahim_shot = reverse("dashboard:screenshot_media", args=[add_shot(world.rahim, timezone.now()).pk])
    assert client.get(rahim_shot + "?size=thumb").status_code == 302


@pytest.mark.parametrize("query", ["?open=1", "?size=thumb"])
def test_anonymous_media_forms_redirect_to_sign_in(client, world, query):
    pk = add_shot(world.rahim, timezone.now()).pk
    r = client.get(reverse("dashboard:screenshot_media", args=[pk]) + query)
    assert r.status_code == 302 and r.url.startswith("/app/login?next=")


def test_anonymous_media_open_form_redirects_to_sign_in(client, world):
    pk = add_shot(world.rahim, timezone.now()).pk
    r = client.get(reverse("dashboard:screenshot_media", args=[pk]) + "?open=1")
    assert r.status_code == 302 and r.url.startswith("/app/login?next=")


def test_anonymous_bulk_acknowledge_is_sent_to_sign_in(client, world):
    r = client.post(reverse("dashboard:alerts_bulk_ack"), {"ids": [add_alert(world.rahim).pk]})
    assert r.status_code == 302 and r.url.startswith("/app/login?next=")
    assert not Alert.objects.filter(acknowledged_at__isnull=False).exists()


@pytest.mark.parametrize("name", list(ADMIN_URLS))
def test_admin_urls_work_for_admins(admin_client, world, name):
    assert admin_hit(admin_client, name, world.company).status_code == ADMIN_URLS[name][2]


@pytest.mark.parametrize("name", ADMIN_OBJECT_URLS)
def test_another_companys_object_is_404(admin_client, world, other_company, name):
    assert admin_hit(admin_client, name, other_company).status_code == 404


@pytest.mark.parametrize("name", list(ADMIN_URLS))
def test_managers_get_404_on_admin_urls(make_user, world, company, name):
    assert admin_hit(manager_client(make_user, world, company), name, company).status_code == 404


@pytest.mark.parametrize("name", ADMIN_OBJECT_URLS)
def test_super_admin_changes_only_the_chosen_company(super_client, world, other_company, name):
    choose_company(super_client, world.company)
    assert admin_hit(super_client, name, other_company).status_code == 404
    choose_company(super_client, other_company)
    assert admin_hit(super_client, name, other_company).status_code == ADMIN_URLS[name][2]


@pytest.mark.parametrize("name", list(ADMIN_URLS))
def test_anonymous_admin_urls_go_to_sign_in(client, world, name):
    r = admin_hit(client, name, world.company)
    assert r.status_code == 302 and r.url.startswith("/app/login?next=")


def test_seek_on_a_monitor_is_scoped_too(admin_client, client, make_user, world, company):
    """`?monitor=` picks among the employee's segments, so it must be as tightly scoped as the plain form."""
    moment = timezone.now().replace(microsecond=0)
    for employee in (world.rahim, world.karim, world.outsider):
        add_video(employee, moment, monitor=1)
    query = f"?at={int(moment.timestamp())}&monitor=1"
    seek = lambda employee: reverse("dashboard:employee_seek", args=[employee.pk]) + query  # noqa: E731
    assert admin_client.get(seek(world.outsider)).status_code == 404
    assert admin_client.get(seek(world.rahim)).status_code == 302
    login_as(client, make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy]))
    assert client.get(seek(world.karim)).status_code == 404
    r = client.get(seek(world.rahim))
    assert r.status_code == 302 and "segment=" in r.url


@pytest.mark.parametrize("name", list(REPORT_EXPORTS))
def test_report_exports_list_only_scoped_employees(admin_client, make_user, world, company, name):
    body = REPORT_EXPORTS[name]
    admin_text = body(admin_client.get(reverse(name)))
    assert "Rahim" in admin_text and "Karim" in admin_text and "Outsider" not in admin_text
    manager_text = body(manager_client(make_user, world, company).get(reverse(name)))
    assert "Rahim" in manager_text and "Karim" not in manager_text and "Outsider" not in manager_text


@pytest.mark.parametrize("name", list(REPORT_EXPORTS))
def test_anonymous_report_exports_go_to_sign_in(client, world, name):
    r = client.get(reverse(name))
    assert r.status_code == 302 and r.url.startswith("/app/login?next=")


@pytest.mark.parametrize("name", list(SUPER_URLS))
def test_the_console_works_for_a_super_admin_without_a_company(super_client, world, name):
    assert SESSION_COMPANY_KEY not in super_client.session
    assert super_hit(super_client, name, world.company).status_code == SUPER_URLS[name][2]


@pytest.mark.parametrize("name", list(SUPER_URLS))
def test_company_admins_get_404_on_the_console(admin_client, world, name):
    assert super_hit(admin_client, name, world.company).status_code == 404


@pytest.mark.parametrize("name", list(SUPER_URLS))
def test_managers_get_404_on_the_console(make_user, world, company, name):
    assert super_hit(manager_client(make_user, world, company), name, company).status_code == 404


@pytest.mark.parametrize("name", list(SUPER_URLS))
def test_anonymous_console_urls_go_to_sign_in(client, world, name):
    r = super_hit(client, name, world.company)
    assert r.status_code == 302 and r.url.startswith("/app/login?next=")
