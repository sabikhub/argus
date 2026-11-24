import pytest
from django.contrib.staticfiles import finders

from accounts.models import Role
from alerts.models import AlertRule
from audit.models import AuditLog
from dashboard.tests.helpers import add_alert, add_rule, login_as

pytestmark = pytest.mark.django_db
NEW = "/app/alerts/rules/new"


def rule_changes():
    return list(AuditLog.objects.filter(action=AuditLog.Action.ALERT_RULE_CHANGE).order_by("pk"))


def test_rules_page_lists_only_this_companys_rules(admin_client, world, other_company):
    add_rule(world.company, name="Salary talk")
    add_rule(other_company, name="Foreign rule")
    html = admin_client.get("/app/alerts/rules").content.decode()
    assert "Salary talk" in html and "PC went offline while in use" in html and "Foreign rule" not in html


def test_a_new_rule_starts_with_choosing_its_type(admin_client, world):
    html = admin_client.get(NEW).content.decode()
    for value in AlertRule.Type.values:
        assert f'href="?type={value}"' in html


@pytest.mark.parametrize(
    "rule_type,fields",
    [
        ("device_offline", {"minutes", "only_open_session"}),
        ("tamper", {"kinds"}),
        ("unproductive_over", {"minutes"}),
        ("keyword_screen", {"keywords"}),
        ("keyword_keys", {"keywords"}),
    ],
)
def test_each_type_gets_its_own_param_fields(admin_client, world, rule_type, fields):
    form = admin_client.get(f"{NEW}?type={rule_type}").context["form"]
    assert set(form.fields) == {"name", "severity", "active", "notify_emails"} | fields


def test_create_a_keyword_rule(admin_client, company_admin, world):
    data = {"name": "Salary talk", "severity": "high", "active": "on", "keywords": " salary \n\nবেতন\nSalary\n",
            "notify_emails": "Boss@Este.test\n"}
    r = admin_client.post(f"{NEW}?type=keyword_keys", data)
    assert r.status_code == 302 and r.url == "/app/alerts/rules"
    rule = AlertRule.objects.get(company=world.company, name="Salary talk")
    assert (rule.type, rule.severity, rule.active) == ("keyword_keys", "high", True)
    assert rule.params == {"keywords": ["salary", "বেতন"]} and rule.notify_emails == ["boss@este.test"]
    [row] = rule_changes()
    assert row.user == company_admin and row.company == world.company and row.target == f"alert_rule:{rule.pk}"
    assert row.extra["op"] == "create" and row.extra["params"] == {"keywords": ["salary", "বেতন"]}


def test_tamper_kinds_are_a_multi_select(admin_client, world):
    admin_client.post(f"{NEW}?type=tamper", {"name": "Uninstalls", "severity": "medium",
                                             "kinds": ["uninstall_attempt", "helper_killed"]})
    rule = AlertRule.objects.get(company=world.company, name="Uninstalls")
    assert rule.params == {"kinds": ["helper_killed", "uninstall_attempt"]} and rule.active is False


@pytest.mark.parametrize(
    "data,field,message",
    [
        ({"minutes": "2"}, "minutes", "Must be a whole number from 5 to 1440."),
        ({"minutes": "abc"}, "minutes", "Enter a whole number."),
        ({"notify_emails": "not-an-email"}, "notify_emails", "Enter a valid email address."),
    ],
)
def test_validation_errors_show_on_their_fields(admin_client, world, data, field, message):
    r = admin_client.post(f"{NEW}?type=device_offline", {"name": "Offline", "severity": "high", **data})
    assert r.status_code == 200
    assert r.context["form"].errors[field] == [message]
    assert message in r.content.decode()
    assert not AlertRule.objects.filter(name="Offline").exists()
    assert rule_changes() == []


def test_keywords_are_required_and_limited(admin_client, world):
    r = admin_client.post(f"{NEW}?type=keyword_screen", {"name": "Words", "severity": "low", "keywords": "\n \n"})
    assert r.context["form"].errors["keywords"] == ["Give 1 to 200 keywords."]
    r = admin_client.post(f"{NEW}?type=keyword_screen", {"name": "Words", "severity": "low", "keywords": "x" * 101})
    assert r.context["form"].errors["keywords"] == ["Each keyword must be 1 to 100 characters."]


def test_edit_shows_the_current_values_and_saves(admin_client, world):
    rule = add_rule(world.company, name="Words", params={"keywords": ["salary", "bonus"]}, notify_emails=["a@este.test"])
    r = admin_client.get(f"/app/alerts/rules/{rule.pk}")
    assert r.context["form"].initial["keywords"] == "salary\nbonus"
    assert "salary\nbonus" in r.content.decode()
    admin_client.post(f"/app/alerts/rules/{rule.pk}", {"name": "Words 2", "severity": "low", "keywords": "leave",
                                                       "notify_emails": ""})
    rule.refresh_from_db()
    assert (rule.name, rule.severity, rule.params, rule.notify_emails, rule.active) == (
        "Words 2", "low", {"keywords": ["leave"]}, [], False,
    )
    assert [row.extra["op"] for row in rule_changes()] == ["update"]


def test_toggle_and_delete_are_audited(admin_client, world):
    rule = add_rule(world.company)
    assert admin_client.post(f"/app/alerts/rules/{rule.pk}/toggle").status_code == 302
    rule.refresh_from_db()
    assert rule.active is False
    admin_client.post(f"/app/alerts/rules/{rule.pk}/toggle")
    rule.refresh_from_db()
    assert rule.active is True
    assert admin_client.post(f"/app/alerts/rules/{rule.pk}/delete").status_code == 302
    assert not AlertRule.objects.filter(pk=rule.pk).exists()
    assert [(row.extra["op"], row.extra.get("active")) for row in rule_changes()] == [
        ("toggle", False), ("toggle", True), ("delete", None),
    ]


def test_toggle_and_delete_are_post_only(admin_client, world):
    rule = add_rule(world.company)
    assert admin_client.get(f"/app/alerts/rules/{rule.pk}/toggle").status_code == 405
    assert admin_client.get(f"/app/alerts/rules/{rule.pk}/delete").status_code == 405


def test_deleting_a_rule_keeps_its_alerts(admin_client, world):
    rule = add_rule(world.company)
    alert = add_alert(world.rahim, rule=rule)
    admin_client.post(f"/app/alerts/rules/{rule.pk}/delete")
    alert.refresh_from_db()
    assert alert.rule is None


def test_alerts_page_links_to_rules_for_admins_only(admin_client, client, make_user, world, company):
    assert 'href="/app/alerts/rules"' in admin_client.get("/app/alerts").content.decode()
    login_as(client, make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy]))
    assert 'href="/app/alerts/rules"' not in client.get("/app/alerts").content.decode()


def test_delete_asks_first(admin_client, world):
    html = admin_client.get("/app/alerts/rules").content.decode()
    assert 'data-confirm="Delete this rule? Alerts it already raised are kept."' in html
    with open(finders.find("dashboard/argus.js"), encoding="utf-8") as fh:
        js = fh.read()
    assert "data-confirm" in js and "window.confirm" in js


@pytest.mark.parametrize(
    "text, emails",
    [
        ("a@x.com, b@x.com", ["a@x.com", "b@x.com"]),
        ("a@x.com;b@x.com\nC@x.com", ["a@x.com", "b@x.com", "c@x.com"]),
        (" a@x.com ;\r\n\n, b@x.com,", ["a@x.com", "b@x.com"]),
    ],
)
def test_notify_emails_split_on_commas_semicolons_and_new_lines(admin_client, world, text, emails):
    data = {"name": "Words", "severity": "low", "active": "on", "keywords": "salary", "notify_emails": text}
    assert admin_client.post(f"{NEW}?type=keyword_keys", data).status_code == 302
    assert AlertRule.objects.get(company=world.company, name="Words").notify_emails == emails
