# Argus Plan 4c: Dashboard Admin Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Finish the dashboard. This plan adds:
- **Reports:** productivity, apps & websites and attendance, with CSV and PDF export.
- **Company settings:** productivity rules, capture & privacy, retention, the uninstall password, PCs, enrolment tokens, Windows-account mapping, employees and departments, users & roles, the audit log, and your own password.
- **Forgot-password flow:** rate limited, and it never reveals whether an email exists.
- **Super-admin console:** companies, the first admin invite, and server health.

**Architecture:**
- Same shape as Plans 4a and 4b. Every tenant query goes through `dashboard.scoping.scoped()` or `get_scoped_or_404()`, so anything outside the viewer's scope is a 404.
- Settings pages are wrapped in `company_admin_only`: a manager gets a 404, and a super admin working in a company counts as an admin. The console is wrapped in a new `super_admin_only`, which also lets it run with no company chosen.
- Views stay thin. Forms and logic live in `dashboard/services/*.py`, with unit tests.
- Report sums run in SQL: `Sum` over `DailySummary`, and clipped `ActivityEvent` intervals through `monitoring.activity.overlapping`. CSV is streamed with a BOM and with formula-injection protection. PDF is WeasyPrint over our own template, with every external fetch refused.
- Every settings change and every export writes one audit row.

**Tech Stack:** Django 5.2 (templates, ModelForms, `Paginator`, `StreamingHttpResponse`, `PasswordResetConfirmView`, `PasswordResetTokenGenerator`), PostgreSQL 16, WeasyPrint 68.1 (new), pypdf (new, tests only), django-otp, HTMX 2.0.11 (already loaded), hand-written CSS and vanilla JS, pytest-django. Everything runs inside Docker; never use the host Python.

---

## Conventions (read once)

- **Run all commands from `server/`.** The full-suite command is:
  `docker compose -f docker-compose.dev.yml run --rm web sh -c "python manage.py makemigrations --check --dry-run && python manage.py check && pytest -q" 2>&1 | tee /tmp/argus-suite.log | tail -n 5`
  For a single file: `docker compose -f docker-compose.dev.yml run --rm web pytest -q path/to/test.py`
- **Counting tests.** pytest here prints only progress dots, with no summary line. Count the outcomes of the last run with:
  `grep -E '^[.FEsx]+ +\[' /tmp/argus-suite.log | sed -E 's/ +\[.*//' | tr -d '\n' | fold -w1 | sort | uniq -c`
  It prints one line per outcome character (`.` passed, `F` failed, `E` error, `s` skipped, `x` xfail). "Expected: N passed" below means that command prints exactly `N .` and nothing else. For a single-file run, pipe the same way: `docker compose -f docker-compose.dev.yml run --rm web pytest -q path/to/test.py 2>&1 | tee /tmp/argus-one.log | tail -n 20` then the same `grep` on `/tmp/argus-one.log`.
- **Baseline:** 733 tests pass on `feat/dashboard-admin` before Task 1. Each task states the new total.
- **Dependencies:** Task 4 adds `weasyprint==68.1` to `requirements.txt` and `pypdf>=6.0,<8` to `requirements-dev.txt`. It also adds the system packages WeasyPrint needs to `server/Dockerfile`, and rebuilds the image with `docker compose -f docker-compose.dev.yml build web`. The base image `python:3.12-slim` is Debian 13 (trixie). WeasyPrint 68.1 with `libpango-1.0-0`, `libpangoft2-1.0-0`, `libharfbuzz-subset0` and `fonts-noto-core` was checked in that image: it renders "রহিম Rahim" with an embedded `Noto-Sans-Bengali` font.
- **Migrations:** create them with `docker compose -f docker-compose.dev.yml run --rm web python manage.py makemigrations <app> --name <name>`. Never hand-write schema SQL. This plan has one migration (`audit 0006_plan4c_actions`, Task 1).
- **Docker:** Docker Desktop must be running. If `docker info` fails, run `open -a Docker` and wait about 20 s.
- **Tenant data:** dashboard code never calls `Model.objects` for tenant rows without going through `dashboard.scoping.scoped()` or `get_scoped_or_404()`. That includes `User`, which `scope_for_user()` limits by `company_id` like any tenant model. An object outside the viewer's scope is a **404**, never a 403. There are two exceptions:
  - `AuditLog` is not a tenant model. The audit viewer is admin-only and filters `company=request.company` itself.
  - The super-admin console is cross-tenant by design and reads `Company`, `User` and `Device` directly.
- **Isolation guard:** `dashboard/tests/test_isolation.py::test_every_dashboard_url_is_in_this_suite` fails as soon as a URL exists in `dashboard/urls.py` without an entry in that suite. Every task that adds a URL adds its suite entry in the same task. Task 1 marks the end of each table with a comment (`}  # end ADMIN_URLS` and so on), and later tasks insert their lines directly above that marker.
- **Audit `extra` keys:** `audit(request, action, target="", *, actor=None, company=None, **extra)`. Never pass an extra named `action`, `target`, `actor` or `company`; nest such values instead (for example `filters={...}`).
- **i18n:** every user-facing string goes through `{% translate %}` / `{% blocktranslate %}` in templates and `gettext` / `gettext_lazy` in Python. Numbers placed into inline `style` or `data-*` attributes use `|unlocalize`. Plain-text email templates wrap their body in `{% autoescape off %}`.
- **Hostile text.** Window titles, app names, domains and agent health values come from the monitored PC. Templates rely on autoescape and never use `|safe` on them. CSV cells go through `safe_cell()`. The PDF renderer fetches nothing.
- **Template context name:** the auth context processor already sets `user` (the viewer). Pages about another user call that one `member`.
- **Existing fixtures** (`server/conftest.py`): `company` (Este Medical, `Asia/Dhaka`, created with the two default alert rules), `other_company`, `device`, `agent`, `s3`, `agent_session`. Dashboard fixtures (`server/dashboard/tests/conftest.py`): `make_user`, `company_admin` (`admin@este.test`), `super_admin`, `admin_client`, `super_client`, `world` (`pharmacy` / `sales` departments, `rahim` in Pharmacy, `karim` in Sales, `outsider` in `other_company`; each employee has `.device` and an open `.session`). Helpers (`server/dashboard/tests/helpers.py`): `PASSWORD`, `login_as`, `local(day, hour, minute=0)`, `make_employee`, `add_event`, `add_summary`, `add_shot`, `add_video`, `add_keys`, `add_text`, `add_alert`, `add_rule` (alert rules). Task 1 adds `make_staff`, `add_device`, `add_windows_account`, `add_productivity_rule`, `add_token`, `add_department`.
- **Cache in tests:** the default cache is the shared dev Redis. A test module that relies on the cache (the forgot-password throttle) switches to a private `LocMemCache` with an autouse fixture, as `ops/tests/test_storage_watch.py` does.
- **Mobile first:** base CSS is for phones; desktop rules go in `@media (min-width: 768px)`. New CSS is appended at the end of `argus.css` under `/* Plan 4c. … */` comments and never sets a fixed pixel `width:` (Task 14 tests this). Tap targets are at least `var(--tap)` (44 px). Tables use `class="table stack"` so they become cards below 768 px. Anything wide (the effective-config JSON) scrolls inside its own box, never the page.
- **Commits:** one per task. Each message ends with a blank line and then `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- **Never deploy from here.** Deployment commands go to the user to paste into SSH (see "Deploy notes" at the end).

## File map

| File | Responsibility |
|---|---|
| `audit/models.py` (modify), `audit/migrations/0006_plan4c_actions.py` (generated) | `REPORT_EXPORT`, `SETTINGS_CHANGE`, `USER_INVITE`, `USER_CHANGE`, `OTP_RESET`, `DEVICE_REVOKE`, `TOKEN_ISSUE`, `TOKEN_REVOKE`, `WINDOWS_ACCOUNT_MAP`, `PASSWORD_CHANGE`, `PASSWORD_RESET_REQUEST`, `PASSWORD_SET`, `COMPANY_CHANGE` |
| `audit/log.py` (modify) | `audit(..., actor=, company=)` for requests without a user or company |
| `analytics` | unchanged: `normalize_pattern`, `dirty.mark_dates`, the rollup are reused |
| `devices/config.py` (modify) | public `deep_merge`; `uninstall_password_hash` in `build_agent_config` |
| `Dockerfile`, `requirements.txt`, `requirements-dev.txt` (modify) | pango, fonts, WeasyPrint; pypdf for tests |
| `argus/settings.py` (modify) | `PASSWORD_RESET_TIMEOUT` (3 days) |
| `dashboard/access.py` (modify) | `super_admin_only` |
| `dashboard/services/days.py` (modify) | `iso_day` |
| `dashboard/services/durations.py` (modify) | `clipped_duration` (shared by Activity and Reports) |
| `dashboard/services/csv_export.py` | `safe_cell`, `csv_rows`, `csv_response` (streaming, BOM) |
| `dashboard/services/reports.py` | `ReportQuery`, `parse_report`, `productivity_rows`, `total_row`, `usage_rows`, `attendance_rows`, `report_data`, `csv_table`, `row_count`, `cut_for_pdf` |
| `dashboard/services/pdf.py` | `html_to_pdf` (WeasyPrint, no fetching) |
| `dashboard/services/saving.py` | `save_unique` (unique-constraint races become form errors) |
| `dashboard/services/recompute.py` | `mark_recent_days_dirty` (31 local days) |
| `dashboard/services/productivity_rules.py` | `ProductivityRuleForm`, `rule_fields` |
| `dashboard/services/capture_settings.py` | `CaptureForm`, `RetentionForm`, `UninstallPasswordForm`, `effective_config`, `initial_for`, `diff_from`, `save_capture`, `set_uninstall_password`, `effective_json` |
| `dashboard/services/devices.py` | `health_summary`, `token_state`, `TokenForm` |
| `dashboard/services/people.py` | `EmployeeForm`, `DepartmentForm`, `save_employee` |
| `dashboard/services/passwords.py` | `password_link`, `send_password_email`, `ForgotPasswordForm` |
| `dashboard/services/throttle.py` | `allow` (cache-based fixed window) |
| `dashboard/services/users.py` | `Refused`, `invite_user`, `change_user`, `set_active`, `reset_two_factor`, `UserForm`, `InviteForm` |
| `dashboard/services/audit_log.py` | `AuditFilters`, `parse_audit_filters`, `filter_audit`, `AUDIT_CSV_HEADER`, `audit_csv_rows` |
| `dashboard/services/superadmin.py` | `timezone_choices`, `CompanyForm`, `AdminInviteForm`, `company_rows`, `company_fields` |
| `dashboard/services/health.py` | `table_counts`, `db_size_bytes`, `server_health` |
| `dashboard/views/reports.py` | reports page, CSV, PDF |
| `dashboard/views/settings_index.py` | settings home (`SECTIONS`) |
| `dashboard/views/settings_rules.py` | productivity rules |
| `dashboard/views/settings_capture.py` | capture & privacy, retention, uninstall password |
| `dashboard/views/settings_devices.py` | PCs, enrolment tokens |
| `dashboard/views/settings_people.py` | Windows accounts, employees, departments |
| `dashboard/views/settings_users.py` | users & roles |
| `dashboard/views/settings_audit.py` | audit log and its CSV |
| `dashboard/views/account.py` | own password, forgot password, set password from a link |
| `dashboard/views/superadmin.py` | companies, first admin invite, server health |
| `dashboard/urls.py` (modify) | the new URLs |
| `dashboard/templatetags/argus_tags.py` (modify) | `json_text` filter |
| `dashboard/static/dashboard/argus.css`, `argus.js` (modify) | Plan 4c styles; the copy button |
| `dashboard/templates/dashboard/…` | `app.html`, `auth/base_auth.html`, `auth/login.html` (modify); `reports/*`, `settings/*`, `account/password.html`, `auth/password_*.html`, `emails/*`, `superadmin/*` (new) |
| `dashboard/tests/…` | helpers, isolation suite, one module per area, mobile checks |
| `docs/superpowers/specs/2026-11-24-argus-phase1-design.md` (modify) | notes for the new screens |

URLs added by this plan (all under `/app/`, namespace `dashboard`):

| Name | Path | Who | Notes |
|---|---|---|---|
| `reports` | `reports` | admins, managers (scoped) | `?kind=&from=&to=&group=` |
| `report_csv` | `reports/export.csv` | same | streamed, BOM, audited |
| `report_pdf` | `reports/export.pdf` | same | WeasyPrint, audited |
| `settings` | `settings/` | company admins | section list |
| `settings_rules` | `settings/productivity` | company admins | list + add (POST) |
| `settings_rule_edit` | `settings/productivity/<pk>` | company admins | |
| `settings_rule_delete` | `settings/productivity/<pk>/delete` | company admins | POST |
| `settings_capture` | `settings/capture` | company admins | |
| `settings_retention` | `settings/retention` | company admins | |
| `settings_uninstall` | `settings/uninstall-password` | company admins | |
| `settings_devices` | `settings/devices` | company admins | |
| `settings_device_revoke` | `settings/devices/<uuid>/revoke` | company admins | POST `revoked=1/0` |
| `settings_tokens` | `settings/tokens` | company admins | list; POST issues and shows the token once |
| `settings_token_revoke` | `settings/tokens/<pk>/revoke` | company admins | POST |
| `settings_windows_accounts` | `settings/windows-accounts` | company admins | |
| `settings_windows_account_map` | `settings/windows-accounts/<pk>` | company admins | POST `employee=` (blank unmaps) |
| `settings_employees` | `settings/employees` | company admins | |
| `settings_employee_new` | `settings/employees/new` | company admins | |
| `settings_employee_edit` | `settings/employees/<pk>` | company admins | |
| `settings_departments` | `settings/departments` | company admins | list + add (POST) |
| `settings_department_edit` | `settings/departments/<pk>` | company admins | rename |
| `settings_department_delete` | `settings/departments/<pk>/delete` | company admins | POST, blocked while it has employees |
| `settings_users` | `settings/users` | company admins | |
| `settings_user_invite` | `settings/users/invite` | company admins | |
| `settings_user_edit` | `settings/users/<pk>` | company admins | |
| `settings_user_active` | `settings/users/<pk>/active` | company admins | POST `active=1/0` |
| `settings_user_reset_2fa` | `settings/users/<pk>/reset-2fa` | company admins | POST |
| `settings_audit` | `settings/audit` | company admins | `?action=&user=&from=&to=&page=` |
| `settings_audit_csv` | `settings/audit/export.csv` | company admins | same filters, audited |
| `account_password` | `account/password` | everyone signed in | works with no company chosen |
| `password_forgot` | `password/forgot` | public | 5 per hour per IP and per email |
| `password_forgot_sent` | `password/forgot/sent` | public | the same page whether or not the email exists |
| `password_reset_confirm` | `password/reset/<uidb64>/<token>` | public | invites and resets |
| `superadmin` | `superadmin/` | super admins | companies; no company needed |
| `superadmin_company_new` | `superadmin/companies/new` | super admins | |
| `superadmin_company` | `superadmin/companies/<pk>` | super admins | edit + people + invite form |
| `superadmin_company_invite` | `superadmin/companies/<pk>/invite` | super admins | POST |
| `superadmin_health` | `superadmin/health` | super admins | |

Left out on purpose (later plans): agent version rollout and live view (Plan 7), installer download (Plan 8).

---
### Task 1: Audit actions, audit overrides, test helpers, a general admin-URL table

**Files:**
- Modify: `server/audit/models.py`
- Create (generated): `server/audit/migrations/0006_plan4c_actions.py`
- Modify: `server/audit/log.py`
- Modify: `server/dashboard/tests/helpers.py`
- Modify: `server/dashboard/tests/test_isolation.py` (full replacement)
- Test: `server/audit/tests/test_actions.py`, `server/audit/tests/test_log.py`

- [ ] **Step 1: Write the failing tests**

Append to `server/audit/tests/test_actions.py`:

```python
PLAN_4C_ACTIONS = {
    "report_export": "Exported a report",
    "settings_change": "Changed company settings",
    "user_invite": "Invited a user",
    "user_change": "Changed a user",
    "otp_reset": "Reset a user's two-factor sign-in",
    "device_revoke": "Revoked or restored a PC",
    "token_issue": "Issued an enrolment token",
    "token_revoke": "Revoked an enrolment token",
    "windows_account_map": "Mapped a Windows account",
    "password_change": "Changed own password",
    "password_reset_request": "Asked for a password link",
    "password_set": "Set a password from an emailed link",
    "company_change": "Created or changed a company",
}


def test_plan_4c_actions_exist_with_labels():
    choices = dict(AuditLog.Action.choices)
    for value, label in PLAN_4C_ACTIONS.items():
        assert choices[value] == label
```

Append to `server/audit/tests/test_log.py`:

```python
def test_actor_names_the_user_when_the_request_has_none(rf, company):
    """Setting a password from an emailed link: nobody is signed in, but we know who it is."""
    member = User.objects.create_user("m@este.test", "pw-1234567!", role=Role.MANAGER, company=company)
    request = rf.get("/")
    request.user = AnonymousUser()
    row = audit(request, AuditLog.Action.PASSWORD_SET, target=f"user:{member.pk}", actor=member)
    assert row.user == member and row.company == company and row.extra == {}


def test_company_argument_names_the_company_when_the_request_has_none(rf, company):
    """The super-admin console runs with no company chosen; a row about one company still belongs to it."""
    root = User.objects.create_superuser("root@nexity.test", "pw-1234567!")
    request = rf.get("/")
    request.user = root
    row = audit(request, AuditLog.Action.COMPANY_CHANGE, target=f"company:{company.pk}", company=company, op="create")
    assert row.user == root and row.company == company and row.extra == {"op": "create"}
```

- [ ] **Step 2: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q audit/tests/test_actions.py audit/tests/test_log.py`
Expected: FAIL with `KeyError: 'report_export'` and `AttributeError: PASSWORD_SET`.

- [ ] **Step 3: Add the actions**

In `server/audit/models.py`, directly after the line `        ALERT_RULE_CHANGE = "alert_rule_change", _("Changed an alert rule")` add:

```python
        REPORT_EXPORT = "report_export", _("Exported a report")
        SETTINGS_CHANGE = "settings_change", _("Changed company settings")
        USER_INVITE = "user_invite", _("Invited a user")
        USER_CHANGE = "user_change", _("Changed a user")
        OTP_RESET = "otp_reset", _("Reset a user's two-factor sign-in")
        DEVICE_REVOKE = "device_revoke", _("Revoked or restored a PC")
        TOKEN_ISSUE = "token_issue", _("Issued an enrolment token")
        TOKEN_REVOKE = "token_revoke", _("Revoked an enrolment token")
        WINDOWS_ACCOUNT_MAP = "windows_account_map", _("Mapped a Windows account")
        PASSWORD_CHANGE = "password_change", _("Changed own password")
        PASSWORD_RESET_REQUEST = "password_reset_request", _("Asked for a password link")
        PASSWORD_SET = "password_set", _("Set a password from an emailed link")
        COMPANY_CHANGE = "company_change", _("Created or changed a company")
```

- [ ] **Step 4: Generate the migration**

Run: `docker compose -f docker-compose.dev.yml run --rm web python manage.py makemigrations audit --name plan4c_actions`
Expected: `audit/migrations/0006_plan4c_actions.py`. Open it and check three things: it has one `AlterField` on `auditlog.action`, its choices end with `('company_change', 'Created or changed a company')`, and it depends on `('audit', '0005_alert_view_action')`.

- [ ] **Step 5: Let `audit()` name the actor and the company**

Replace `server/audit/log.py` with:

```python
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
```

- [ ] **Step 6: Add the test helpers**

In `server/dashboard/tests/helpers.py`, replace the import block at the top with:

```python
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone
from django_otp import DEVICE_ID_SESSION_KEY
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.models import Role, User
from alerts.models import Alert, AlertRule, Severity
from analytics.models import Category, DailySummary, ProductivityRule
from capture.models import Screenshot, VideoSegment
from companies.models import Department
from dashboard.services.twofactor import otp_required
from devices.models import Device, EnrollmentToken
from monitoring.models import ActivityEvent, Employee, KeystrokeBlock, ScreenText, Session, WindowsAccount
```

and append at the end of the file:

```python
def make_staff(company, role=Role.MANAGER, email=None, departments=(), name=""):
    """A dashboard user of `company` with PASSWORD, for code that cannot use the make_user fixture."""
    user = User.objects.create_user(
        email or f"u{uuid.uuid4().hex[:10]}@este.test", PASSWORD, role=role, company=company, name=name
    )
    if departments:
        user.managed_departments.set(departments)
    return user


def add_device(company, hostname=None, **fields):
    return Device.objects.create(
        company=company, hostname=hostname or f"PC-{uuid.uuid4().hex[:6]}", os_version="Windows 11",
        agent_version="0.1.0", **fields,
    )


def add_windows_account(company, username=None, employee=None):
    return WindowsAccount.objects.create(
        company=company, sid=f"S-1-5-21-{uuid.uuid4().int % 10**9}", username=username or f"user{uuid.uuid4().hex[:6]}",
        employee=employee,
    )


def add_productivity_rule(company, pattern=None, match_type="app", category=Category.PRODUCTIVE, department=None):
    return ProductivityRule.objects.create(
        company=company, department=department, match_type=match_type,
        pattern=pattern or f"app{uuid.uuid4().hex[:6]}.exe", category=category,
    )


def add_token(company, days=7, max_uses=10):
    """An enrolment token (the raw value is thrown away)."""
    return EnrollmentToken.issue(company, days=days, max_uses=max_uses)[0]


def add_department(company, name=None):
    return Department.objects.create(company=company, name=name or f"Dept {uuid.uuid4().hex[:6]}")
```

- [ ] **Step 7: Make the admin-URL table general**

Plan 4c adds about thirty company-admin URLs about many kinds of object, and a super-admin console. Replace the whole of `server/dashboard/tests/test_isolation.py` with the file below. Here is what changes:
- `rule_url` becomes `admin_object_url(name, make)`.
- `RULE_URLS` becomes `ADMIN_OBJECT_URLS`.
- Two tests get new names: `test_another_companys_object_is_404` and `test_super_admin_changes_only_the_chosen_company`.
- Every table ends with an `# end …` marker.

Every other test is kept as it was, so the suite has the same number of tests.

```python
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
]  # end LIST_URLS
# Sign-in, 2FA, company switching and passwords are covered by their own modules
# (test_auth, test_twofactor, test_tenant, test_passwords).
ACCOUNT_URLS = {
    "dashboard:login",
    "dashboard:logout",
    "dashboard:otp_setup",
    "dashboard:otp_verify",
    "dashboard:switch_company",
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
}  # end ADMIN_URLS
ADMIN_OBJECT_URLS = [name for name, case in ADMIN_URLS.items() if case[3]]


def admin_hit(client, name, company):
    method, build, _, _ = ADMIN_URLS[name]
    return getattr(client, method)(build(company))


def all_suite_urls():
    return set(OBJECT_URLS) | set(LIST_URLS) | set(ADMIN_URLS) | ACCOUNT_URLS | SPECIAL_URLS


@pytest.fixture(autouse=True)
def fake_presign(monkeypatch):
    monkeypatch.setattr("capture.storage.presign_get", lambda key, ttl=300: "https://s3.test/signed")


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


ANONYMOUS_PAGES = ["dashboard:switch_company"]  # end ANONYMOUS_PAGES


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
```

Several imported helpers (`add_department`, `add_device`, `add_productivity_rule`, `add_token`, `add_windows_account`, `make_employee`, `make_staff`) are not used yet; Tasks 5, 7, 8 and 11 use them in their table entries.

- [ ] **Step 8: Run the new and changed tests**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q audit/tests dashboard/tests/test_isolation.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: no `F` or `E`. The three new audit tests pass, and the isolation suite has the same count as before.

- [ ] **Step 9: Run the full suite.** Expected: 736 passed, no missing migrations, `System check identified no issues`.

- [ ] **Step 10: Commit**

```bash
git add server/audit server/dashboard/tests/helpers.py server/dashboard/tests/test_isolation.py
git commit -m "feat(audit): plan 4c actions, actor and company overrides; general admin-URL isolation table

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---
### Task 2: Report services and the CSV writer

The SQL and the shaping behind the three reports, plus a streaming CSV writer that spreadsheets cannot be tricked by. No URLs yet.

**Files:**
- Modify: `server/dashboard/services/days.py`
- Modify: `server/dashboard/services/durations.py`
- Create: `server/dashboard/services/csv_export.py`
- Create: `server/dashboard/services/reports.py`
- Test: `server/dashboard/tests/test_csv_export.py`, `server/dashboard/tests/test_reports_service.py`

- [ ] **Step 1: Write the failing CSV tests** (`server/dashboard/tests/test_csv_export.py`)

```python
import pytest

from dashboard.services.csv_export import BOM, csv_response, csv_rows, safe_cell


@pytest.mark.parametrize("text", ["=1+1", "+1", "-1", "@SUM(A1)", "\tcmd", "\rcmd"])
def test_cells_that_spreadsheets_would_run_get_a_quote_in_front(text):
    assert safe_cell(text) == "'" + text


def test_plain_text_numbers_and_empty_cells_are_kept():
    assert safe_cell("chrome.exe") == "chrome.exe"
    assert safe_cell("রহিম") == "রহিম"
    assert safe_cell(-5) == -5 and safe_cell(1.25) == 1.25
    assert safe_cell(None) == ""
    assert safe_cell("a=b") == "a=b"


def test_rows_start_with_a_bom_and_quote_commas_and_new_lines():
    lines = list(csv_rows(["Name", "Note"], [["Rahim", "a, b"], ["=HYPERLINK(\"x\")", "two\nlines"]]))
    assert lines[0] == BOM + "Name,Note\r\n"
    assert lines[1] == 'Rahim,"a, b"\r\n'
    assert lines[2] == "\"'=HYPERLINK(\"\"x\"\")\",\"two\nlines\"\r\n"


def test_response_streams_utf8_with_bom_as_an_attachment():
    response = csv_response("argus-test.csv", ["Name"], [["রহিম"]])
    assert response.streaming
    assert response["Content-Type"] == "text/csv; charset=utf-8"
    assert response["Content-Disposition"] == 'attachment; filename="argus-test.csv"'
    body = b"".join(response.streaming_content)
    assert body.startswith(b"\xef\xbb\xbfName\r\n")
    assert body.decode("utf-8-sig") == "Name\r\nরহিম\r\n"
```

- [ ] **Step 2: Write the failing report tests** (`server/dashboard/tests/test_reports_service.py`)

```python
from datetime import date, timedelta

import pytest

from analytics.models import DailySummary
from dashboard.services.reports import (
    MAX_DAYS,
    ReportQuery,
    attendance_rows,
    csv_table,
    parse_report,
    productivity_rows,
    report_data,
    row_count,
    total_row,
    usage_rows,
)
from dashboard.tests.helpers import add_event, add_summary, local, make_employee
from monitoring.models import ActivityEvent, Employee

pytestmark = pytest.mark.django_db
NOW = local(date(2026, 11, 24), 12)
DAY = date(2026, 11, 20)
TZ = "Asia/Dhaka"


def query(kind="productivity", group="employee", start=date(2026, 11, 18), end=date(2026, 11, 24)):
    return ReportQuery(kind, start, end, group)


def scoped_sets(world):
    """What the views pass in: the company's rows (an admin's scope)."""
    company = world.company
    return (
        Employee.objects.filter(company=company),
        ActivityEvent.objects.filter(company=company),
        DailySummary.objects.filter(company=company),
    )


def test_default_range_is_the_last_seven_local_days(company):
    q = parse_report({}, company, now=NOW)
    assert (q.kind, q.group, q.start, q.end, q.clamped, q.days) == (
        "productivity", "employee", date(2026, 11, 18), date(2026, 11, 24), False, 7,
    )
    assert q.filename("csv") == "argus-productivity-20261118-20261124.csv"


def test_a_range_longer_than_92_days_is_cut_from_the_start(company):
    q = parse_report({"from": "2026-01-01", "to": "2026-11-24"}, company, now=NOW)
    assert (q.start, q.end, q.days, q.clamped) == (date(2026, 8, 25), date(2026, 11, 24), MAX_DAYS, True)


def test_reversed_future_and_malformed_dates(company):
    q = parse_report({"from": "2026-11-22", "to": "2026-11-20"}, company, now=NOW)
    assert (q.start, q.end) == (date(2026, 11, 20), date(2026, 11, 22))
    q = parse_report({"from": "2026-11-20", "to": "2027-01-01"}, company, now=NOW)
    assert (q.start, q.end) == (date(2026, 11, 20), date(2026, 11, 24))
    q = parse_report({"from": "yesterday", "to": "nope"}, company, now=NOW)
    assert (q.start, q.end) == (date(2026, 11, 18), date(2026, 11, 24))


def test_unknown_kind_and_group_fall_back(company):
    q = parse_report({"kind": "salaries", "group": "team"}, company, now=NOW)
    assert (q.kind, q.group) == ("productivity", "employee")
    assert parse_report({"kind": "attendance", "group": "department"}, company, now=NOW).params() == {
        "kind": "attendance", "from": "2026-11-18", "to": "2026-11-24", "group": "department",
    }


def test_productivity_by_employee_sums_the_range(world):
    add_summary(world.rahim, DAY, productive_s=3600, unproductive_s=1200, neutral_s=1200, idle_s=600)
    add_summary(world.rahim, DAY + timedelta(days=1), productive_s=1800)
    add_summary(world.rahim, date(2026, 11, 10), productive_s=99999)  # before the range
    add_summary(world.outsider, DAY, productive_s=5000)  # another company
    employees, _, _ = scoped_sets(world)
    karim, rahim = productivity_rows(employees, query())
    assert (karim.label, karim.productive_s, karim.active_s, karim.productivity) == ("Karim", 0, 0, None)
    assert (rahim.label, rahim.productive_s, rahim.unproductive_s, rahim.neutral_s, rahim.idle_s) == (
        "Rahim", 5400, 1200, 1200, 600,
    )
    assert rahim.active_s == 7800 and round(rahim.productivity, 1) == 69.2


def test_productivity_by_department_with_a_total(world):
    nasrin = make_employee(world.company, "Nasrin", world.pharmacy)
    lina = make_employee(world.company, "Lina")
    add_summary(world.rahim, DAY, productive_s=3600)
    add_summary(nasrin, DAY, productive_s=1800, unproductive_s=1800)
    add_summary(lina, DAY, neutral_s=600)
    employees, _, _ = scoped_sets(world)
    rows = productivity_rows(employees, query(group="department"))
    assert [(r.label, r.employees, r.productive_s, r.unproductive_s, r.neutral_s) for r in rows] == [
        ("Pharmacy", 2, 5400, 1800, 0), ("Sales", 1, 0, 0, 0), ("No department", 1, 0, 0, 600),
    ]
    total = total_row(rows)
    assert (total.label, total.employees, total.productive_s, total.active_s) == ("Total", 4, 5400, 7800)


def test_inactive_employees_appear_only_with_time_in_the_range(world):
    gone = make_employee(world.company, "Gone")
    left = make_employee(world.company, "Left")
    Employee.objects.filter(pk__in=[gone.pk, left.pk]).update(active=False)
    add_summary(left, DAY, productive_s=60)
    add_summary(gone, date(2026, 10, 1), productive_s=60)
    employees, _, _ = scoped_sets(world)
    assert [r.label for r in productivity_rows(employees, query())] == ["Karim", "Left", "Rahim"]


def test_usage_clips_events_to_the_range_and_skips_idle(world):
    first = date(2026, 11, 18)
    add_event(world.rahim, local(first - timedelta(days=1), 23, 55), local(first, 0, 5), app="excel.exe")
    add_event(world.rahim, local(DAY, 10), local(DAY, 10, 15), app="chrome.exe", domain="facebook.com")
    add_event(world.rahim, local(DAY, 11), local(DAY, 11, 10), app="chrome.exe", idle=True)
    add_event(world.outsider, local(DAY, 10), local(DAY, 10, 15), app="excel.exe")
    _, events, _ = scoped_sets(world)
    apps = usage_rows(events, "app", query(kind="apps"), TZ)
    assert [(r.group, r.label, r.seconds) for r in apps] == [("Rahim", "chrome.exe", 900), ("Rahim", "excel.exe", 300)]
    domains = usage_rows(events, "domain", query(kind="apps"), TZ)
    assert [(r.group, r.label, r.seconds) for r in domains] == [("Rahim", "facebook.com", 900)]
    with pytest.raises(ValueError):
        usage_rows(events, "title", query(kind="apps"), TZ)


def test_usage_by_department_keeps_the_largest_per_group(world):
    for i, app in enumerate(["a.exe", "b.exe", "c.exe"]):
        add_event(world.rahim, local(DAY, 9, i * 10), local(DAY, 9, i * 10 + 5 + i), app=app)
    add_event(world.karim, local(DAY, 9), local(DAY, 9, 5), app="a.exe")
    _, events, _ = scoped_sets(world)
    rows = usage_rows(events, "app", query(kind="apps", group="department"), TZ, limit_per_group=2)
    assert [(r.group, r.label, r.seconds) for r in rows] == [
        ("Pharmacy", "c.exe", 420), ("Pharmacy", "b.exe", 360), ("Sales", "a.exe", 300),
    ]


def test_attendance_has_one_row_per_employee_day_with_activity(world):
    before = DAY - timedelta(days=1)
    add_summary(
        world.rahim, DAY, productive_s=3000, neutral_s=600, idle_s=300,
        first_activity=local(DAY, 9, 2), last_activity=local(DAY, 17, 45),
    )
    add_summary(world.rahim, DAY + timedelta(days=1))  # rolled up, nothing done
    add_summary(world.karim, before, unproductive_s=60, first_activity=local(before, 10), last_activity=local(before, 10, 1))
    _, _, summaries = scoped_sets(world)
    rows = attendance_rows(summaries, query(kind="attendance"))
    assert [(r.employee, r.department, r.date) for r in rows] == [("Karim", "Sales", before), ("Rahim", "Pharmacy", DAY)]
    assert (rows[1].first, rows[1].last, rows[1].active_s, rows[1].idle_s) == (
        local(DAY, 9, 2), local(DAY, 17, 45), 3600, 300,
    )
    by_department = attendance_rows(summaries, query(kind="attendance", group="department"))
    assert [r.employee for r in by_department] == ["Rahim", "Karim"]


def test_csv_productivity_table(world):
    add_summary(world.rahim, DAY, productive_s=5400, idle_s=1800)
    q = query()
    header, rows = csv_table(q, report_data(q, *scoped_sets(world), TZ), TZ)
    assert header == [
        "Employee", "Productive (h)", "Unproductive (h)", "Neutral (h)", "Idle (h)", "Active (h)", "Productivity %",
    ]
    assert rows == [
        ["Karim", 0.0, 0.0, 0.0, 0.0, 0.0, ""],
        ["Rahim", 1.5, 0.0, 0.0, 0.5, 1.5, 100.0],
        ["Total", 1.5, 0.0, 0.0, 0.5, 1.5, 100.0],
    ]
    q = query(group="department")
    header, rows = csv_table(q, report_data(q, *scoped_sets(world), TZ), TZ)
    assert header[:2] == ["Department", "Employees"] and rows[0][:3] == ["Pharmacy", 1, 1.5]


def test_csv_apps_table(world):
    add_event(world.rahim, local(DAY, 10), local(DAY, 10, 15), app="chrome.exe", domain="facebook.com")
    q = query(kind="apps")
    data = report_data(q, *scoped_sets(world), TZ)
    header, rows = csv_table(q, data, TZ)
    assert header == ["Employee", "Type", "Name", "Hours"]
    assert rows == [["Rahim", "Application", "chrome.exe", 0.25], ["Rahim", "Website", "facebook.com", 0.25]]
    assert row_count(q, data) == 2


def test_csv_attendance_table_uses_local_times(world):
    add_summary(
        world.rahim, DAY, productive_s=7200, idle_s=900,
        first_activity=local(DAY, 9, 5), last_activity=local(DAY, 18, 30),
    )
    q = query(kind="attendance")
    header, rows = csv_table(q, report_data(q, *scoped_sets(world), TZ), TZ)
    assert header == ["Employee", "Department", "Date", "First activity", "Last activity", "Active (h)", "Idle (h)"]
    assert rows == [["Rahim", "Pharmacy", "2026-11-20", "09:05", "18:30", 2.0, 0.25]]
```

- [ ] **Step 3: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_csv_export.py dashboard/tests/test_reports_service.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'dashboard.services.csv_export'` (and `…reports`).

- [ ] **Step 4: Add `iso_day`**

In `server/dashboard/services/days.py`, append:

```python
def iso_day(value):
    """A YYYY-MM-DD string as a date, or None when it is missing or malformed."""
    try:
        return date.fromisoformat(value or "")
    except ValueError:
        return None
```

- [ ] **Step 5: Share the clipped-interval expression**

In `server/dashboard/services/durations.py`, replace the function `durations_by` and everything after it with:

```python
def clipped_duration(start, end):
    """SQL for the part of an activity event inside [start, end), as an interval. Use it on events already
    narrowed with monitoring.activity.overlapping(), so the result is never negative."""
    return ExpressionWrapper(
        Least(F("end"), Value(end)) - Greatest(F("start"), Value(start)), output_field=DurationField()
    )


def durations_by(field, events, start, end, limit=None):
    """Seconds of non-idle activity per app or domain, with each event clipped to [start, end). Largest first.

    `events` must already be scoped. Blank values (no domain) are skipped.
    """
    if field not in FIELDS:
        raise ValueError(f"durations_by field must be one of {FIELDS}, not {field!r}")
    rows = (
        overlapping(events.filter(idle=False), start, end)
        .exclude(**{field: ""})
        .values(field)
        .annotate(total=Sum(clipped_duration(start, end)))
        .order_by("-total", field)
    )
    if limit is not None:
        rows = rows[:limit]
    return with_shares([(r[field], int(r["total"].total_seconds())) for r in rows])
```

- [ ] **Step 6: Write the CSV writer** (`server/dashboard/services/csv_export.py`)

```python
"""Streaming CSV for Excel.

- UTF-8 with a byte-order mark, so Excel opens Bangla names correctly.
- Every text cell is made safe against formula injection: app names, window titles and audit details can
  come from a monitored PC or another user, and a spreadsheet runs a cell that starts with = + - @ or a
  tab/CR as a formula. Such cells get a leading apostrophe. Numbers are written as numbers.
"""
import csv

from django.http import StreamingHttpResponse

BOM = "﻿"
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value):
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        return value
    text = str(value)
    return "'" + text if text.startswith(FORMULA_PREFIXES) else text


class _Echo:
    """A file-like object whose write() returns the line, so csv.writer can feed a generator."""

    def write(self, value):
        return value


def csv_rows(header, rows):
    """CSV lines as strings: the BOM and the header first, then one line per row."""
    writer = csv.writer(_Echo())
    yield BOM + writer.writerow([safe_cell(cell) for cell in header])
    for row in rows:
        yield writer.writerow([safe_cell(cell) for cell in row])


def csv_response(filename, header, rows):
    """A streamed download. `rows` may be any iterable, including a generator over a queryset."""
    response = StreamingHttpResponse(csv_rows(header, rows), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
```

- [ ] **Step 7: Write the report services** (`server/dashboard/services/reports.py`)

```python
"""Reports: productivity, apps & websites, and attendance over a company-local date range.

Every function takes querysets the caller has already scoped (dashboard.scoping.scoped), so a manager's
report covers only their departments' employees. Sums run in SQL.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from django.db.models import Count, Exists, F, OuterRef, Q, Sum
from django.db.models.functions import Coalesce
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from analytics.models import DailySummary
from analytics.rollup import day_bounds
from dashboard.services.days import EARLIEST_DAY, iso_day, local_today
from dashboard.services.durations import clipped_duration
from dashboard.services.employees import productivity
from monitoring.activity import overlapping

MAX_DAYS = 92
DEFAULT_DAYS = 7
# Apps or websites per employee (or department) on the page and in the PDF. The CSV has them all.
TOP_PER_GROUP = 15
# Attendance rows drawn in a PDF. The CSV has them all.
MAX_PDF_ROWS = 2000
KINDS = {
    "productivity": gettext_lazy("Productivity"),
    "apps": gettext_lazy("Apps & websites"),
    "attendance": gettext_lazy("Attendance"),
}
GROUPS = {"employee": gettext_lazy("By employee"), "department": gettext_lazy("By department")}
SUMMARY_FIELDS = ("productive_s", "unproductive_s", "neutral_s", "idle_s")
USAGE_FIELDS = ("app", "domain")
# (id, name) of the grouping, as seen from an ActivityEvent.
USAGE_GROUP_KEYS = {
    "employee": ("employee_id", "employee__name"),
    "department": ("employee__department_id", "employee__department__name"),
}


@dataclass(frozen=True)
class ReportQuery:
    kind: str
    start: date  # first day, inclusive
    end: date  # last day, inclusive
    group: str
    clamped: bool = False  # the asked-for range was longer than MAX_DAYS

    @property
    def days(self):
        return (self.end - self.start).days + 1

    def bounds(self, tz_name):
        """[start, end) of the whole range as UTC datetimes."""
        return day_bounds(self.start, tz_name)[0], day_bounds(self.end, tz_name)[1]

    def params(self):
        return {"kind": self.kind, "from": self.start.isoformat(), "to": self.end.isoformat(), "group": self.group}

    def filename(self, extension):
        return f"argus-{self.kind}-{self.start:%Y%m%d}-{self.end:%Y%m%d}.{extension}"


def parse_report(params, company, now=None):
    """`?kind=&from=&to=&group=`. Dates are company-local, within [EARLIEST_DAY, today], swapped when reversed,
    and cut to the last MAX_DAYS days. Defaults: productivity, the last DEFAULT_DAYS days, by employee."""
    today = local_today(company, now)
    kind = params.get("kind") if params.get("kind") in KINDS else "productivity"
    group = params.get("group") if params.get("group") in GROUPS else "employee"
    end = iso_day(params.get("to")) or today
    start = iso_day(params.get("from")) or end - timedelta(days=DEFAULT_DAYS - 1)
    start, end = (min(max(day, EARLIEST_DAY), today) for day in (start, end))
    if start > end:
        start, end = end, start
    clamped = (end - start).days + 1 > MAX_DAYS
    if clamped:
        start = end - timedelta(days=MAX_DAYS - 1)
    return ReportQuery(kind, start, end, group, clamped)


def _no_department(name):
    return name or _("No department")


@dataclass(frozen=True)
class ProductivityRow:
    label: str
    employees: int
    productive_s: int
    unproductive_s: int
    neutral_s: int
    idle_s: int

    @property
    def active_s(self):
        return self.productive_s + self.unproductive_s + self.neutral_s

    @property
    def productivity(self):
        return productivity(self.productive_s, self.unproductive_s, self.neutral_s)


def _reportable(employees, query):
    """Active employees, plus inactive ones that have a summary in the range."""
    has_time = DailySummary.objects.filter(employee=OuterRef("pk"), date__gte=query.start, date__lte=query.end)
    return employees.filter(Q(active=True) | Exists(has_time))


def productivity_rows(employees, query):
    """One row per employee (or department), summed from DailySummary in SQL. Every reportable employee has a
    row, with zeros when nothing was recorded."""
    in_range = Q(daily_summaries__date__gte=query.start, daily_summaries__date__lte=query.end)
    sums = {f: Coalesce(Sum(f"daily_summaries__{f}", filter=in_range), 0) for f in SUMMARY_FIELDS}
    employees = _reportable(employees, query)
    if query.group == "department":
        rows = (
            employees.values("department_id", "department__name")
            .annotate(n=Count("pk", distinct=True), **sums)
            .order_by(F("department__name").asc(nulls_last=True))
        )
        return [
            ProductivityRow(_no_department(r["department__name"]), r["n"], *(r[f] for f in SUMMARY_FIELDS))
            for r in rows
        ]
    rows = employees.values("pk", "name").annotate(**sums).order_by("name", "pk")
    return [ProductivityRow(r["name"], 1, *(r[f] for f in SUMMARY_FIELDS)) for r in rows]


def total_row(rows):
    return ProductivityRow(
        _("Total"), sum(r.employees for r in rows), *(sum(getattr(r, f) for r in rows) for f in SUMMARY_FIELDS)
    )


@dataclass(frozen=True)
class UsageRow:
    group: str  # the employee's or the department's name
    label: str  # the app or the domain
    seconds: int


def usage_rows(events, field, query, tz_name, limit_per_group=None):
    """Non-idle seconds per (employee or department, app or domain) over the range, each event clipped to it.
    Summed in SQL. Groups in name order; within a group, largest first, at most `limit_per_group`."""
    if field not in USAGE_FIELDS:
        raise ValueError(f"usage_rows field must be one of {USAGE_FIELDS}, not {field!r}")
    start, end = query.bounds(tz_name)
    key_id, key_name = USAGE_GROUP_KEYS[query.group]
    rows = (
        overlapping(events.filter(idle=False, employee__isnull=False), start, end)
        .exclude(**{field: ""})
        .values(key_id, key_name, field)
        .annotate(total=Sum(clipped_duration(start, end)))
        .order_by(F(key_name).asc(nulls_last=True), key_id, "-total", field)
    )
    out, shown = [], {}
    for r in rows:
        seconds = int(r["total"].total_seconds())
        group_id = r[key_id]
        if seconds <= 0 or (limit_per_group is not None and shown.get(group_id, 0) >= limit_per_group):
            continue
        shown[group_id] = shown.get(group_id, 0) + 1
        group = r[key_name] if query.group == "employee" else _no_department(r[key_name])
        out.append(UsageRow(group, r[field], seconds))
    return out


@dataclass(frozen=True)
class AttendanceRow:
    employee: str
    department: str
    date: date
    first: datetime
    last: datetime
    active_s: int
    idle_s: int


def attendance_rows(summaries, query):
    """One row per employee per day with activity: first and last activity and active (non-idle) time."""
    rows = summaries.filter(
        date__gte=query.start, date__lte=query.end, first_activity__isnull=False
    ).select_related("employee__department")
    if query.group == "department":
        rows = rows.order_by(F("employee__department__name").asc(nulls_last=True), "employee__name", "employee_id", "date")
    else:
        rows = rows.order_by("employee__name", "employee_id", "date")
    return [
        AttendanceRow(
            s.employee.name,
            s.employee.department.name if s.employee.department_id else "",
            s.date,
            s.first_activity,
            s.last_activity,
            s.productive_s + s.unproductive_s + s.neutral_s,
            s.idle_s,
        )
        for s in rows
    ]


def report_data(query, employees, events, summaries, tz_name, limit_per_group=None):
    """What the page, the CSV and the PDF show. All three querysets must already be scoped."""
    if query.kind == "productivity":
        rows = productivity_rows(employees, query)
        return {"rows": rows, "total": total_row(rows)}
    if query.kind == "apps":
        return {
            "apps": usage_rows(events, "app", query, tz_name, limit_per_group),
            "domains": usage_rows(events, "domain", query, tz_name, limit_per_group),
        }
    return {"rows": attendance_rows(summaries, query)}


def row_count(query, data):
    if query.kind == "apps":
        return len(data["apps"]) + len(data["domains"])
    return len(data["rows"])


def cut_for_pdf(query, data, limit=None):
    """The PDF draws at most MAX_PDF_ROWS attendance rows. Returns (data, whether rows were cut)."""
    limit = MAX_PDF_ROWS if limit is None else limit
    if query.kind == "attendance" and len(data["rows"]) > limit:
        return {**data, "rows": data["rows"][:limit]}, True
    return data, False


def hours(seconds):
    return round(seconds / 3600, 2)


def _clock(moment, tz):
    return moment.astimezone(tz).strftime("%H:%M") if moment else ""


def csv_table(query, data, tz_name):
    """(header, rows) for the CSV export. Durations are hours with two decimals; times are company-local."""
    by_department = query.group == "department"
    group = _("Department") if by_department else _("Employee")
    if query.kind == "productivity":
        header = [group, _("Employees")] if by_department else [group]
        header += [
            _("Productive (h)"), _("Unproductive (h)"), _("Neutral (h)"), _("Idle (h)"), _("Active (h)"),
            _("Productivity %"),
        ]
        rows = []
        for r in [*data["rows"], data["total"]]:
            cells = [r.label, r.employees] if by_department else [r.label]
            cells += [hours(r.productive_s), hours(r.unproductive_s), hours(r.neutral_s), hours(r.idle_s), hours(r.active_s)]
            cells.append("" if r.productivity is None else round(r.productivity, 1))
            rows.append(cells)
        return header, rows
    if query.kind == "apps":
        header = [group, _("Type"), _("Name"), _("Hours")]
        rows = [[r.group, _("Application"), r.label, hours(r.seconds)] for r in data["apps"]]
        rows += [[r.group, _("Website"), r.label, hours(r.seconds)] for r in data["domains"]]
        return header, rows
    tz = ZoneInfo(tz_name)
    header = [_("Employee"), _("Department"), _("Date"), _("First activity"), _("Last activity"), _("Active (h)"), _("Idle (h)")]
    rows = [
        [r.employee, r.department, r.date.isoformat(), _clock(r.first, tz), _clock(r.last, tz), hours(r.active_s), hours(r.idle_s)]
        for r in data["rows"]
    ]
    return header, rows
```

- [ ] **Step 8: Run the new tests**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_csv_export.py dashboard/tests/test_reports_service.py dashboard/tests/test_overview_numbers.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: no `F` or `E`. The new modules have 22 tests (9 + 13). The overview tests still pass after the `durations_by` refactor.

- [ ] **Step 9: Run the full suite.** Expected: 758 passed.

- [ ] **Step 10: Commit**

```bash
git add server/dashboard/services server/dashboard/tests/test_csv_export.py server/dashboard/tests/test_reports_service.py
git commit -m "feat(dashboard): report services (productivity, apps and websites, attendance) and a safe streaming CSV writer

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---
### Task 3: Reports page and CSV export

**Files:**
- Create: `server/dashboard/views/reports.py`
- Modify: `server/dashboard/urls.py`
- Create: `server/dashboard/templates/dashboard/reports/page.html`, `_productivity.html`, `_productivity_row.html`, `_usage.html`, `_attendance.html`
- Modify: `server/dashboard/templates/dashboard/app.html` (sidebar entry)
- Modify: `server/dashboard/static/dashboard/argus.css`
- Modify: `server/dashboard/tests/test_isolation.py`
- Test: `server/dashboard/tests/test_reports_pages.py`

- [ ] **Step 1: Write the failing tests** (`server/dashboard/tests/test_reports_pages.py`)

```python
from datetime import timedelta

import pytest

from accounts.models import Role
from audit.models import AuditLog
from dashboard.services.days import local_today
from dashboard.tests.helpers import add_event, add_summary, local, login_as

pytestmark = pytest.mark.django_db
PAGE = "/app/reports"
CSV = "/app/reports/export.csv"


def csv_text(response):
    assert response.status_code == 200
    return b"".join(response.streaming_content).decode("utf-8-sig")


def test_reports_default_to_the_last_seven_local_days(admin_client, world):
    today = local_today(world.company)
    html = admin_client.get(PAGE).content.decode()
    assert f'name="from" value="{today - timedelta(days=6):%Y-%m-%d}"' in html
    assert f'name="to" value="{today:%Y-%m-%d}"' in html
    assert 'aria-current="page">Productivity</a>' in html


def test_productivity_numbers_on_the_page(admin_client, world):
    day = local_today(world.company) - timedelta(days=1)
    add_summary(world.rahim, day, productive_s=7200, unproductive_s=1800, idle_s=600)
    html = admin_client.get(PAGE).content.decode()
    assert "2h 00m" in html and "30m" in html and "80%" in html
    assert "<tfoot>" in html and "Total" in html


def test_department_grouping_on_the_page(admin_client, world):
    html = admin_client.get(PAGE + "?group=department").content.decode()
    assert "Pharmacy" in html and "Sales" in html and ">Employees</th>" in html


def test_apps_report_lists_apps_and_websites_per_employee(admin_client, world):
    day = local_today(world.company) - timedelta(days=1)
    add_event(world.rahim, local(day, 10), local(day, 10, 15), app="excel.exe", domain="")
    add_event(world.rahim, local(day, 11), local(day, 11, 10), app="chrome.exe", domain="daraz.com.bd")
    html = admin_client.get(PAGE + "?kind=apps").content.decode()
    assert "excel.exe" in html and "daraz.com.bd" in html and '<h3 class="group-head">Rahim</h3>' in html


def test_attendance_shows_company_local_first_and_last_activity(admin_client, world):
    day = local_today(world.company) - timedelta(days=1)
    add_summary(world.rahim, day, productive_s=3600, first_activity=local(day, 9, 5), last_activity=local(day, 17, 40))
    html = admin_client.get(PAGE + "?kind=attendance").content.decode()
    assert "09:05" in html and "17:40" in html and "1h 00m" in html


def test_long_ranges_are_cut_with_a_note(admin_client, world):
    today = local_today(world.company)
    html = admin_client.get(f"{PAGE}?from={today - timedelta(days=200):%Y-%m-%d}&to={today:%Y-%m-%d}").content.decode()
    assert "at most 92 days" in html
    assert f'name="from" value="{today - timedelta(days=91):%Y-%m-%d}"' in html


def test_csv_export_has_a_bom_a_header_and_is_audited(admin_client, world, company_admin):
    day = local_today(world.company) - timedelta(days=1)
    add_summary(world.rahim, day, productive_s=5400)
    r = admin_client.get(CSV + f"?from={day:%Y-%m-%d}&to={day:%Y-%m-%d}")
    assert r["Content-Disposition"] == f'attachment; filename="argus-productivity-{day:%Y%m%d}-{day:%Y%m%d}.csv"'
    lines = csv_text(r).splitlines()
    assert lines[0].startswith("Employee,Productive (h)")
    assert "Rahim,1.5,0.0,0.0,0.0,1.5,100.0" in lines
    row = AuditLog.objects.get(action=AuditLog.Action.REPORT_EXPORT)
    assert row.user == company_admin and row.company == world.company and row.target == "report:productivity"
    assert row.extra == {
        "format": "csv", "rows": 3, "kind": "productivity", "from": day.isoformat(), "to": day.isoformat(), "group": "employee",
    }


def test_csv_export_escapes_formulas_from_captured_app_names(admin_client, world):
    day = local_today(world.company) - timedelta(days=1)
    add_event(world.rahim, local(day, 10), local(day, 10, 15), app="=cmd|' /C calc'!A0", domain="")
    text = csv_text(admin_client.get(CSV + "?kind=apps"))
    assert "'=cmd|' /C calc'!A0" in text
    assert ",=cmd" not in text


def test_reports_are_in_the_sidebar_for_managers_too(client, make_user, world, company):
    login_as(client, make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy]))
    html = client.get("/app/").content.decode()
    assert 'href="/app/reports"' in html
    assert client.get(PAGE).status_code == 200
```

- [ ] **Step 2: Add the isolation entries**

In `server/dashboard/tests/test_isolation.py`:

Directly above `]  # end LIST_URLS`, add:

```python
    "dashboard:reports",
```

Directly above `def all_suite_urls():`, add:

```python
def csv_body(response):
    assert response.status_code == 200
    return b"".join(response.streaming_content).decode("utf-8-sig")


# Report exports: name -> body(response) as text. Covered by the scoped and anonymous tests at the end.
REPORT_EXPORTS = {
    "dashboard:report_csv": csv_body,
}  # end REPORT_EXPORTS
```

Replace the function `all_suite_urls` with:

```python
def all_suite_urls():
    return set(OBJECT_URLS) | set(LIST_URLS) | set(ADMIN_URLS) | ACCOUNT_URLS | SPECIAL_URLS | set(REPORT_EXPORTS)
```

Append at the end of the file:

```python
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
```

- [ ] **Step 3: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_reports_pages.py dashboard/tests/test_isolation.py`
Expected: FAIL. The pages return 404, and `reverse` raises `NoReverseMatch: 'reports'`.

- [ ] **Step 4: Write the views** (`server/dashboard/views/reports.py`)

```python
from urllib.parse import urlencode

from django.shortcuts import render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET

from analytics.models import DailySummary
from audit.log import audit
from audit.models import AuditLog
from dashboard.scoping import scoped
from dashboard.services.csv_export import csv_response
from dashboard.services.days import local_today
from dashboard.services.reports import (
    GROUPS,
    KINDS,
    MAX_DAYS,
    TOP_PER_GROUP,
    csv_table,
    parse_report,
    report_data,
)
from monitoring.models import ActivityEvent, Employee


def _context(request, query, limit_per_group):
    """The report itself, shared by the page and the exports. Every queryset is scoped to the viewer."""
    data = report_data(
        query,
        scoped(Employee.objects.all(), request),
        scoped(ActivityEvent.objects.all(), request),
        scoped(DailySummary.objects.all(), request),
        request.company.timezone,
        limit_per_group,
    )
    return {
        "query": query,
        "company": request.company,
        "title": KINDS[query.kind],
        "group_label": _("Department") if query.group == "department" else _("Employee"),
        **data,
    }


def _audit_export(request, query, fmt, rows):
    audit(request, AuditLog.Action.REPORT_EXPORT, target=f"report:{query.kind}", format=fmt, rows=rows, **query.params())


@require_GET
def reports_page(request):
    query = parse_report(request.GET, request.company)
    params = query.params()
    context = _context(request, query, TOP_PER_GROUP)
    context.update(
        {
            "nav": "reports",
            "tabs": [(value, label, urlencode({**params, "kind": value})) for value, label in KINDS.items()],
            "groups": list(GROUPS.items()),
            "today": local_today(request.company),
            "max_days": MAX_DAYS,
            "export_query": urlencode(params),
        }
    )
    return render(request, "dashboard/reports/page.html", context)


@require_GET
def report_csv(request):
    query = parse_report(request.GET, request.company)
    context = _context(request, query, None)
    header, rows = csv_table(query, context, request.company.timezone)
    _audit_export(request, query, "csv", len(rows))
    return csv_response(query.filename("csv"), header, rows)
```

`csv_table` reads only the data keys of the context (`rows`, `total`, `apps`, `domains`), so passing the whole context is fine.

- [ ] **Step 5: Add the URLs**

In `server/dashboard/urls.py`, replace the `from dashboard.views import …` line with:

```python
from dashboard.views import (
    alert_rules,
    alerts,
    auth,
    company,
    employees,
    media,
    overview,
    recordings,
    reports,
    search,
    twofactor,
)
```

and directly after the line `    path("alerts/<int:pk>/ack", alerts.alert_ack, name="alert_ack"),` add:

```python
    path("reports", reports.reports_page, name="reports"),
    path("reports/export.csv", reports.report_csv, name="report_csv"),
```

- [ ] **Step 6: Write the templates**

`server/dashboard/templates/dashboard/reports/page.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "Reports" %} · Argus{% endblock %}
{% block content %}
<div class="page-head">
  <h1>{% translate "Reports" %}</h1>
  <div class="row-actions">
    <a class="btn" href="{% url 'dashboard:report_csv' %}?{{ export_query }}">{% translate "Download CSV" %}</a>
  </div>
</div>
<nav class="tabs" aria-label="{% translate 'Report' %}">
  {% for value, label, qs in tabs %}
  <a href="?{{ qs }}"{% if value == query.kind %} aria-current="page"{% endif %}>{{ label }}</a>
  {% endfor %}
</nav>
<form class="card section filters" method="get" action="{% url 'dashboard:reports' %}">
  <input type="hidden" name="kind" value="{{ query.kind }}">
  <div class="field">
    <label for="r-from">{% translate "From" %}</label>
    <input type="date" id="r-from" name="from" value="{{ query.start|date:'Y-m-d' }}" max="{{ today|date:'Y-m-d' }}">
  </div>
  <div class="field">
    <label for="r-to">{% translate "To" %}</label>
    <input type="date" id="r-to" name="to" value="{{ query.end|date:'Y-m-d' }}" max="{{ today|date:'Y-m-d' }}">
  </div>
  <div class="field">
    <label for="r-group">{% translate "Group" %}</label>
    <select id="r-group" name="group">
      {% for value, label in groups %}<option value="{{ value }}"{% if value == query.group %} selected{% endif %}>{{ label }}</option>{% endfor %}
    </select>
  </div>
  <div class="form-actions"><button class="btn btn-primary" type="submit">{% translate "Show" %}</button></div>
</form>
{% if query.clamped %}
<p class="notice">{% blocktranslate with n=max_days start=query.start|date:"j M Y" %}A report covers at most {{ n }} days, so this one starts on {{ start }}.{% endblocktranslate %}</p>
{% endif %}
<p class="muted">{% blocktranslate with start=query.start|date:"j M Y" end=query.end|date:"j M Y" tz=company.timezone %}{{ start }} to {{ end }}, times in {{ tz }}.{% endblocktranslate %}</p>
{% if query.kind == "productivity" %}
<section class="card section">{% include "dashboard/reports/_productivity.html" %}</section>
{% elif query.kind == "apps" %}
<div class="grid grid-2">
  <section class="card" aria-labelledby="h-apps">
    <h2 id="h-apps">{% translate "Applications" %}</h2>
    {% include "dashboard/reports/_usage.html" with rows=apps heading=_("Application") %}
  </section>
  <section class="card" aria-labelledby="h-sites">
    <h2 id="h-sites">{% translate "Websites" %}</h2>
    {% include "dashboard/reports/_usage.html" with rows=domains heading=_("Website") %}
  </section>
</div>
{% else %}
<section class="card section">{% include "dashboard/reports/_attendance.html" %}</section>
{% endif %}
{% endblock %}
```

`server/dashboard/templates/dashboard/reports/_productivity.html`:

```django
{% load i18n %}
{% if rows %}
<table class="table stack">
  <thead>
    <tr>
      <th scope="col">{{ group_label }}</th>
      {% if query.group == "department" %}<th scope="col" class="num">{% translate "Employees" %}</th>{% endif %}
      <th scope="col" class="num">{% translate "Productive" %}</th>
      <th scope="col" class="num">{% translate "Unproductive" %}</th>
      <th scope="col" class="num">{% translate "Neutral" %}</th>
      <th scope="col" class="num">{% translate "Idle" %}</th>
      <th scope="col" class="num">{% translate "Productivity" %}</th>
    </tr>
  </thead>
  <tbody>
    {% for row in rows %}{% include "dashboard/reports/_productivity_row.html" %}{% endfor %}
  </tbody>
  <tfoot>
    {% include "dashboard/reports/_productivity_row.html" with row=total %}
  </tfoot>
</table>
{% else %}
<p class="empty">{% translate "No employees to report on." %}</p>
{% endif %}
```

`server/dashboard/templates/dashboard/reports/_productivity_row.html`:

```django
{% load i18n argus_tags %}<tr>
  <td data-label="{{ group_label }}">{{ row.label }}</td>
  {% if query.group == "department" %}<td class="num" data-label="{% translate 'Employees' %}">{{ row.employees }}</td>{% endif %}
  <td class="num" data-label="{% translate 'Productive' %}">{{ row.productive_s|hm }}</td>
  <td class="num" data-label="{% translate 'Unproductive' %}">{{ row.unproductive_s|hm }}</td>
  <td class="num" data-label="{% translate 'Neutral' %}">{{ row.neutral_s|hm }}</td>
  <td class="num" data-label="{% translate 'Idle' %}">{{ row.idle_s|hm }}</td>
  <td class="num" data-label="{% translate 'Productivity' %}">{{ row.productivity|pct }}</td>
</tr>
```

`server/dashboard/templates/dashboard/reports/_usage.html`:

```django
{% load i18n argus_tags %}
{% regroup rows by group as buckets %}
{% for g in buckets %}
<h3 class="group-head">{{ g.grouper }}</h3>
<table class="table stack">
  <thead><tr><th scope="col">{{ heading }}</th><th scope="col" class="num">{% translate "Time" %}</th></tr></thead>
  <tbody>
    {% for row in g.list %}
    <tr>
      <td data-label="{{ heading }}">{{ row.label }}</td>
      <td class="num" data-label="{% translate 'Time' %}">{{ row.seconds|hm }}</td>
    </tr>
    {% endfor %}
  </tbody>
</table>
{% empty %}
<p class="empty">{% translate "Nothing recorded in this range." %}</p>
{% endfor %}
```

`server/dashboard/templates/dashboard/reports/_attendance.html`:

```django
{% load i18n argus_tags %}
{% if rows %}
<table class="table stack">
  <thead>
    <tr>
      <th scope="col">{% translate "Employee" %}</th>
      <th scope="col">{% translate "Department" %}</th>
      <th scope="col">{% translate "Date" %}</th>
      <th scope="col" class="num">{% translate "First activity" %}</th>
      <th scope="col" class="num">{% translate "Last activity" %}</th>
      <th scope="col" class="num">{% translate "Active" %}</th>
    </tr>
  </thead>
  <tbody>
    {% for row in rows %}
    <tr>
      <td data-label="{% translate 'Employee' %}">{{ row.employee }}</td>
      <td data-label="{% translate 'Department' %}">{{ row.department|default:"—" }}</td>
      <td data-label="{% translate 'Date' %}">{{ row.date|date:"D j M" }}</td>
      <td class="num" data-label="{% translate 'First activity' %}">{{ row.first|date:"H:i" }}</td>
      <td class="num" data-label="{% translate 'Last activity' %}">{{ row.last|date:"H:i" }}</td>
      <td class="num" data-label="{% translate 'Active' %}">{{ row.active_s|hm }}</td>
    </tr>
    {% endfor %}
  </tbody>
</table>
{% else %}
<p class="empty">{% translate "No activity in this range." %}</p>
{% endif %}
```

- [ ] **Step 7: Add the sidebar entry**

In `server/dashboard/templates/dashboard/app.html`, directly after the line that starts with `      <a href="{% url 'dashboard:alerts' %}"`, add:

```django
      <a href="{% url 'dashboard:reports' %}"{% if nav == "reports" %} aria-current="page"{% endif %}>{% translate "Reports" %}</a>
```

- [ ] **Step 8: Add the CSS**

Append to `server/dashboard/static/dashboard/argus.css`:

```css

/* Plan 4c. Reports: the totals row, group headings, and a totals row that stays a card on phones. */
.table tfoot td { border-bottom: 0; font-weight: 650; }
.group-head { margin: 1rem 0 0.25rem; font-size: 0.9375rem; overflow-wrap: anywhere; }
.group-head:first-of-type { margin-top: 0.25rem; }
@media (max-width: 767.98px) {
  .stack tfoot { display: block; width: 100%; }
}
```

- [ ] **Step 9: Run the tests**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_reports_pages.py dashboard/tests/test_isolation.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: no `F` or `E`. `test_reports_pages.py` has 9 tests.

- [ ] **Step 10: Run the full suite.** Expected: 771 passed (758 + 9 + 4 isolation).

- [ ] **Step 11: Commit**

```bash
git add server/dashboard
git commit -m "feat(dashboard): reports page (productivity, apps and websites, attendance) and CSV export

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---
### Task 4: PDF export with WeasyPrint

**Files:**
- Modify: `server/Dockerfile`
- Modify: `server/requirements.txt`, `server/requirements-dev.txt`
- Create: `server/dashboard/services/pdf.py`
- Modify: `server/dashboard/views/reports.py` (full replacement)
- Modify: `server/dashboard/urls.py`
- Create: `server/dashboard/templates/dashboard/reports/print.html`
- Modify: `server/dashboard/templates/dashboard/reports/page.html`
- Modify: `server/dashboard/tests/test_isolation.py`
- Test: `server/dashboard/tests/test_report_pdf.py`

- [ ] **Step 1: Add the system packages and the Python packages**

Replace `server/Dockerfile` with:

```dockerfile
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# ffmpeg: thumbnails. pango, pangoft2 and harfbuzz-subset: WeasyPrint (PDF reports).
# fonts-noto-core has Noto Sans and Noto Sans Bengali, so Bangla names render; DejaVu is the last fallback.
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg \
        libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 \
        fonts-noto-core fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt requirements-dev.txt ./
RUN pip install --no-cache-dir -r requirements-dev.txt
COPY . .
CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]
```

Append to `server/requirements.txt`:

```text
weasyprint==68.1
```

Append to `server/requirements-dev.txt`:

```text
pypdf>=6.0,<8
```

- [ ] **Step 2: Rebuild the image and check WeasyPrint in it**

Run: `docker compose -f docker-compose.dev.yml build web`
Expected: the build finishes.

Run: `docker compose -f docker-compose.dev.yml run --rm --no-deps web python -c "import weasyprint; print(weasyprint.__version__); print(weasyprint.HTML(string='<p>রহিম</p>').write_pdf()[:5])"`
Expected: `68.1` then `b'%PDF-'`.

Run: `docker compose -f docker-compose.dev.yml run --rm --no-deps web sh -c "fc-list | grep -c 'Noto Sans Bengali'"`
Expected: a number of 1 or more.

- [ ] **Step 3: Write the failing tests** (`server/dashboard/tests/test_report_pdf.py`)

```python
from datetime import date, timedelta
from io import BytesIO

import pytest
from pypdf import PdfReader

from audit.models import AuditLog
from dashboard.services.days import local_today
from dashboard.services.pdf import html_to_pdf
from dashboard.services.reports import ReportQuery, cut_for_pdf
from dashboard.tests.helpers import add_summary, local, make_employee

pytestmark = pytest.mark.django_db
PDF = "/app/reports/export.pdf"


def fonts_and_text(pdf):
    page = PdfReader(BytesIO(pdf)).pages[0]
    fonts = [str(font.get_object()["/BaseFont"]) for font in page["/Resources"]["/Font"].values()]
    return fonts, page.extract_text()


def test_html_becomes_a_pdf():
    assert html_to_pdf("<p>Hello</p>").startswith(b"%PDF-")


def test_bangla_names_are_drawn_with_a_bengali_font():
    pdf = html_to_pdf('<p style="font-family: \'Noto Sans\', \'Noto Sans Bengali\', sans-serif">রহিম Rahim</p>')
    fonts, text = fonts_and_text(pdf)
    assert any("Bengali" in name for name in fonts), fonts
    assert "রহিম" in text and "Rahim" in text


def test_every_url_goes_to_the_refusing_fetcher(monkeypatch):
    asked = []

    def refuse(url, *args, **kwargs):
        asked.append(url)
        raise ValueError("refused")

    monkeypatch.setattr("dashboard.services.pdf._refuse", refuse)
    pdf = html_to_pdf('<img src="http://192.0.2.1/x.png"><p>ok</p>')
    assert pdf.startswith(b"%PDF-") and asked == ["http://192.0.2.1/x.png"]


def test_long_attendance_is_cut_for_the_pdf():
    q = ReportQuery("attendance", date(2026, 11, 1), date(2026, 11, 2), "employee")
    data, cut = cut_for_pdf(q, {"rows": [1, 2, 3]}, limit=2)
    assert data["rows"] == [1, 2] and cut
    assert cut_for_pdf(q, {"rows": [1, 2]}, limit=2) == ({"rows": [1, 2]}, False)


def test_pdf_export_renders_bangla_names_and_is_audited(admin_client, world, company_admin):
    day = local_today(world.company) - timedelta(days=1)
    rahim_bn = make_employee(world.company, "রহিম উদ্দিন", world.pharmacy)
    add_summary(rahim_bn, day, productive_s=3600, first_activity=local(day, 9), last_activity=local(day, 17))
    r = admin_client.get(PDF + "?kind=attendance")
    assert r.status_code == 200 and r["Content-Type"] == "application/pdf"
    assert r["Content-Disposition"].startswith('attachment; filename="argus-attendance-')
    assert r.content.startswith(b"%PDF-")
    fonts, text = fonts_and_text(r.content)
    assert "রহিম" in text and any("Bengali" in name for name in fonts)
    row = AuditLog.objects.get(action=AuditLog.Action.REPORT_EXPORT)
    assert row.user == company_admin and row.extra["format"] == "pdf" and row.extra["kind"] == "attendance"
    assert row.extra["rows"] == 1


def test_the_page_links_to_both_exports(admin_client, world):
    html = admin_client.get("/app/reports?kind=apps").content.decode()
    assert 'href="/app/reports/export.csv?kind=apps&amp;' in html
    assert 'href="/app/reports/export.pdf?kind=apps&amp;' in html
```

- [ ] **Step 4: Add the isolation entries**

In `server/dashboard/tests/test_isolation.py`:

Directly above `}  # end REPORT_EXPORTS`, add:

```python
    "dashboard:report_pdf": lambda response: response.content.decode(),
```

Directly below the `fake_presign` fixture, add:

```python
@pytest.fixture(autouse=True)
def fake_pdf(monkeypatch):
    """The PDF export's bytes are its HTML here, so the scoped-names test can read them."""
    monkeypatch.setattr("dashboard.views.reports.html_to_pdf", lambda html: b"%PDF-" + html.encode())
```

- [ ] **Step 5: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_report_pdf.py dashboard/tests/test_isolation.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'dashboard.services.pdf'`.

- [ ] **Step 6: Write the PDF service** (`server/dashboard/services/pdf.py`)

```python
"""PDF reports with WeasyPrint.

The HTML is our own template with inline CSS. Any URL in it (an image, a stylesheet) is refused, so a value
that ended up in the HTML can never make the server fetch a URL or read a local file.
"""


def _refuse(url, *args, **kwargs):
    raise ValueError(f"PDF reports load nothing from outside the document ({url!r})")


def html_to_pdf(html):
    # Imported here: loading pango takes a moment, and only exports need it.
    from weasyprint import HTML

    return HTML(string=html, base_url=None, url_fetcher=_refuse).write_pdf()
```

- [ ] **Step 7: Add the PDF view**

Replace `server/dashboard/views/reports.py` with:

```python
from urllib.parse import urlencode

from django.http import HttpResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET

from analytics.models import DailySummary
from audit.log import audit
from audit.models import AuditLog
from dashboard.scoping import scoped
from dashboard.services.csv_export import csv_response
from dashboard.services.days import local_today
from dashboard.services.pdf import html_to_pdf
from dashboard.services.reports import (
    GROUPS,
    KINDS,
    MAX_DAYS,
    MAX_PDF_ROWS,
    TOP_PER_GROUP,
    csv_table,
    cut_for_pdf,
    parse_report,
    report_data,
    row_count,
)
from monitoring.models import ActivityEvent, Employee


def _context(request, query, limit_per_group):
    """The report itself, shared by the page and the exports. Every queryset is scoped to the viewer."""
    data = report_data(
        query,
        scoped(Employee.objects.all(), request),
        scoped(ActivityEvent.objects.all(), request),
        scoped(DailySummary.objects.all(), request),
        request.company.timezone,
        limit_per_group,
    )
    return {
        "query": query,
        "company": request.company,
        "title": KINDS[query.kind],
        "group_label": _("Department") if query.group == "department" else _("Employee"),
        **data,
    }


def _audit_export(request, query, fmt, rows):
    audit(request, AuditLog.Action.REPORT_EXPORT, target=f"report:{query.kind}", format=fmt, rows=rows, **query.params())


@require_GET
def reports_page(request):
    query = parse_report(request.GET, request.company)
    params = query.params()
    context = _context(request, query, TOP_PER_GROUP)
    context.update(
        {
            "nav": "reports",
            "tabs": [(value, label, urlencode({**params, "kind": value})) for value, label in KINDS.items()],
            "groups": list(GROUPS.items()),
            "today": local_today(request.company),
            "max_days": MAX_DAYS,
            "export_query": urlencode(params),
        }
    )
    return render(request, "dashboard/reports/page.html", context)


@require_GET
def report_csv(request):
    query = parse_report(request.GET, request.company)
    context = _context(request, query, None)
    header, rows = csv_table(query, context, request.company.timezone)
    _audit_export(request, query, "csv", len(rows))
    return csv_response(query.filename("csv"), header, rows)


@require_GET
def report_pdf(request):
    query = parse_report(request.GET, request.company)
    context, cut = cut_for_pdf(query, _context(request, query, TOP_PER_GROUP))
    context.update({"cut": cut, "max_pdf_rows": MAX_PDF_ROWS, "generated": timezone.now()})
    pdf = html_to_pdf(render_to_string("dashboard/reports/print.html", context, request=request))
    _audit_export(request, query, "pdf", row_count(query, context))
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{query.filename("pdf")}"'
    return response
```

- [ ] **Step 8: Add the URL**

In `server/dashboard/urls.py`, directly after the line `    path("reports/export.csv", reports.report_csv, name="report_csv"),` add:

```python
    path("reports/export.pdf", reports.report_pdf, name="report_pdf"),
```

- [ ] **Step 9: Write the print template** (`server/dashboard/templates/dashboard/reports/print.html`)

It reuses the page's table partials. The `.stack` card layout lives in `argus.css`, which the PDF does not load, so the tables print as plain tables.

```django
{% load i18n %}<!doctype html>
{% get_current_language as LANGUAGE_CODE %}
<html lang="{{ LANGUAGE_CODE }}">
<head>
<meta charset="utf-8">
<title>{{ title }} · {{ company.name }}</title>
<style>
  @page {
    size: A4 landscape;
    margin: 14mm 12mm;
    @bottom-left { content: "Argus"; font-size: 8pt; color: #5b6676; }
    @bottom-right { content: counter(page) " / " counter(pages); font-size: 8pt; color: #5b6676; }
  }
  body { margin: 0; color: #16202a; font-family: "Noto Sans", "Noto Sans Bengali", "DejaVu Sans", sans-serif; font-size: 9pt; line-height: 1.4; }
  h1 { margin: 0 0 1.5mm; font-size: 15pt; }
  h2 { margin: 6mm 0 2mm; font-size: 11pt; }
  .group-head { margin: 4mm 0 1mm; font-size: 9.5pt; }
  .meta { margin: 0 0 5mm; color: #5b6676; }
  table { width: 100%; border-collapse: collapse; margin-bottom: 2mm; }
  thead { display: table-header-group; }
  tr { page-break-inside: avoid; }
  th, td { padding: 1.4mm 2mm; border-bottom: 0.3mm solid #dce0e6; text-align: left; vertical-align: top; }
  th { color: #5b6676; font-size: 7.5pt; font-weight: 600; letter-spacing: 0.03em; text-transform: uppercase; }
  .num { text-align: right; white-space: nowrap; }
  tfoot td { border-bottom: 0; font-weight: 700; }
  .empty { color: #5b6676; }
  .note { margin: 4mm 0 0; color: #c43c3c; }
</style>
</head>
<body>
<h1>{{ title }}</h1>
<p class="meta">
  {{ company.name }} ·
  {% blocktranslate with start=query.start|date:"j M Y" end=query.end|date:"j M Y" %}{{ start }} to {{ end }}{% endblocktranslate %} ·
  {% if query.group == "department" %}{% translate "By department" %}{% else %}{% translate "By employee" %}{% endif %} ·
  {% blocktranslate with tz=company.timezone %}times in {{ tz }}{% endblocktranslate %} ·
  {% blocktranslate with at=generated|date:"j M Y H:i" %}made {{ at }}{% endblocktranslate %}
</p>
{% if query.kind == "productivity" %}
{% include "dashboard/reports/_productivity.html" %}
{% elif query.kind == "apps" %}
<h2>{% translate "Applications" %}</h2>
{% include "dashboard/reports/_usage.html" with rows=apps heading=_("Application") %}
<h2>{% translate "Websites" %}</h2>
{% include "dashboard/reports/_usage.html" with rows=domains heading=_("Website") %}
{% else %}
{% include "dashboard/reports/_attendance.html" %}
{% endif %}
{% if cut %}
<p class="note">{% blocktranslate with n=max_pdf_rows %}Only the first {{ n }} rows are in this PDF. Download the CSV for all of them.{% endblocktranslate %}</p>
{% endif %}
{% if query.kind == "apps" %}
<p class="meta">{% blocktranslate %}The top 15 per row group. The CSV has every app and website.{% endblocktranslate %}</p>
{% endif %}
</body>
</html>
```

Nothing from the database goes inside `<style>`: text there is not HTML, so autoescape would not protect it.

- [ ] **Step 10: Link the PDF from the page**

In `server/dashboard/templates/dashboard/reports/page.html`, replace:

```django
    <a class="btn" href="{% url 'dashboard:report_csv' %}?{{ export_query }}">{% translate "Download CSV" %}</a>
```

with:

```django
    <a class="btn" href="{% url 'dashboard:report_csv' %}?{{ export_query }}">{% translate "Download CSV" %}</a>
    <a class="btn" href="{% url 'dashboard:report_pdf' %}?{{ export_query }}">{% translate "Download PDF" %}</a>
```

- [ ] **Step 11: Run the tests**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_report_pdf.py dashboard/tests/test_isolation.py dashboard/tests/test_reports_pages.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: no `F` or `E`. `test_report_pdf.py` has 6 tests.

- [ ] **Step 12: Run the full suite.** Expected: 779 passed (771 + 6 + 2 isolation).

- [ ] **Step 13: Commit**

```bash
git add server/Dockerfile server/requirements.txt server/requirements-dev.txt server/dashboard
git commit -m "feat(dashboard): PDF report export with WeasyPrint 68.1, Bengali fonts in the image, no external fetches

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---
### Task 5: Settings home and productivity rules

The settings area starts here: a home page that lists the sections, and the productivity-rules editor.

When a rule changes, every (employee, day) that has a `DailySummary` in the company's last 31 local days is marked dirty, using the existing `analytics.dirty.mark_dates`. `rollup_recent` runs every 10 minutes and recomputes those days with the new rules. Older days keep the rules they were counted with. Days without a summary had no activity, so there is nothing to recompute.

**Files:**
- Create: `server/dashboard/services/saving.py`, `server/dashboard/services/recompute.py`, `server/dashboard/services/productivity_rules.py`
- Create: `server/dashboard/views/settings_index.py`, `server/dashboard/views/settings_rules.py`
- Modify: `server/dashboard/urls.py`
- Create: `server/dashboard/templates/dashboard/partials/form_fields.html`, `settings/_back.html`, `settings/index.html`, `settings/rules.html`, `settings/rule_form.html`
- Modify: `server/dashboard/templates/dashboard/app.html`
- Modify: `server/dashboard/static/dashboard/argus.css`
- Modify: `server/dashboard/tests/test_isolation.py`
- Test: `server/dashboard/tests/test_settings_rules.py`

- [ ] **Step 1: Write the failing tests** (`server/dashboard/tests/test_settings_rules.py`)

```python
from datetime import timedelta

import pytest
from django.urls import reverse

from accounts.models import Role
from analytics.models import DirtyDay, ProductivityRule
from audit.models import AuditLog
from dashboard.services.days import local_today
from dashboard.services.productivity_rules import ProductivityRuleForm
from dashboard.services.recompute import mark_recent_days_dirty
from dashboard.tests.helpers import add_department, add_productivity_rule, add_summary, login_as

pytestmark = pytest.mark.django_db
RULES = "/app/settings/productivity"


def dirty(employee):
    return set(DirtyDay.objects.filter(employee=employee).values_list("date", flat=True))


def form(company, **data):
    data = {"match_type": "domain", "pattern": "facebook.com", "category": "unproductive", "department": "", **data}
    return ProductivityRuleForm(company, data, instance=ProductivityRule(company=company))


def post_rule(client, url=RULES, **data):
    data = {"match_type": "app", "pattern": "excel.exe", "category": "productive", "department": "", **data}
    return client.post(url, data)


def test_recent_summaries_of_the_last_31_days_are_marked_dirty(world):
    today = local_today(world.company)
    for back in (0, 30, 31):
        add_summary(world.rahim, today - timedelta(days=back))
    add_summary(world.outsider, today)
    assert mark_recent_days_dirty(world.company) == 2
    assert dirty(world.rahim) == {today, today - timedelta(days=30)}
    assert dirty(world.outsider) == set()


def test_marking_can_be_limited_to_some_employees(world):
    today = local_today(world.company)
    add_summary(world.rahim, today)
    add_summary(world.karim, today)
    assert mark_recent_days_dirty(world.company, employee_ids=[world.karim.pk]) == 1
    assert dirty(world.rahim) == set() and dirty(world.karim) == {today}


def test_form_stores_the_normalised_pattern(world):
    f = form(world.company, pattern="https://www.Facebook.com/feed?x=1")
    assert f.is_valid(), f.errors
    assert f.save().pattern == "www.facebook.com"


def test_a_duplicate_is_a_form_error(world):
    add_productivity_rule(world.company, "facebook.com", match_type="domain")
    f = form(world.company, pattern="FACEBOOK.com")
    assert not f.is_valid()
    assert f.errors["pattern"] == ["There is already a rule for this pattern here."]


def test_the_same_pattern_for_a_department_is_a_separate_rule(world):
    add_productivity_rule(world.company, "facebook.com", match_type="domain")
    assert form(world.company, department=world.pharmacy.pk).is_valid()


def test_only_this_companys_departments_are_offered(world, other_company):
    foreign = add_department(other_company, "Foreign")
    f = form(world.company, department=foreign.pk)
    assert not f.is_valid() and "department" in f.errors
    assert set(f.fields["department"].queryset) == {world.pharmacy, world.sales}


def test_a_pattern_that_normalises_to_nothing_is_rejected(world):
    f = form(world.company, pattern="https://")
    assert not f.is_valid() and f.errors["pattern"] == ["Enter an app name or a website."]


def test_settings_home_links_every_section(admin_client, world):
    from dashboard.views.settings_index import SECTIONS

    html = admin_client.get("/app/settings/").content.decode()
    for name, *_ in SECTIONS:
        assert f'href="{reverse(name)}"' in html


def test_adding_a_rule_marks_recent_days_and_is_audited(admin_client, world, company_admin):
    today = local_today(world.company)
    add_summary(world.rahim, today - timedelta(days=3))
    r = post_rule(admin_client, pattern="Excel.EXE")
    assert r.status_code == 302 and r.url == RULES
    rule = ProductivityRule.objects.get(company=world.company, pattern="excel.exe")
    assert dirty(world.rahim) == {today - timedelta(days=3)}
    row = AuditLog.objects.get(action=AuditLog.Action.SETTINGS_CHANGE)
    assert row.user == company_admin and row.company == world.company and row.target == f"productivity_rule:{rule.pk}"
    assert row.extra == {
        "section": "productivity_rules", "op": "create", "match_type": "app", "pattern": "excel.exe",
        "category": "productive", "department": None,
    }
    html = admin_client.get(RULES).content.decode()
    assert "excel.exe" in html and "Saved." in html


def test_editing_a_rule_audits_before_and_after(admin_client, world):
    rule = add_productivity_rule(world.company, "facebook.com", match_type="domain", category="unproductive")
    r = post_rule(admin_client, f"{RULES}/{rule.pk}", match_type="domain", pattern="facebook.com", category="neutral",
                  department=world.sales.pk)
    assert r.status_code == 302
    rule.refresh_from_db()
    assert (rule.category, rule.department) == ("neutral", world.sales)
    extra = AuditLog.objects.get(action=AuditLog.Action.SETTINGS_CHANGE).extra
    assert extra["op"] == "update" and extra["before"]["category"] == "unproductive" and extra["department"] == world.sales.pk


def test_deleting_a_rule(admin_client, world):
    rule = add_productivity_rule(world.company)
    assert admin_client.post(f"{RULES}/{rule.pk}/delete").status_code == 302
    assert not ProductivityRule.objects.filter(pk=rule.pk).exists()
    assert AuditLog.objects.get(action=AuditLog.Action.SETTINGS_CHANGE).extra["op"] == "delete"


def test_a_duplicate_shows_an_error_on_the_page(admin_client, world):
    add_productivity_rule(world.company, "excel.exe")
    r = post_rule(admin_client)
    assert r.status_code == 200 and "There is already a rule for this pattern here." in r.content.decode()
    assert ProductivityRule.objects.filter(company=world.company).count() == 1


def test_a_race_on_the_unique_constraint_becomes_a_form_error(admin_client, world, monkeypatch):
    """Two admins add the same pattern at once: both pass the form check, the database refuses the second."""
    original = ProductivityRuleForm.clean

    def clean_then_someone_else_saves(self):
        cleaned = original(self)
        add_productivity_rule(world.company, "excel.exe")
        return cleaned

    monkeypatch.setattr(ProductivityRuleForm, "clean", clean_then_someone_else_saves)
    r = post_rule(admin_client)
    assert r.status_code == 200 and "There is already a rule for this pattern here." in r.content.decode()
    assert ProductivityRule.objects.filter(company=world.company).count() == 1


def test_settings_are_in_the_sidebar_for_admins_only(admin_client, client, make_user, world, company):
    assert 'href="/app/settings/"' in admin_client.get("/app/").content.decode()
    login_as(client, make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy]))
    assert 'href="/app/settings/"' not in client.get("/app/").content.decode()
```

- [ ] **Step 2: Add the isolation entries**

In `server/dashboard/tests/test_isolation.py`, directly above `}  # end ADMIN_URLS`, add:

```python
    "dashboard:settings": ("get", admin_url("dashboard:settings"), 200, False),
    "dashboard:settings_rules": ("get", admin_url("dashboard:settings_rules"), 200, False),
    "dashboard:settings_rule_edit": (
        "get", admin_object_url("dashboard:settings_rule_edit", add_productivity_rule), 200, True,
    ),
    "dashboard:settings_rule_delete": (
        "post", admin_object_url("dashboard:settings_rule_delete", add_productivity_rule), 302, True,
    ),
```

- [ ] **Step 3: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_settings_rules.py dashboard/tests/test_isolation.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'dashboard.services.productivity_rules'`.

- [ ] **Step 4: Write the services**

`server/dashboard/services/saving.py`:

```python
from django.db import IntegrityError, transaction


def save_unique(form, field, message):
    """Save a valid ModelForm whose model has a unique constraint that the form also checks.

    Two people saving the same value at the same moment both pass the form's check, and the database then
    refuses the second. Returns the saved object, or None with `message` added to `field`, so the page
    shows the error instead of a 500.
    """
    obj = form.save(commit=False)
    try:
        with transaction.atomic():
            obj.save()
    except IntegrityError:
        form.add_error(field, message)
        return None
    return obj
```

`server/dashboard/services/recompute.py`:

```python
"""Recomputing daily summaries after a change in how time is classified (productivity rules, an employee's
department)."""
from collections import defaultdict
from datetime import timedelta

from analytics.dirty import mark_dates
from analytics.models import DailySummary
from dashboard.services.days import local_today

RECOMPUTE_DAYS = 31


def mark_recent_days_dirty(company, employee_ids=None, now=None):
    """Mark every (employee, day) that has a DailySummary in the company's last RECOMPUTE_DAYS local days.

    analytics.rollup.rollup_dirty_days (run by rollup_recent every 10 minutes) then recomputes them with the
    current rules. A day without a summary had no activity, so there is nothing to recompute. Returns the
    number of days marked.
    """
    today = local_today(company, now)
    summaries = DailySummary.objects.filter(
        company=company, date__gte=today - timedelta(days=RECOMPUTE_DAYS - 1), date__lte=today
    )
    if employee_ids is not None:
        summaries = summaries.filter(employee_id__in=employee_ids)
    dates = defaultdict(set)
    for employee_id, day in summaries.values_list("employee_id", "date"):
        dates[employee_id].add(day)
    for employee_id, days in dates.items():
        mark_dates(employee_id, company, days)
    return sum(len(days) for days in dates.values())
```

`server/dashboard/services/productivity_rules.py`:

```python
"""Productivity rules editor.

ProductivityRule.save() normalises the pattern. The form normalises it first too, so the uniqueness check
and its message see the value that will be stored.
"""
from django import forms
from django.utils.translation import gettext_lazy as _

from analytics.models import ProductivityRule, normalize_pattern
from companies.models import Department

DUPLICATE = _("There is already a rule for this pattern here.")


class ProductivityRuleForm(forms.ModelForm):
    class Meta:
        model = ProductivityRule
        fields = ["match_type", "pattern", "category", "department"]
        labels = {
            "match_type": _("Match"),
            "pattern": _("App or website"),
            "category": _("Counts as"),
            "department": _("Applies to"),
        }
        help_texts = {
            "pattern": _(
                "An app's file name (excel.exe) or a website (facebook.com also covers m.facebook.com). "
                "A pasted link is trimmed to its site."
            ),
        }

    def __init__(self, company, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.company = company
        department = self.fields["department"]
        department.queryset = Department.objects.filter(company=company).order_by("name")
        department.empty_label = _("Whole company")
        department.required = False

    def clean(self):
        cleaned = super().clean()
        match_type, pattern = cleaned.get("match_type"), cleaned.get("pattern")
        if not match_type or pattern is None:
            return cleaned
        normalized = normalize_pattern(match_type, pattern)
        if not normalized:
            self.add_error("pattern", _("Enter an app name or a website."))
            return cleaned
        cleaned["pattern"] = normalized
        clash = ProductivityRule.objects.filter(
            company=self.company, department=cleaned.get("department"), match_type=match_type, pattern=normalized
        )
        if self.instance.pk:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            self.add_error("pattern", DUPLICATE)
        return cleaned


def rule_fields(rule):
    """The rule as audit `extra`."""
    return {
        "match_type": rule.match_type,
        "pattern": rule.pattern,
        "category": rule.category,
        "department": rule.department_id,
    }
```

- [ ] **Step 5: Write the views**

`server/dashboard/views/settings_index.py`:

```python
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
```

`server/dashboard/views/settings_rules.py`:

```python
from django.contrib import messages
from django.db.models import F
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from analytics.models import ProductivityRule
from audit.log import audit
from audit.models import AuditLog
from dashboard.access import company_admin_only
from dashboard.scoping import get_scoped_or_404, scoped
from dashboard.services.productivity_rules import DUPLICATE, ProductivityRuleForm, rule_fields
from dashboard.services.recompute import RECOMPUTE_DAYS, mark_recent_days_dirty
from dashboard.services.saving import save_unique


def _changed(request, rule, op, **extra):
    """After any change: recompute recent summaries, audit, and say when the numbers update."""
    mark_recent_days_dirty(request.company)
    audit(
        request, AuditLog.Action.SETTINGS_CHANGE, target=f"productivity_rule:{rule.pk}", section="productivity_rules",
        op=op, **rule_fields(rule), **extra,
    )
    messages.success(
        request,
        _("Saved. Summaries for the last %(days)d days are recalculated within about 10 minutes.") % {"days": RECOMPUTE_DAYS},
    )


@company_admin_only
@require_http_methods(["GET", "POST"])
def rule_list(request):
    """The rules, and a form to add one."""
    form = ProductivityRuleForm(request.company, request.POST or None, instance=ProductivityRule(company=request.company))
    if request.method == "POST" and form.is_valid():
        rule = save_unique(form, "pattern", DUPLICATE)
        if rule is not None:
            _changed(request, rule, "create")
            return redirect("dashboard:settings_rules")
    rules = scoped(ProductivityRule.objects.select_related("department"), request).order_by(
        F("department__name").asc(nulls_first=True), "match_type", "pattern"
    )
    return render(request, "dashboard/settings/rules.html", {"nav": "settings", "form": form, "rules": rules})


@company_admin_only
@require_http_methods(["GET", "POST"])
def rule_edit(request, pk):
    rule = get_scoped_or_404(ProductivityRule.objects.all(), request, pk=pk)
    before = rule_fields(rule)  # before binding: is_valid() copies the posted values onto the instance
    form = ProductivityRuleForm(request.company, request.POST or None, instance=rule)
    if request.method == "POST" and form.is_valid() and save_unique(form, "pattern", DUPLICATE) is not None:
        _changed(request, rule, "update", before=before)
        return redirect("dashboard:settings_rules")
    return render(request, "dashboard/settings/rule_form.html", {"nav": "settings", "form": form, "rule": rule})


@company_admin_only
@require_POST
def rule_delete(request, pk):
    rule = get_scoped_or_404(ProductivityRule.objects.all(), request, pk=pk)
    _changed(request, rule, "delete")
    rule.delete()
    return redirect("dashboard:settings_rules")
```

- [ ] **Step 6: Add the URLs**

In `server/dashboard/urls.py`, replace the `from dashboard.views import (…)` block with:

```python
from dashboard.views import (
    alert_rules,
    alerts,
    auth,
    company,
    employees,
    media,
    overview,
    recordings,
    reports,
    search,
    settings_index,
    settings_rules,
    twofactor,
)
```

and directly after the line `    path("reports/export.pdf", reports.report_pdf, name="report_pdf"),` add:

```python
    path("settings/", settings_index.settings_home, name="settings"),
    path("settings/productivity", settings_rules.rule_list, name="settings_rules"),
    path("settings/productivity/<int:pk>", settings_rules.rule_edit, name="settings_rule_edit"),
    path("settings/productivity/<int:pk>/delete", settings_rules.rule_delete, name="settings_rule_delete"),
```

- [ ] **Step 7: Write the templates**

`server/dashboard/templates/dashboard/partials/form_fields.html` (used by every settings form):

```django
{% if form.non_field_errors %}<ul class="errors" role="alert">{% for error in form.non_field_errors %}<li>{{ error }}</li>{% endfor %}</ul>{% endif %}
{% for field in form %}{% include "dashboard/partials/field.html" %}{% endfor %}
```

`server/dashboard/templates/dashboard/settings/_back.html`:

```django
{% load i18n %}<p><a class="back" href="{% url 'dashboard:settings' %}">‹ {% translate "Settings" %}</a></p>
```

`server/dashboard/templates/dashboard/settings/index.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "Settings" %} · Argus{% endblock %}
{% block content %}
<div class="page-head"><h1>{% translate "Settings" %}</h1></div>
<ul class="settings-list">
  {% for url, title, text in sections %}
  <li><a class="card" href="{{ url }}"><strong>{{ title }}</strong><span class="muted">{{ text }}</span></a></li>
  {% endfor %}
</ul>
{% endblock %}
```

`server/dashboard/templates/dashboard/settings/rules.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "Productivity rules" %} · Argus{% endblock %}
{% block content %}
{% include "dashboard/settings/_back.html" %}
<div class="page-head"><h1>{% translate "Productivity rules" %}</h1></div>
<p class="muted">{% translate "Anything without a rule counts as neutral. A department's rules win over the company's. After a change, the last 31 days are recalculated within about 10 minutes; older days keep the rules they were counted with." %}</p>
<form class="card section settings-form" method="post" novalidate>
  {% csrf_token %}
  <h2>{% translate "Add a rule" %}</h2>
  {% include "dashboard/partials/form_fields.html" %}
  <div class="form-actions"><button class="btn btn-primary" type="submit">{% translate "Add rule" %}</button></div>
</form>
{% regroup rules by department as groups %}
{% for g in groups %}
<section class="card section">
  <h2>{% if g.grouper %}{{ g.grouper.name }}{% else %}{% translate "Whole company" %}{% endif %}</h2>
  <table class="table stack">
    <thead>
      <tr>
        <th scope="col">{% translate "App or website" %}</th>
        <th scope="col">{% translate "Match" %}</th>
        <th scope="col">{% translate "Counts as" %}</th>
        <th scope="col"><span class="visually-hidden">{% translate "Actions" %}</span></th>
      </tr>
    </thead>
    <tbody>
      {% for rule in g.list %}
      <tr>
        <td data-label="{% translate 'App or website' %}"><a class="cell-link" href="{% url 'dashboard:settings_rule_edit' rule.pk %}">{{ rule.pattern }}</a></td>
        <td data-label="{% translate 'Match' %}">{{ rule.get_match_type_display }}</td>
        <td data-label="{% translate 'Counts as' %}"><span class="badge"><span class="swatch cat-{{ rule.category }}" aria-hidden="true"></span>{{ rule.get_category_display }}</span></td>
        <td data-label="{% translate 'Actions' %}">
          <div class="row-actions">
            <a class="btn" href="{% url 'dashboard:settings_rule_edit' rule.pk %}">{% translate "Edit" %}</a>
            <form method="post" action="{% url 'dashboard:settings_rule_delete' rule.pk %}" data-confirm="{% translate 'Delete this rule? The last 31 days are recalculated without it.' %}">
              {% csrf_token %}
              <button class="btn btn-danger" type="submit">{% translate "Delete" %}</button>
            </form>
          </div>
        </td>
      </tr>
      {% endfor %}
    </tbody>
  </table>
</section>
{% empty %}
<p class="empty">{% translate "No rules yet, so everything counts as neutral." %}</p>
{% endfor %}
{% endblock %}
```

`server/dashboard/templates/dashboard/settings/rule_form.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "Edit rule" %} · Argus{% endblock %}
{% block content %}
<p><a class="back" href="{% url 'dashboard:settings_rules' %}">‹ {% translate "Productivity rules" %}</a></p>
<div class="page-head"><h1>{% translate "Edit rule" %}</h1></div>
<form class="card section settings-form" method="post" novalidate>
  {% csrf_token %}
  {% include "dashboard/partials/form_fields.html" %}
  <div class="form-actions">
    <button class="btn btn-primary" type="submit">{% translate "Save" %}</button>
    <a class="btn" href="{% url 'dashboard:settings_rules' %}">{% translate "Cancel" %}</a>
  </div>
</form>
{% endblock %}
```

- [ ] **Step 8: Sidebar entry and message kinds**

In `server/dashboard/templates/dashboard/app.html`:

Directly after the line `      <a href="{% url 'dashboard:reports' %}"{% if nav == "reports" %} aria-current="page"{% endif %}>{% translate "Reports" %}</a>`, add:

```django
      {% if request.user.role != "manager" %}<a href="{% url 'dashboard:settings' %}"{% if nav == "settings" %} aria-current="page"{% endif %}>{% translate "Settings" %}</a>{% endif %}
```

Replace:

```django
      {% for message in messages %}<li>{{ message }}</li>{% endfor %}
```

with:

```django
      {% for message in messages %}<li{% if message.tags %} class="{{ message.tags }}"{% endif %}>{{ message }}</li>{% endfor %}
```

- [ ] **Step 9: Add the CSS**

Append to `server/dashboard/static/dashboard/argus.css`:

```css

/* Plan 4c. Settings: the section list, one-column forms, and warning and error messages. */
.settings-list { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 16rem), 1fr)); gap: 0.75rem; margin: 0; padding: 0; list-style: none; }
.settings-list a { display: grid; gap: 0.25rem; min-height: var(--tap); color: var(--text); text-decoration: none; }
.settings-list a:hover { border-color: var(--accent); }
.settings-form { max-width: 40rem; }
.settings-form h2 { margin-bottom: 0.75rem; }
.messages li + li { margin-top: 0.5rem; }
.messages li.warning, .notice.warn { background: color-mix(in srgb, var(--idle) 20%, transparent); }
.messages li.error { background: color-mix(in srgb, var(--danger) 14%, transparent); color: var(--danger); }
```

- [ ] **Step 10: Run the tests**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_settings_rules.py dashboard/tests/test_isolation.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: no `F` or `E`. `test_settings_rules.py` has 14 tests.

- [ ] **Step 11: Run the full suite.** Expected: 809 passed (779 + 14 + 16 isolation).

- [ ] **Step 12: Commit**

```bash
git add server/dashboard
git commit -m "feat(dashboard): settings home and productivity rules editor; rule changes recompute the last 31 days

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---
### Task 6: Capture & privacy, retention, uninstall password

`Company.capture_config` stores only the keys that differ from `DEFAULT_CAPTURE_CONFIG`, deep-merged. A later change to a default therefore reaches every company that never changed that setting.

The uninstall password is stored as a Django PBKDF2 hash (`pbkdf2_sha256$<iterations>$<salt>$<hash>`). It is also sent in the agent config, so a PC can check it offline. The trade-off is that every monitored PC holds the hash, and anyone with admin rights on that PC can try to guess the password from it offline. PBKDF2 makes each guess slow, but only a strong password keeps that safe. The page says so, and the form requires at least 10 characters and rejects common passwords.

**Files:**
- Modify: `server/devices/config.py`
- Create: `server/dashboard/services/capture_settings.py`
- Create: `server/dashboard/views/settings_capture.py`
- Modify: `server/dashboard/views/settings_index.py`, `server/dashboard/urls.py`
- Create: `server/dashboard/templates/dashboard/settings/capture.html`, `retention.html`, `uninstall.html`
- Modify: `server/dashboard/static/dashboard/argus.css`
- Modify: `server/dashboard/tests/test_isolation.py`
- Test: `server/devices/tests/test_config.py`, `server/dashboard/tests/test_settings_capture.py`

- [ ] **Step 1: Write the failing agent-config tests**

In `server/devices/tests/test_config.py`, replace the import block with:

```python
import pytest
from django.contrib.auth.hashers import check_password, make_password

from devices.config import build_agent_config
```

and append:

```python
def test_uninstall_hash_is_delivered_for_offline_checks(company):
    assert build_agent_config(company)["uninstall_password_hash"] == ""
    company.uninstall_password_hash = make_password("Jessore-mango-river-42", hasher="pbkdf2_sha256")
    cfg = build_agent_config(company)
    assert cfg["uninstall_password_hash"].startswith("pbkdf2_sha256$")
    assert check_password("Jessore-mango-river-42", cfg["uninstall_password_hash"])


def test_the_config_endpoint_sends_the_hash(agent, company):
    company.uninstall_password_hash = make_password("Jessore-mango-river-42", hasher="pbkdf2_sha256")
    company.save()
    r = agent.get("/api/agent/config")
    assert r.status_code == 200 and r.json()["uninstall_password_hash"] == company.uninstall_password_hash
```

- [ ] **Step 2: Write the failing settings tests** (`server/dashboard/tests/test_settings_capture.py`)

```python
import pytest
from django.contrib.auth.hashers import check_password, make_password

from audit.models import AuditLog
from dashboard.services.capture_settings import CaptureForm, diff_from, initial_for, save_capture
from devices.config import DEFAULT_CAPTURE_CONFIG

pytestmark = pytest.mark.django_db
CAPTURE = "/app/settings/capture"
RETENTION = "/app/settings/retention"
UNINSTALL = "/app/settings/uninstall-password"
PHRASE = "Jessore-mango-river-42"


def capture_data(**changes):
    """The capture form as the defaults fill it. A change of None leaves the field out (an unticked box)."""
    data = {
        "screenshot_interval_s": 300, "idle_threshold_s": 180, "video_enabled": "on", "video_fps": 1,
        "video_width": 1280, "ocr_enabled": "on", "keystrokes_enabled": "on", "privacy_apps": "",
        "privacy_url_patterns": "", "stealth": "on",
    }
    data.update(changes)
    return {key: value for key, value in data.items() if value is not None}


def cleaned(**changes):
    form = CaptureForm(capture_data(**changes))
    assert form.is_valid(), form.errors
    return form.cleaned_data


def settings_rows():
    return list(AuditLog.objects.filter(action=AuditLog.Action.SETTINGS_CHANGE).order_by("pk"))


def test_only_differences_from_the_defaults_are_kept():
    assert diff_from(DEFAULT_CAPTURE_CONFIG, DEFAULT_CAPTURE_CONFIG) == {}
    assert diff_from({"video": {"fps": 2, "width": 1280}, "extra": 1}, DEFAULT_CAPTURE_CONFIG) == {
        "video": {"fps": 2}, "extra": 1,
    }


def test_saving_stores_only_the_changed_keys(company):
    save_capture(company, cleaned())
    company.refresh_from_db()
    assert company.capture_config == {} and company.stealth is True
    save_capture(
        company,
        cleaned(video_fps=2, keystrokes_enabled=None, privacy_apps="bKash.exe\nbkash.exe\n  nagad.exe ", stealth=None),
    )
    company.refresh_from_db()
    assert company.capture_config == {
        "video": {"fps": 2}, "keystrokes": {"enabled": False}, "privacy": {"apps": ["bkash.exe", "nagad.exe"]},
    }
    assert company.stealth is False


def test_saving_keeps_overrides_the_form_does_not_show(company):
    company.capture_config = {"heartbeat_s": 60, "video": {"segment_s": 120}}
    company.save()
    save_capture(company, cleaned(video_fps=3))
    company.refresh_from_db()
    assert company.capture_config == {"heartbeat_s": 60, "video": {"segment_s": 120, "fps": 3}}


def test_the_form_starts_from_the_effective_config(company):
    company.capture_config = {"screenshot_interval_s": 600, "privacy": {"url_patterns": ["*.bank.com.bd", "pay.example"]}}
    initial = initial_for(company)
    assert initial["screenshot_interval_s"] == 600 and initial["video_fps"] == 1
    assert initial["privacy_url_patterns"] == "*.bank.com.bd\npay.example" and initial["stealth"] is True


@pytest.mark.parametrize(
    "field,value",
    [
        ("screenshot_interval_s", 59), ("screenshot_interval_s", 3601), ("idle_threshold_s", 59),
        ("idle_threshold_s", 1801), ("video_fps", 0), ("video_fps", 6), ("video_width", 639), ("video_width", 1921),
    ],
)
def test_out_of_range_values_are_refused(field, value):
    form = CaptureForm(capture_data(**{field: value}))
    assert not form.is_valid() and field in form.errors


def test_privacy_lists_have_limits():
    form = CaptureForm(capture_data(privacy_apps="\n".join(f"app{i}.exe" for i in range(101))))
    assert not form.is_valid() and form.errors["privacy_apps"] == ["At most 100 lines."]
    form = CaptureForm(capture_data(privacy_url_patterns="x" * 256))
    assert not form.is_valid() and "privacy_url_patterns" in form.errors


def test_capture_page_shows_the_effective_config_and_never_the_hash(admin_client, company):
    company.uninstall_password_hash = make_password(PHRASE, hasher="pbkdf2_sha256")
    company.save()
    html = admin_client.get(CAPTURE).content.decode()
    assert "&quot;screenshot_interval_s&quot;: 300" in html and "&quot;timezone&quot;: &quot;Asia/Dhaka&quot;" in html
    assert "pbkdf2_sha256" not in html and "uninstall_password_hash" not in html


def test_saving_capture_settings_is_audited(admin_client, company, company_admin):
    r = admin_client.post(CAPTURE, capture_data(screenshot_interval_s=120, stealth=None))
    assert r.status_code == 302 and r.url == CAPTURE
    company.refresh_from_db()
    assert company.capture_config == {"screenshot_interval_s": 120} and company.stealth is False
    (row,) = settings_rows()
    assert row.user == company_admin and row.target == f"company:{company.pk}"
    assert row.extra == {
        "section": "capture",
        "before": {"capture_config": {}, "stealth": True},
        "capture_config": {"screenshot_interval_s": 120},
        "stealth": False,
    }


def test_shorter_retention_warns_and_is_audited(admin_client, company):
    r = admin_client.post(RETENTION, {"video_retention_days": 14, "data_retention_days": 365}, follow=True)
    assert "deleted at tonight" in r.content.decode()
    company.refresh_from_db()
    assert (company.video_retention_days, company.data_retention_days) == (14, 365)
    assert settings_rows()[0].extra == {
        "section": "retention",
        "before": {"video_retention_days": 30, "data_retention_days": 365},
        "video_retention_days": 14,
        "data_retention_days": 365,
    }
    r = admin_client.post(RETENTION, {"video_retention_days": 60, "data_retention_days": 400}, follow=True)
    assert "deleted at tonight" not in r.content.decode()


@pytest.mark.parametrize(
    "field,value",
    [("video_retention_days", 6), ("video_retention_days", 91), ("data_retention_days", 29), ("data_retention_days", 731)],
)
def test_retention_limits(admin_client, company, field, value):
    r = admin_client.post(RETENTION, {"video_retention_days": 30, "data_retention_days": 365, field: value})
    assert r.status_code == 200 and field in r.context["form"].errors
    company.refresh_from_db()
    assert (company.video_retention_days, company.data_retention_days) == (30, 365)


def test_recordings_cannot_outlive_everything_else(admin_client, company):
    r = admin_client.post(RETENTION, {"video_retention_days": 60, "data_retention_days": 45})
    assert r.context["form"].errors["video_retention_days"] == ["Recordings cannot be kept longer than everything else."]


def test_uninstall_password_is_stored_as_pbkdf2_and_audited_without_it(admin_client, company):
    r = admin_client.post(UNINSTALL, {"password1": PHRASE, "password2": PHRASE})
    assert r.status_code == 302 and r.url == UNINSTALL
    company.refresh_from_db()
    assert company.uninstall_password_hash.startswith("pbkdf2_sha256$")
    assert check_password(PHRASE, company.uninstall_password_hash)
    admin_client.post(UNINSTALL, {"password1": "Another-long-phrase-77", "password2": "Another-long-phrase-77"})
    first, second = settings_rows()
    assert first.extra == {"section": "uninstall_password", "op": "set"}
    assert second.extra == {"section": "uninstall_password", "op": "rotate"}


@pytest.mark.parametrize("p1,p2", [(PHRASE, PHRASE + "x"), ("short-1", "short-1"), ("1234567890", "1234567890")])
def test_uninstall_password_must_match_and_be_strong(admin_client, company, p1, p2):
    r = admin_client.post(UNINSTALL, {"password1": p1, "password2": p2})
    assert r.status_code == 200 and r.context["form"].errors
    company.refresh_from_db()
    assert company.uninstall_password_hash == ""


def test_the_uninstall_page_never_shows_the_password_or_its_hash(admin_client, company):
    admin_client.post(UNINSTALL, {"password1": PHRASE, "password2": PHRASE})
    html = admin_client.get(UNINSTALL).content.decode()
    assert PHRASE not in html and "pbkdf2" not in html and "A password is set" in html
```

- [ ] **Step 3: Add the isolation entries**

In `server/dashboard/tests/test_isolation.py`, directly above `}  # end ADMIN_URLS`, add:

```python
    "dashboard:settings_capture": ("get", admin_url("dashboard:settings_capture"), 200, False),
    "dashboard:settings_retention": ("get", admin_url("dashboard:settings_retention"), 200, False),
    "dashboard:settings_uninstall": ("get", admin_url("dashboard:settings_uninstall"), 200, False),
```

- [ ] **Step 4: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q devices/tests/test_config.py dashboard/tests/test_settings_capture.py`
Expected: FAIL with `KeyError: 'uninstall_password_hash'` and `ModuleNotFoundError: No module named 'dashboard.services.capture_settings'`.

- [ ] **Step 5: Deliver the hash and make the merge public**

Replace `server/devices/config.py` from the line `def _deep_merge(base: dict, override: dict) -> dict:` to the end with:

```python
def deep_merge(base: dict, override: dict) -> dict:
    """`base` with `override` laid over it; nested dicts are merged key by key. Neither input is changed."""
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def build_agent_config(company) -> dict:
    config = deep_merge(DEFAULT_CAPTURE_CONFIG, company.capture_config or {})
    config["stealth"] = company.stealth
    config["timezone"] = company.timezone
    # Django's PBKDF2 hash ("pbkdf2_sha256$<iterations>$<salt>$<base64 sha256>"), so the agent can check an
    # uninstall password offline. Blank when none is set. Every PC holds it, so the password must be strong.
    config["uninstall_password_hash"] = company.uninstall_password_hash
    return config
```

- [ ] **Step 6: Write the service** (`server/dashboard/services/capture_settings.py`)

```python
"""Capture & privacy, retention and the uninstall password: the company settings the agent obeys.

Company.capture_config holds only the keys that differ from devices.config.DEFAULT_CAPTURE_CONFIG.
"""
import copy
import json

from django import forms
from django.contrib.auth.hashers import make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from companies.models import Company
from dashboard.services.alert_rules import lines
from devices.config import DEFAULT_CAPTURE_CONFIG, build_agent_config, deep_merge

MAX_LIST_ENTRIES = 100
MAX_ENTRY_LENGTH = 255
# Capture form field -> its path in the agent config.
FORM_PATHS = {
    "screenshot_interval_s": ("screenshot_interval_s",),
    "idle_threshold_s": ("idle_threshold_s",),
    "video_enabled": ("video", "enabled"),
    "video_fps": ("video", "fps"),
    "video_width": ("video", "width"),
    "ocr_enabled": ("ocr", "enabled"),
    "keystrokes_enabled": ("keystrokes", "enabled"),
    "privacy_apps": ("privacy", "apps"),
    "privacy_url_patterns": ("privacy", "url_patterns"),
}
_MISSING = object()


def _entries(text, lower):
    """The lines of a textarea, trimmed, without blanks or repeats (apps lower-cased: Windows ignores case)."""
    entries = []
    for line in lines(text):
        value = line.lower() if lower else line
        if len(value) > MAX_ENTRY_LENGTH:
            raise ValidationError(_("Each line can be at most %(n)d characters."), params={"n": MAX_ENTRY_LENGTH})
        if value not in entries:
            entries.append(value)
    if len(entries) > MAX_LIST_ENTRIES:
        raise ValidationError(_("At most %(n)d lines."), params={"n": MAX_LIST_ENTRIES})
    return entries


class CaptureForm(forms.Form):
    screenshot_interval_s = forms.IntegerField(label=_("Take a screenshot every (seconds)"), min_value=60, max_value=3600)
    idle_threshold_s = forms.IntegerField(
        label=_("Count as idle after no mouse or keyboard for (seconds)"), min_value=60, max_value=1800
    )
    video_enabled = forms.BooleanField(label=_("Record the screen as video"), required=False)
    video_fps = forms.IntegerField(label=_("Video frames per second"), min_value=1, max_value=5)
    video_width = forms.IntegerField(label=_("Video width (pixels)"), min_value=640, max_value=1920)
    ocr_enabled = forms.BooleanField(label=_("Read the text on screen (for search and keyword alerts)"), required=False)
    keystrokes_enabled = forms.BooleanField(label=_("Record typed text"), required=False)
    privacy_apps = forms.CharField(
        label=_("Private apps"), required=False, widget=forms.Textarea(attrs={"rows": 4}),
        help_text=_("One program per line, for example bkash.exe. Nothing is captured while it is in front."),
    )
    privacy_url_patterns = forms.CharField(
        label=_("Private websites"), required=False, widget=forms.Textarea(attrs={"rows": 4}),
        help_text=_("One per line, for example *.dutchbanglabank.com. Nothing is captured while one is open."),
    )
    stealth = forms.BooleanField(
        label=_("Stealth mode"), required=False, help_text=_("No tray icon and no notifications on the PC.")
    )

    def clean_privacy_apps(self):
        return _entries(self.cleaned_data["privacy_apps"], lower=True)

    def clean_privacy_url_patterns(self):
        return _entries(self.cleaned_data["privacy_url_patterns"], lower=False)


def _get(config, path):
    for key in path:
        config = config[key]
    return config


def _set(config, path, value):
    for key in path[:-1]:
        config = config.setdefault(key, {})
    config[path[-1]] = value


def effective_config(company):
    return deep_merge(DEFAULT_CAPTURE_CONFIG, company.capture_config or {})


def initial_for(company):
    """CaptureForm initial values: the effective config, lists as one entry per line."""
    config = effective_config(company)
    initial = {name: _get(config, path) for name, path in FORM_PATHS.items()}
    for name in ("privacy_apps", "privacy_url_patterns"):
        initial[name] = "\n".join(initial[name])
    initial["stealth"] = company.stealth
    return initial


def diff_from(config, defaults):
    """The parts of `config` that differ from `defaults`, nested. Keys the defaults lack are kept."""
    out = {}
    for key, value in config.items():
        default = defaults.get(key, _MISSING)
        if isinstance(value, dict) and isinstance(default, dict):
            nested = diff_from(value, default)
            if nested:
                out[key] = nested
        elif value != default:
            out[key] = copy.deepcopy(value)
    return out


def save_capture(company, cleaned):
    """Lay a valid CaptureForm over the effective config and store what differs from the defaults.
    Overrides the form does not show (heartbeat, segment length) are kept."""
    values = {}
    for name, path in FORM_PATHS.items():
        _set(values, path, cleaned[name])
    company.capture_config = diff_from(deep_merge(effective_config(company), values), DEFAULT_CAPTURE_CONFIG)
    company.stealth = cleaned["stealth"]
    company.save(update_fields=["capture_config", "stealth"])


def effective_json(company):
    """The agent config as the PCs get it, for display. The uninstall hash is left out: it is never shown."""
    config = build_agent_config(company)
    config.pop("uninstall_password_hash", None)
    return json.dumps(config, indent=2, sort_keys=True, ensure_ascii=False)


class RetentionForm(forms.ModelForm):
    video_retention_days = forms.IntegerField(label=_("Keep recordings for (days)"), min_value=7, max_value=90)
    data_retention_days = forms.IntegerField(
        label=_("Keep everything else for (days)"), min_value=30, max_value=730,
        help_text=_("Screenshots, activity, typed text, screen text, alerts and daily summaries."),
    )

    class Meta:
        model = Company
        fields = ["video_retention_days", "data_retention_days"]

    def clean(self):
        cleaned = super().clean()
        video, data = cleaned.get("video_retention_days"), cleaned.get("data_retention_days")
        if video and data and video > data:
            self.add_error("video_retention_days", _("Recordings cannot be kept longer than everything else."))
        return cleaned


class UninstallPasswordForm(forms.Form):
    password1 = forms.CharField(
        label=_("New uninstall password"), strip=False, min_length=10,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    password2 = forms.CharField(
        label=_("Type it again"), strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"})
    )

    def clean(self):
        cleaned = super().clean()
        first, second = cleaned.get("password1"), cleaned.get("password2")
        if first and second and first != second:
            self.add_error("password2", _("The two passwords are different."))
        elif first:
            try:
                validate_password(first)
            except ValidationError as exc:
                self.add_error("password1", exc)
        return cleaned


def set_uninstall_password(company, raw):
    """Store a PBKDF2 hash, named explicitly so a later change of Django's default hasher cannot break the
    agent's offline check. Returns "set" or "rotate" for the audit row."""
    op = "rotate" if company.uninstall_password_hash else "set"
    company.uninstall_password_hash = make_password(raw, hasher="pbkdf2_sha256")
    company.save(update_fields=["uninstall_password_hash"])
    return op
```

- [ ] **Step 7: Write the views** (`server/dashboard/views/settings_capture.py`)

```python
from django.contrib import messages
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from audit.log import audit
from audit.models import AuditLog
from dashboard.access import company_admin_only
from dashboard.services.capture_settings import (
    CaptureForm,
    RetentionForm,
    UninstallPasswordForm,
    effective_json,
    initial_for,
    save_capture,
    set_uninstall_password,
)

RETENTION_FIELDS = ("video_retention_days", "data_retention_days")


def _audit(request, section, **extra):
    company = request.company
    audit(request, AuditLog.Action.SETTINGS_CHANGE, target=f"company:{company.pk}", section=section, **extra)


@company_admin_only
@require_http_methods(["GET", "POST"])
def capture(request):
    company = request.company
    form = CaptureForm(request.POST or None, initial=initial_for(company))
    if request.method == "POST" and form.is_valid():
        before = {"capture_config": company.capture_config, "stealth": company.stealth}
        save_capture(company, form.cleaned_data)
        _audit(request, "capture", before=before, capture_config=company.capture_config, stealth=company.stealth)
        messages.success(request, _("Saved. Each PC picks up the change the next time it fetches its settings."))
        return redirect("dashboard:settings_capture")
    context = {"nav": "settings", "form": form, "effective": effective_json(company)}
    return render(request, "dashboard/settings/capture.html", context)


@company_admin_only
@require_http_methods(["GET", "POST"])
def retention(request):
    company = request.company
    before = {name: getattr(company, name) for name in RETENTION_FIELDS}
    form = RetentionForm(request.POST or None, instance=company)
    if request.method == "POST" and form.is_valid():
        form.save(commit=False)
        company.save(update_fields=list(RETENTION_FIELDS))
        after = {name: getattr(company, name) for name in RETENTION_FIELDS}
        _audit(request, "retention", before=before, **after)
        if any(after[name] < before[name] for name in RETENTION_FIELDS):
            messages.warning(
                request,
                _("Saved. Data older than the new limits is deleted at tonight's clean-up (21:00 UTC) and cannot be recovered."),
            )
        else:
            messages.success(request, _("Saved."))
        return redirect("dashboard:settings_retention")
    return render(request, "dashboard/settings/retention.html", {"nav": "settings", "form": form, "current": before})


@company_admin_only
@require_http_methods(["GET", "POST"])
def uninstall_password(request):
    company = request.company
    form = UninstallPasswordForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        op = set_uninstall_password(company, form.cleaned_data["password1"])
        _audit(request, "uninstall_password", op=op)
        messages.success(request, _("Uninstall password saved. Each PC picks it up the next time it fetches its settings."))
        return redirect("dashboard:settings_uninstall")
    context = {"nav": "settings", "form": form, "is_set": bool(company.uninstall_password_hash)}
    return render(request, "dashboard/settings/uninstall.html", context)
```

- [ ] **Step 8: URLs and the settings home**

In `server/dashboard/urls.py`, add `settings_capture,` to the `from dashboard.views import (…)` block, between `settings_index,` and `settings_rules,`. Then directly after the line `    path("settings/productivity/<int:pk>/delete", settings_rules.rule_delete, name="settings_rule_delete"),` add:

```python
    path("settings/capture", settings_capture.capture, name="settings_capture"),
    path("settings/retention", settings_capture.retention, name="settings_retention"),
    path("settings/uninstall-password", settings_capture.uninstall_password, name="settings_uninstall"),
```

In `server/dashboard/views/settings_index.py`, directly above `]  # end SECTIONS`, add:

```python
    ("dashboard:settings_capture", _("Capture and privacy"), _("Screenshots, video, private apps and sites, stealth mode.")),
    ("dashboard:settings_retention", _("Retention"), _("How long recordings and other data are kept.")),
    ("dashboard:settings_uninstall", _("Uninstall password"), _("The password needed to remove Argus from a PC.")),
```

- [ ] **Step 9: Write the templates**

`server/dashboard/templates/dashboard/settings/capture.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "Capture and privacy" %} · Argus{% endblock %}
{% block content %}
{% include "dashboard/settings/_back.html" %}
<div class="page-head"><h1>{% translate "Capture and privacy" %}</h1></div>
<div class="grid grid-2">
  <form class="card settings-form" method="post" novalidate>
    {% csrf_token %}
    {% include "dashboard/partials/form_fields.html" %}
    <div class="form-actions"><button class="btn btn-primary" type="submit">{% translate "Save" %}</button></div>
  </form>
  <section class="card" aria-labelledby="h-effective">
    <h2 id="h-effective">{% translate "What the PCs get" %}</h2>
    <p class="muted">{% translate "The defaults with this company's changes on top. Only the changes are stored." %}</p>
    <pre class="code">{{ effective }}</pre>
  </section>
</div>
{% endblock %}
```

`server/dashboard/templates/dashboard/settings/retention.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "Retention" %} · Argus{% endblock %}
{% block content %}
{% include "dashboard/settings/_back.html" %}
<div class="page-head"><h1>{% translate "Retention" %}</h1></div>
<p class="notice warn">{% translate "Shortening a limit deletes everything older than it at the next nightly clean-up (21:00 UTC). Deleted data cannot be recovered." %}</p>
<p class="muted">{% blocktranslate with video=current.video_retention_days data=current.data_retention_days %}Now: recordings for {{ video }} days, everything else for {{ data }} days.{% endblocktranslate %}</p>
<form class="card section settings-form" method="post" novalidate>
  {% csrf_token %}
  {% include "dashboard/partials/form_fields.html" %}
  <div class="form-actions"><button class="btn btn-primary" type="submit">{% translate "Save" %}</button></div>
</form>
{% endblock %}
```

`server/dashboard/templates/dashboard/settings/uninstall.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "Uninstall password" %} · Argus{% endblock %}
{% block content %}
{% include "dashboard/settings/_back.html" %}
<div class="page-head"><h1>{% translate "Uninstall password" %}</h1></div>
<p>{% if is_set %}{% translate "A password is set. Saving a new one replaces it." %}{% else %}{% translate "No password is set yet." %}{% endif %}</p>
<p class="notice warn">{% translate "Removing Argus from a PC asks for this password. Every PC keeps a scrambled (hashed) copy so it can check the password without the internet, and with enough effort a weak password can be guessed from that copy. Use at least 10 characters, ideally four or more words, and do not use it anywhere else." %}</p>
<form class="card section settings-form" method="post" novalidate>
  {% csrf_token %}
  {% include "dashboard/partials/form_fields.html" %}
  <div class="form-actions"><button class="btn btn-primary" type="submit">{% translate "Save password" %}</button></div>
</form>
{% endblock %}
```

- [ ] **Step 10: Add the CSS**

Append to `server/dashboard/static/dashboard/argus.css`:

```css

/* Plan 4c. Effective-config JSON: scrolls inside its own box and never widens the page. */
.code { max-width: 100%; margin: 0; padding: 0.75rem; overflow-x: auto; border-radius: var(--radius-sm); background: var(--surface-2); font: 0.8125rem/1.5 var(--mono); white-space: pre; -webkit-overflow-scrolling: touch; }
```

- [ ] **Step 11: Run the tests**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q devices/tests/test_config.py devices/tests/test_enroll.py dashboard/tests/test_settings_capture.py dashboard/tests/test_isolation.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: no `F` or `E`. The new tests are 2 in `test_config.py` and 26 in `test_settings_capture.py`.

- [ ] **Step 12: Run the full suite.** Expected: 846 passed (809 + 28 + 9 isolation).

- [ ] **Step 13: Commit**

```bash
git add server/devices/config.py server/devices/tests/test_config.py server/dashboard
git commit -m "feat(dashboard): capture and privacy, retention and uninstall password settings; agent config carries the PBKDF2 hash

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---
### Task 7: PCs and enrolment tokens

**Files:**
- Create: `server/dashboard/services/devices.py`
- Create: `server/dashboard/views/settings_devices.py`
- Modify: `server/dashboard/views/settings_index.py`, `server/dashboard/urls.py`
- Create: `server/dashboard/templates/dashboard/settings/devices.html`, `tokens.html`, `token_issued.html`
- Modify: `server/dashboard/static/dashboard/argus.js`, `argus.css`
- Modify: `server/dashboard/tests/test_isolation.py`
- Test: `server/dashboard/tests/test_settings_devices.py`

- [ ] **Step 1: Write the failing tests** (`server/dashboard/tests/test_settings_devices.py`)

```python
from datetime import timedelta

import pytest
from django.contrib.staticfiles import finders
from django.utils import timezone
from rest_framework.test import APIClient

from audit.models import AuditLog
from dashboard.services.devices import health_summary, token_state
from dashboard.tests.helpers import add_device, add_token
from devices.crypto import sha256_hex
from devices.models import Device, EnrollmentToken

pytestmark = pytest.mark.django_db
DEVICES = "/app/settings/devices"
TOKENS = "/app/settings/tokens"


def test_health_summary_shows_a_few_plain_values():
    health = {"queue_mb": 12, "cpu": 3.5, "helper": True, "drives": {"c": 80}, "version": "x" * 60, "zz": 1}
    assert health_summary(health) == ["cpu: 3.5", "helper: yes", "queue_mb: 12", "version: " + "x" * 40]


def test_health_summary_of_nothing_useful():
    assert health_summary({}) == [] and health_summary(["cpu"]) == [] and health_summary(None) == []


def test_token_states(company):
    now = timezone.now()
    token = add_token(company, days=7, max_uses=2)
    assert token_state(token, now) == "active"
    assert token_state(token, now + timedelta(days=8)) == "expired"
    token.uses = 2
    assert token_state(token, now) == "used_up"
    token.revoked = True
    assert token_state(token, now) == "revoked"


def test_devices_page_lists_pcs_health_and_seats(admin_client, company, other_company):
    add_device(company, "RECEPTION-PC", health={"cpu": 4}, last_seen=timezone.now(), status=Device.Status.ONLINE)
    add_device(company, "OLD-PC", revoked=True)
    add_device(other_company, "FOREIGN-PC")
    html = admin_client.get(DEVICES).content.decode()
    assert "RECEPTION-PC" in html and "OLD-PC" in html and "FOREIGN-PC" not in html
    assert "cpu: 4" in html and "1 of 10 seats in use" in html


def test_revoke_and_restore_are_audited(admin_client, company, company_admin):
    pc = add_device(company, "RECEPTION-PC")
    url = f"{DEVICES}/{pc.pk}/revoke"
    assert admin_client.post(url, {"revoked": "1"}).status_code == 302
    pc.refresh_from_db()
    assert pc.revoked
    assert admin_client.post(url, {"revoked": "0"}).status_code == 302
    pc.refresh_from_db()
    assert not pc.revoked
    rows = list(AuditLog.objects.filter(action=AuditLog.Action.DEVICE_REVOKE).order_by("pk"))
    assert [r.extra for r in rows] == [
        {"hostname": "RECEPTION-PC", "revoked": True}, {"hostname": "RECEPTION-PC", "revoked": False},
    ]
    assert rows[0].user == company_admin and rows[0].target == f"device:{pc.pk}"


def test_restoring_needs_a_free_seat(admin_client, company):
    company.seat_limit = 1
    company.save()
    add_device(company, "PC-1")
    old = add_device(company, "PC-2", revoked=True)
    r = admin_client.post(f"{DEVICES}/{old.pk}/revoke", {"revoked": "0"}, follow=True)
    old.refresh_from_db()
    assert old.revoked and "No seat is free" in r.content.decode()
    assert not AuditLog.objects.filter(action=AuditLog.Action.DEVICE_REVOKE).exists()


def test_a_revoked_pc_is_refused_by_the_agent_api(admin_client, agent, device):
    assert agent.get("/api/agent/config").status_code == 200
    admin_client.post(f"{DEVICES}/{device.pk}/revoke", {"revoked": "1"})
    assert agent.get("/api/agent/config").status_code == 401


def test_a_new_token_is_shown_once(admin_client, company, company_admin):
    r = admin_client.post(TOKENS, {"days": 3, "max_uses": 5})
    assert r.status_code == 200 and "no-store" in r["Cache-Control"]
    raw = r.context["raw"]
    html = r.content.decode()
    assert raw in html and "shown only once" in html
    token = EnrollmentToken.objects.get(company=company)
    assert token.max_uses == 5 and token.token_hash == sha256_hex(raw)
    row = AuditLog.objects.get(action=AuditLog.Action.TOKEN_ISSUE)
    assert row.user == company_admin and row.target == f"enrollment_token:{token.pk}"
    assert row.extra["days"] == 3 and row.extra["max_uses"] == 5 and raw not in str(row.extra)
    assert raw not in admin_client.get(TOKENS).content.decode()


def test_the_issued_token_enrols_a_pc(admin_client, company):
    raw = admin_client.post(TOKENS, {"days": 1, "max_uses": 1}).context["raw"]
    payload = {"token": raw, "hostname": "NEW-PC", "os_version": "Windows 11", "agent_version": "0.1.0"}
    assert APIClient().post("/api/agent/enroll", payload, format="json").status_code == 201


@pytest.mark.parametrize("field,value", [("days", 0), ("days", 31), ("max_uses", 0), ("max_uses", 201)])
def test_token_limits(admin_client, company, field, value):
    r = admin_client.post(TOKENS, {"days": 7, "max_uses": 10, field: value})
    assert r.status_code == 200 and field in r.context["form"].errors
    assert not EnrollmentToken.objects.exists()


def test_token_list_shows_states_and_revoking_is_audited(admin_client, company):
    live = add_token(company)
    used = add_token(company, max_uses=1)
    EnrollmentToken.objects.filter(pk=used.pk).update(uses=1)
    html = admin_client.get(TOKENS).content.decode()
    assert "Active" in html and "Used up" in html
    assert admin_client.post(f"{TOKENS}/{live.pk}/revoke").status_code == 302
    live.refresh_from_db()
    assert live.revoked
    assert AuditLog.objects.get(action=AuditLog.Action.TOKEN_REVOKE).target == f"enrollment_token:{live.pk}"


def test_the_copy_button_script_is_there():
    with open(finders.find("dashboard/argus.js"), encoding="utf-8") as fh:
        js = fh.read()
    assert "[data-copy]" in js and "navigator.clipboard.writeText" in js and "selectAllChildren" in js
```

- [ ] **Step 2: Add the isolation entries**

In `server/dashboard/tests/test_isolation.py`, directly above `}  # end ADMIN_URLS`, add:

```python
    "dashboard:settings_devices": ("get", admin_url("dashboard:settings_devices"), 200, False),
    "dashboard:settings_device_revoke": (
        "post", admin_object_url("dashboard:settings_device_revoke", add_device), 302, True,
    ),
    "dashboard:settings_tokens": ("get", admin_url("dashboard:settings_tokens"), 200, False),
    "dashboard:settings_token_revoke": ("post", admin_object_url("dashboard:settings_token_revoke", add_token), 302, True),
```

- [ ] **Step 3: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_settings_devices.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'dashboard.services.devices'`.

- [ ] **Step 4: Write the service** (`server/dashboard/services/devices.py`)

```python
"""PCs and enrolment tokens on the settings pages."""
from django import forms
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

HEALTH_ITEMS = 4
HEALTH_TEXT = 40
TOKEN_STATES = {
    "active": gettext_lazy("Active"),
    "used_up": gettext_lazy("Used up"),
    "expired": gettext_lazy("Expired"),
    "revoked": gettext_lazy("Revoked"),
}


def health_summary(health):
    """Up to HEALTH_ITEMS "key: value" strings from the agent's last health report.

    Keys are sorted, nested values are skipped, and each part is cut to HEALTH_TEXT characters. The report
    comes from the PC, so it is only ever shown as escaped text.
    """
    if not isinstance(health, dict):
        return []
    items = []
    for key in sorted(health, key=str):
        value = health[key]
        if isinstance(value, bool):
            value = _("yes") if value else _("no")
        elif not isinstance(value, (int, float, str)):
            continue
        items.append(f"{str(key)[:HEALTH_TEXT]}: {str(value)[:HEALTH_TEXT]}")
        if len(items) == HEALTH_ITEMS:
            break
    return items


def token_state(token, now=None):
    """"revoked", "used_up", "expired" or "active", in that order of precedence."""
    now = now or timezone.now()
    if token.revoked:
        return "revoked"
    if token.uses >= token.max_uses:
        return "used_up"
    if token.expires_at <= now:
        return "expired"
    return "active"


class TokenForm(forms.Form):
    days = forms.IntegerField(label=gettext_lazy("Valid for (days)"), min_value=1, max_value=30, initial=7)
    max_uses = forms.IntegerField(label=gettext_lazy("How many PCs it can enrol"), min_value=1, max_value=200, initial=10)
```

- [ ] **Step 5: Write the views** (`server/dashboard/views/settings_devices.py`)

```python
from django.conf import settings
from django.contrib import messages
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from audit.log import audit
from audit.models import AuditLog
from dashboard.access import company_admin_only
from dashboard.scoping import get_scoped_or_404, scoped
from dashboard.services.devices import TOKEN_STATES, TokenForm, health_summary, token_state
from devices.models import Device, EnrollmentToken


@company_admin_only
@require_GET
def devices(request):
    pcs = list(scoped(Device.objects.all(), request).order_by("revoked", "hostname"))
    context = {
        "nav": "settings",
        "rows": [(pc, health_summary(pc.health)) for pc in pcs],
        "in_use": sum(1 for pc in pcs if not pc.revoked),
        "seat_limit": request.company.seat_limit,
    }
    return render(request, "dashboard/settings/devices.html", context)


@company_admin_only
@require_POST
def device_revoke(request, pk):
    """`revoked=1` revokes (the default), `revoked=0` restores while a seat is free."""
    pc = get_scoped_or_404(Device.objects.all(), request, pk=pk)
    revoke = request.POST.get("revoked", "1") != "0"
    if revoke == pc.revoked:
        return redirect("dashboard:settings_devices")
    limit = request.company.seat_limit
    if not revoke and scoped(Device.objects.filter(revoked=False), request).count() >= limit:
        messages.error(request, _("No seat is free (%(n)d of %(n)d in use). Revoke another PC first.") % {"n": limit})
        return redirect("dashboard:settings_devices")
    pc.revoked = revoke
    pc.save(update_fields=["revoked"])
    audit(request, AuditLog.Action.DEVICE_REVOKE, target=f"device:{pc.pk}", hostname=pc.hostname, revoked=revoke)
    if revoke:
        messages.success(request, _("%(pc)s is revoked. It can no longer send data.") % {"pc": pc.hostname})
    else:
        messages.success(request, _("%(pc)s is restored.") % {"pc": pc.hostname})
    return redirect("dashboard:settings_devices")


@company_admin_only
@require_http_methods(["GET", "POST"])
def tokens(request):
    """The tokens, and a form for a new one. A new token's raw value is on the response page and nowhere else."""
    form = TokenForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        days, max_uses = form.cleaned_data["days"], form.cleaned_data["max_uses"]
        token, raw = EnrollmentToken.issue(request.company, days=days, max_uses=max_uses)
        audit(
            request, AuditLog.Action.TOKEN_ISSUE, target=f"enrollment_token:{token.pk}", days=days, max_uses=max_uses,
            expires_at=token.expires_at.isoformat(),
        )
        context = {"nav": "settings", "token": token, "raw": raw, "server_url": settings.ARGUS_PUBLIC_BASE_URL}
        return render(request, "dashboard/settings/token_issued.html", context)
    now = timezone.now()
    rows = []
    for token in scoped(EnrollmentToken.objects.all(), request).order_by("-created_at", "-pk"):
        state = token_state(token, now)
        rows.append((token, state, TOKEN_STATES[state]))
    return render(request, "dashboard/settings/tokens.html", {"nav": "settings", "form": form, "rows": rows})


@company_admin_only
@require_POST
def token_revoke(request, pk):
    token = get_scoped_or_404(EnrollmentToken.objects.all(), request, pk=pk)
    if not token.revoked:
        token.revoked = True
        token.save(update_fields=["revoked"])
        audit(request, AuditLog.Action.TOKEN_REVOKE, target=f"enrollment_token:{token.pk}")
        messages.success(request, _("Token revoked. PCs already enrolled with it keep working."))
    return redirect("dashboard:settings_tokens")
```

- [ ] **Step 6: URLs and the settings home**

In `server/dashboard/urls.py`, add `settings_devices,` to the `from dashboard.views import (…)` block, directly after `settings_capture,`. Then directly after the line `    path("settings/uninstall-password", settings_capture.uninstall_password, name="settings_uninstall"),` add:

```python
    path("settings/devices", settings_devices.devices, name="settings_devices"),
    path("settings/devices/<uuid:pk>/revoke", settings_devices.device_revoke, name="settings_device_revoke"),
    path("settings/tokens", settings_devices.tokens, name="settings_tokens"),
    path("settings/tokens/<int:pk>/revoke", settings_devices.token_revoke, name="settings_token_revoke"),
```

In `server/dashboard/views/settings_index.py`, directly above `]  # end SECTIONS`, add:

```python
    ("dashboard:settings_devices", _("PCs"), _("Monitored PCs, their health, and revoking one.")),
    ("dashboard:settings_tokens", _("Enrolment tokens"), _("Tokens that let a new PC join.")),
```

- [ ] **Step 7: Write the templates**

`server/dashboard/templates/dashboard/settings/devices.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "PCs" %} · Argus{% endblock %}
{% block content %}
{% include "dashboard/settings/_back.html" %}
<div class="page-head">
  <h1>{% translate "PCs" %}</h1>
  <span class="badge">{% blocktranslate with n=in_use limit=seat_limit %}{{ n }} of {{ limit }} seats in use{% endblocktranslate %}</span>
</div>
<p class="muted">{% translate "A revoked PC can no longer send data or fetch settings, and its seat is freed. Restoring it lets it reconnect." %}</p>
{% if rows %}
<table class="table stack">
  <thead>
    <tr>
      <th scope="col">{% translate "PC" %}</th>
      <th scope="col">{% translate "Windows" %}</th>
      <th scope="col">{% translate "Agent" %}</th>
      <th scope="col">{% translate "Status" %}</th>
      <th scope="col">{% translate "Last seen" %}</th>
      <th scope="col">{% translate "Health" %}</th>
      <th scope="col"><span class="visually-hidden">{% translate "Actions" %}</span></th>
    </tr>
  </thead>
  <tbody>
    {% for pc, health in rows %}
    <tr>
      <td data-label="{% translate 'PC' %}"><strong>{{ pc.hostname }}</strong></td>
      <td data-label="{% translate 'Windows' %}">{{ pc.os_version }}</td>
      <td data-label="{% translate 'Agent' %}">{{ pc.agent_version }}</td>
      <td data-label="{% translate 'Status' %}">
        {% if pc.revoked %}<span class="badge">{% translate "Revoked" %}</span>
        {% else %}<span class="badge"><span class="dot dot-{{ pc.status }}" aria-hidden="true"></span>{{ pc.get_status_display }}</span>{% endif %}
      </td>
      <td data-label="{% translate 'Last seen' %}">{% if pc.last_seen %}{{ pc.last_seen|date:"j M, H:i" }}{% else %}—{% endif %}</td>
      <td data-label="{% translate 'Health' %}">
        {% if health %}<ul class="health">{% for item in health %}<li>{{ item }}</li>{% endfor %}</ul>{% else %}—{% endif %}
      </td>
      <td data-label="{% translate 'Actions' %}">
        {% if pc.revoked %}
        <form method="post" action="{% url 'dashboard:settings_device_revoke' pc.pk %}" data-confirm="{% translate 'Restore this PC? It will be able to send data again.' %}">
          {% csrf_token %}
          <input type="hidden" name="revoked" value="0">
          <button class="btn" type="submit">{% translate "Restore" %}</button>
        </form>
        {% else %}
        <form method="post" action="{% url 'dashboard:settings_device_revoke' pc.pk %}" data-confirm="{% translate 'Revoke this PC? It stops sending data at once.' %}">
          {% csrf_token %}
          <input type="hidden" name="revoked" value="1">
          <button class="btn btn-danger" type="submit">{% translate "Revoke" %}</button>
        </form>
        {% endif %}
      </td>
    </tr>
    {% endfor %}
  </tbody>
</table>
{% else %}
<p class="empty">{% translate "No PCs yet. Create an enrolment token to add one." %}</p>
{% endif %}
{% endblock %}
```

`server/dashboard/templates/dashboard/settings/tokens.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "Enrolment tokens" %} · Argus{% endblock %}
{% block content %}
{% include "dashboard/settings/_back.html" %}
<div class="page-head"><h1>{% translate "Enrolment tokens" %}</h1></div>
<p class="muted">{% translate "A PC can join with a token while it is valid and has uses left. Revoking a token does not affect PCs already enrolled with it." %}</p>
<form class="card section settings-form" method="post" novalidate>
  {% csrf_token %}
  <h2>{% translate "New token" %}</h2>
  {% include "dashboard/partials/form_fields.html" %}
  <div class="form-actions"><button class="btn btn-primary" type="submit">{% translate "Create token" %}</button></div>
</form>
{% if rows %}
<table class="table stack">
  <thead>
    <tr>
      <th scope="col">{% translate "Created" %}</th>
      <th scope="col">{% translate "Valid until" %}</th>
      <th scope="col" class="num">{% translate "Used" %}</th>
      <th scope="col">{% translate "State" %}</th>
      <th scope="col"><span class="visually-hidden">{% translate "Actions" %}</span></th>
    </tr>
  </thead>
  <tbody>
    {% for token, state, label in rows %}
    <tr>
      <td data-label="{% translate 'Created' %}">{{ token.created_at|date:"j M Y, H:i" }}</td>
      <td data-label="{% translate 'Valid until' %}">{{ token.expires_at|date:"j M Y, H:i" }}</td>
      <td class="num" data-label="{% translate 'Used' %}">{{ token.uses }} / {{ token.max_uses }}</td>
      <td data-label="{% translate 'State' %}"><span class="badge">{{ label }}</span></td>
      <td data-label="{% translate 'Actions' %}">
        {% if state != "revoked" %}
        <form method="post" action="{% url 'dashboard:settings_token_revoke' token.pk %}" data-confirm="{% translate 'Revoke this token? No new PC can join with it.' %}">
          {% csrf_token %}
          <button class="btn btn-danger" type="submit">{% translate "Revoke" %}</button>
        </form>
        {% endif %}
      </td>
    </tr>
    {% endfor %}
  </tbody>
</table>
{% else %}
<p class="empty">{% translate "No tokens yet." %}</p>
{% endif %}
{% endblock %}
```

`server/dashboard/templates/dashboard/settings/token_issued.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "New enrolment token" %} · Argus{% endblock %}
{% block content %}
<p><a class="back" href="{% url 'dashboard:settings_tokens' %}">‹ {% translate "Enrolment tokens" %}</a></p>
<div class="page-head"><h1>{% translate "New enrolment token" %}</h1></div>
<section class="card section token-box">
  <p class="notice warn"><strong>{% translate "Copy it now. It is shown only once and cannot be shown again." %}</strong></p>
  <code class="secret" id="token-value">{{ raw }}</code>
  <div class="form-actions">
    <button class="btn btn-primary" type="button" data-copy="#token-value" data-copied="{% translate 'Copied' %}">{% translate "Copy token" %}</button>
  </div>
  <dl class="facts">
    <dt>{% translate "Server" %}</dt><dd>{{ server_url }}</dd>
    <dt>{% translate "Valid until" %}</dt><dd>{{ token.expires_at|date:"j M Y, H:i" }}</dd>
    <dt>{% translate "PCs it can enrol" %}</dt><dd>{{ token.max_uses }}</dd>
  </dl>
</section>
{% endblock %}
```

- [ ] **Step 8: The copy button**

In `server/dashboard/static/dashboard/argus.js`, replace:

```js
    if (target.closest("[data-nav-close]")) {
      setNav(false);
      return;
    }
```

with:

```js
    if (target.closest("[data-nav-close]")) {
      setNav(false);
      return;
    }
    // Copy buttons (the one-time enrolment token). Without the clipboard API (plain http) the text is
    // selected instead, so it can be copied by hand.
    var copy = target.closest("[data-copy]");
    if (copy) {
      var source = document.querySelector(copy.getAttribute("data-copy"));
      if (!source) return;
      var select = function () { window.getSelection().selectAllChildren(source); };
      var done = function () { copy.textContent = copy.getAttribute("data-copied") || copy.textContent; };
      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(source.textContent.trim()).then(done, select);
      } else {
        select();
      }
      return;
    }
```

- [ ] **Step 9: Add the CSS**

Append to `server/dashboard/static/dashboard/argus.css`:

```css

/* Plan 4c. PCs and tokens: health lines, and the one-time token in a large, wrapping box. */
.health { margin: 0; padding: 0; color: var(--muted); font-size: 0.8125rem; list-style: none; }
.health li { overflow-wrap: anywhere; }
.token-box { display: grid; gap: 0.75rem; }
.token-box .notice { margin: 0; }
.token-box .secret { display: block; font-size: 1rem; user-select: all; }
.token-box .form-actions { padding-bottom: 0; }
```

- [ ] **Step 10: Run the tests**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_settings_devices.py dashboard/tests/test_isolation.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: no `F` or `E`. `test_settings_devices.py` has 15 tests.

- [ ] **Step 11: Run the full suite.** Expected: 877 passed (846 + 15 + 16 isolation).

- [ ] **Step 12: Commit**

```bash
git add server/dashboard
git commit -m "feat(dashboard): PCs page with revoke and restore; enrolment tokens shown once with a copy button

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---
### Task 8: Windows accounts, employees and departments

Mapping goes through `monitoring.services.map_windows_account`. It re-attributes every captured row and every alert of the account, and it marks the activity days of both the old and the new employee dirty.

Employees are not hard-deleted: switching off "Active" is how one is removed. A hard delete would cascade-delete the employee's daily summaries and leave all their captured rows unattributed.

A department cannot be deleted while it still has employees. The page names how many employees there are and asks for them to be moved first. The other choice, setting their department to empty, would quietly change which productivity rules apply to them.

**Files:**
- Create: `server/dashboard/services/people.py`
- Create: `server/dashboard/views/settings_people.py`
- Modify: `server/dashboard/views/settings_index.py`, `server/dashboard/urls.py`
- Create: `server/dashboard/templates/dashboard/settings/windows_accounts.html`, `employees.html`, `employee_form.html`, `departments.html`, `department_form.html`
- Modify: `server/dashboard/static/dashboard/argus.css`
- Modify: `server/dashboard/tests/test_isolation.py`
- Test: `server/dashboard/tests/test_settings_people.py`

- [ ] **Step 1: Write the failing tests** (`server/dashboard/tests/test_settings_people.py`)

```python
import pytest

from analytics.models import DirtyDay
from audit.models import AuditLog
from companies.models import Department
from dashboard.services.days import local_today
from dashboard.services.people import EmployeeForm
from dashboard.tests.helpers import (
    add_department,
    add_event,
    add_summary,
    add_windows_account,
    local,
    make_staff,
)
from monitoring.models import Employee

pytestmark = pytest.mark.django_db
WA = "/app/settings/windows-accounts"
EMPLOYEES = "/app/settings/employees"
DEPARTMENTS = "/app/settings/departments"


def changes():
    return list(AuditLog.objects.filter(action=AuditLog.Action.SETTINGS_CHANGE).order_by("pk"))


def test_unmapped_windows_accounts_come_first(admin_client, world, other_company):
    add_windows_account(world.company, "aaa-mapped", employee=world.rahim)
    add_windows_account(world.company, "zzz-new")
    add_windows_account(other_company, "foreign-account")
    html = admin_client.get(WA).content.decode()
    assert html.index("zzz-new") < html.index("aaa-mapped")
    assert "foreign-account" not in html


def test_mapping_moves_the_accounts_activity_and_is_audited(admin_client, world, company_admin):
    account = world.rahim.session.windows_account
    day = local_today(world.company)
    event = add_event(world.rahim, local(day, 9), local(day, 9, 5))
    r = admin_client.post(f"{WA}/{account.pk}", {"employee": world.karim.pk})
    assert r.status_code == 302 and r.url == WA
    event.refresh_from_db()
    account.refresh_from_db()
    assert account.employee == world.karim and event.employee == world.karim
    assert DirtyDay.objects.filter(employee=world.karim, date=day).exists()
    row = AuditLog.objects.get(action=AuditLog.Action.WINDOWS_ACCOUNT_MAP)
    assert row.user == company_admin and row.company == world.company and row.target == f"windows_account:{account.pk}"
    assert row.extra == {
        "sid": account.sid, "account": "rahim", "before": {"employee": world.rahim.pk, "name": "Rahim"},
        "employee": world.karim.pk, "name": "Karim",
    }


def test_unmapping(admin_client, world):
    account = world.rahim.session.windows_account
    assert admin_client.post(f"{WA}/{account.pk}", {"employee": ""}).status_code == 302
    account.refresh_from_db()
    assert account.employee is None
    assert AuditLog.objects.get(action=AuditLog.Action.WINDOWS_ACCOUNT_MAP).extra["employee"] is None


def test_mapping_to_another_companys_employee_is_404(admin_client, world):
    account = add_windows_account(world.company, "newcomer")
    assert admin_client.post(f"{WA}/{account.pk}", {"employee": world.outsider.pk}).status_code == 404
    assert admin_client.post(f"{WA}/{account.pk}", {"employee": "²"}).status_code == 404
    account.refresh_from_db()
    assert account.employee is None
    assert not AuditLog.objects.filter(action=AuditLog.Action.WINDOWS_ACCOUNT_MAP).exists()


def test_saving_the_same_mapping_changes_nothing(admin_client, world):
    account = world.rahim.session.windows_account
    assert admin_client.post(f"{WA}/{account.pk}", {"employee": world.rahim.pk}).status_code == 302
    assert not AuditLog.objects.filter(action=AuditLog.Action.WINDOWS_ACCOUNT_MAP).exists()


def test_creating_an_employee_is_audited(admin_client, world):
    boss = make_staff(world.company, email="boss@este.test")
    data = {"name": "  Nasrin   Akter ", "department": world.pharmacy.pk, "manager": boss.pk, "active": "on"}
    r = admin_client.post(f"{EMPLOYEES}/new", data)
    assert r.status_code == 302 and r.url == EMPLOYEES
    nasrin = Employee.objects.get(company=world.company, name="Nasrin Akter")
    assert (nasrin.department, nasrin.manager, nasrin.active) == (world.pharmacy, boss, True)
    (row,) = changes()
    assert row.target == f"employee:{nasrin.pk}"
    assert row.extra == {
        "section": "employees", "op": "create", "name": "Nasrin Akter", "department": world.pharmacy.pk,
        "manager": boss.pk, "active": True,
    }
    assert "Nasrin Akter" in admin_client.get(EMPLOYEES).content.decode()


def test_employee_form_offers_only_this_companys_departments_and_active_users(world, other_company, company_admin):
    gone = make_staff(world.company, email="gone@este.test")
    gone.is_active = False
    gone.save()
    foreign_user = make_staff(other_company, email="x@other.test")
    form = EmployeeForm(world.company)
    assert set(form.fields["department"].queryset) == {world.pharmacy, world.sales}
    assert set(form.fields["manager"].queryset) == {company_admin}
    data = {"name": "X", "department": add_department(other_company).pk, "manager": foreign_user.pk, "active": "on"}
    bad = EmployeeForm(world.company, data)
    assert not bad.is_valid() and {"department", "manager"} <= set(bad.errors)


def test_moving_an_employee_to_another_department_recomputes_their_days(admin_client, world):
    today = local_today(world.company)
    add_summary(world.rahim, today)
    add_summary(world.karim, today)
    admin_client.post(f"{EMPLOYEES}/{world.rahim.pk}", {"name": "Rahim", "department": world.sales.pk, "active": "on"})
    world.rahim.refresh_from_db()
    assert world.rahim.department == world.sales
    assert set(DirtyDay.objects.values_list("employee_id", flat=True)) == {world.rahim.pk}
    DirtyDay.objects.all().delete()
    admin_client.post(f"{EMPLOYEES}/{world.rahim.pk}", {"name": "Rahim Uddin", "department": world.sales.pk, "active": "on"})
    assert not DirtyDay.objects.exists()


def test_deactivating_an_employee(admin_client, world):
    admin_client.post(f"{EMPLOYEES}/{world.karim.pk}", {"name": "Karim", "department": world.sales.pk})
    world.karim.refresh_from_db()
    assert not world.karim.active
    (row,) = changes()
    assert row.extra["op"] == "update" and row.extra["before"]["active"] is True and row.extra["active"] is False


def test_creating_departments_and_refusing_a_duplicate_name(admin_client, world):
    assert admin_client.post(DEPARTMENTS, {"name": " Front   desk "}).status_code == 302
    assert Department.objects.filter(company=world.company, name="Front desk").exists()
    r = admin_client.post(DEPARTMENTS, {"name": "pharmacy"})
    assert r.status_code == 200 and "There is already a department with this name." in r.content.decode()
    assert len(changes()) == 1


def test_renaming_a_department(admin_client, world):
    assert admin_client.post(f"{DEPARTMENTS}/{world.sales.pk}", {"name": "Sales & Marketing"}).status_code == 302
    world.sales.refresh_from_db()
    assert world.sales.name == "Sales & Marketing"
    (row,) = changes()
    assert row.extra == {"section": "departments", "op": "rename", "before": "Sales", "name": "Sales & Marketing"}


def test_a_department_with_employees_cannot_be_deleted(admin_client, world):
    r = admin_client.post(f"{DEPARTMENTS}/{world.sales.pk}/delete", follow=True)
    assert Department.objects.filter(pk=world.sales.pk).exists()
    assert "still has 1 employee" in r.content.decode()
    assert changes() == []


def test_an_empty_department_is_deleted(admin_client, world):
    empty = add_department(world.company, "Empty")
    assert admin_client.post(f"{DEPARTMENTS}/{empty.pk}/delete").status_code == 302
    assert not Department.objects.filter(pk=empty.pk).exists()
    (row,) = changes()
    assert row.extra == {"section": "departments", "op": "delete", "name": "Empty"}
```

- [ ] **Step 2: Add the isolation entries**

In `server/dashboard/tests/test_isolation.py`, directly above `}  # end ADMIN_URLS`, add:

```python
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
```

- [ ] **Step 3: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_settings_people.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'dashboard.services.people'`.

- [ ] **Step 4: Write the service** (`server/dashboard/services/people.py`)

```python
"""Employees and departments on the settings pages."""
from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from accounts.models import User
from companies.models import Department
from dashboard.services.recompute import mark_recent_days_dirty
from monitoring.models import Employee

DEPARTMENT_TAKEN = _("There is already a department with this name.")


def _tidy(name):
    return " ".join((name or "").split())


class EmployeeForm(forms.ModelForm):
    class Meta:
        model = Employee
        fields = ["name", "department", "manager", "active"]
        labels = {"name": _("Name"), "department": _("Department"), "manager": _("Manager"), "active": _("Active")}
        help_texts = {
            "manager": _("The dashboard user responsible for this employee."),
            "active": _("Inactive employees leave the overview and the employee list. Their data is kept."),
        }

    def __init__(self, company, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["department"].queryset = Department.objects.filter(company=company).order_by("name")
        self.fields["department"].empty_label = _("No department")
        self.fields["manager"].queryset = User.objects.filter(company=company, is_active=True).order_by("email")
        self.fields["manager"].empty_label = _("No manager")

    def clean_name(self):
        return _tidy(self.cleaned_data["name"])


def employee_fields(employee):
    """The employee as audit `extra`."""
    return {
        "name": employee.name,
        "department": employee.department_id,
        "manager": employee.manager_id,
        "active": employee.active,
    }


def save_employee(form, company):
    """Save a valid EmployeeForm. Productivity rules can differ per department, so moving an existing employee
    to another department recomputes their last 31 days."""
    moved = form.instance.pk is not None and "department" in form.changed_data
    employee = form.save()
    if moved:
        mark_recent_days_dirty(company, employee_ids=[employee.pk])
    return employee


class DepartmentForm(forms.ModelForm):
    class Meta:
        model = Department
        fields = ["name"]
        labels = {"name": _("Name")}

    def __init__(self, company, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.company = company

    def clean_name(self):
        """Names are unique per company, ignoring case and extra spaces."""
        name = _tidy(self.cleaned_data["name"])
        clash = Department.objects.filter(company=self.company, name__iexact=name)
        if self.instance.pk:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise ValidationError(DEPARTMENT_TAKEN)
        return name
```

- [ ] **Step 5: Write the views** (`server/dashboard/views/settings_people.py`)

```python
from django.contrib import messages
from django.db.models import BooleanField, Count, ExpressionWrapper, Q
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from audit.log import audit
from audit.models import AuditLog
from companies.models import Department
from dashboard.access import company_admin_only
from dashboard.scoping import get_scoped_or_404, scoped
from dashboard.services.people import DEPARTMENT_TAKEN, DepartmentForm, EmployeeForm, employee_fields, save_employee
from dashboard.services.saving import save_unique
from monitoring.models import Employee, WindowsAccount
from monitoring.services import map_windows_account


def _changed(request, target, section, op, **extra):
    audit(request, AuditLog.Action.SETTINGS_CHANGE, target=target, section=section, op=op, **extra)


# Windows accounts


@company_admin_only
@require_GET
def windows_accounts(request):
    """Unmapped accounts first, so new sign-ins are easy to spot."""
    mapped = ExpressionWrapper(Q(employee__isnull=False), output_field=BooleanField())
    accounts = (
        scoped(WindowsAccount.objects.select_related("employee"), request)
        .annotate(mapped=mapped)
        .order_by("mapped", "username", "pk")
    )
    employees = scoped(Employee.objects.filter(active=True), request).order_by("name")
    context = {"nav": "settings", "accounts": accounts, "employees": employees}
    return render(request, "dashboard/settings/windows_accounts.html", context)


def _chosen_employee(request):
    """The employee picked in the form: None for "not mapped", else one in scope (anything else is a 404)."""
    value = request.POST.get("employee", "")
    if not value:
        return None
    try:
        pk = int(value)
    except ValueError:
        raise Http404
    return get_scoped_or_404(Employee.objects.all(), request, pk=pk)


def _who(employee):
    return {"employee": employee.pk if employee else None, "name": employee.name if employee else ""}


@company_admin_only
@require_POST
def windows_account_map(request, pk):
    account = get_scoped_or_404(WindowsAccount.objects.select_related("employee", "company"), request, pk=pk)
    employee = _chosen_employee(request)
    before = account.employee
    if (employee.pk if employee else None) == account.employee_id:
        messages.info(request, _("Nothing changed."))
        return redirect("dashboard:settings_windows_accounts")
    map_windows_account(account, employee)
    audit(
        request, AuditLog.Action.WINDOWS_ACCOUNT_MAP, target=f"windows_account:{account.pk}", sid=account.sid,
        account=str(account), before=_who(before), **_who(employee),
    )
    if employee is None:
        messages.success(request, _("%(account)s is no longer mapped.") % {"account": account})
    else:
        messages.success(
            request,
            _("%(account)s now belongs to %(name)s. Its earlier activity moved too, and summaries are recalculated.")
            % {"account": account, "name": employee.name},
        )
    return redirect("dashboard:settings_windows_accounts")


# Employees


@company_admin_only
@require_GET
def employee_list(request):
    employees = (
        scoped(Employee.objects.select_related("department", "manager"), request)
        .annotate(account_count=Count("windows_accounts"))
        .order_by("-active", "name", "pk")
    )
    return render(request, "dashboard/settings/employees.html", {"nav": "settings", "employees": employees})


def _employee_form(request, employee):
    creating = employee.pk is None
    before = None if creating else employee_fields(employee)
    form = EmployeeForm(request.company, request.POST or None, instance=employee)
    if request.method == "POST" and form.is_valid():
        employee = save_employee(form, request.company)
        history = {"op": "create"} if creating else {"op": "update", "before": before}
        _changed(request, f"employee:{employee.pk}", "employees", **history, **employee_fields(employee))
        messages.success(request, _("%(name)s saved.") % {"name": employee.name})
        return redirect("dashboard:settings_employees")
    context = {"nav": "settings", "form": form, "subject": None if creating else employee}
    return render(request, "dashboard/settings/employee_form.html", context)


@company_admin_only
@require_http_methods(["GET", "POST"])
def employee_new(request):
    return _employee_form(request, Employee(company=request.company))


@company_admin_only
@require_http_methods(["GET", "POST"])
def employee_edit(request, pk):
    return _employee_form(request, get_scoped_or_404(Employee.objects.all(), request, pk=pk))


# Departments


@company_admin_only
@require_http_methods(["GET", "POST"])
def department_list(request):
    """The departments, and a form to add one."""
    form = DepartmentForm(request.company, request.POST or None, instance=Department(company=request.company))
    if request.method == "POST" and form.is_valid():
        department = save_unique(form, "name", DEPARTMENT_TAKEN)
        if department is not None:
            _changed(request, f"department:{department.pk}", "departments", "create", name=department.name)
            messages.success(request, _("%(name)s added.") % {"name": department.name})
            return redirect("dashboard:settings_departments")
    departments = (
        scoped(Department.objects.all(), request)
        .annotate(staff=Count("employees", distinct=True), manager_count=Count("managers", distinct=True))
        .order_by("name")
    )
    return render(request, "dashboard/settings/departments.html", {"nav": "settings", "form": form, "departments": departments})


@company_admin_only
@require_http_methods(["GET", "POST"])
def department_edit(request, pk):
    department = get_scoped_or_404(Department.objects.all(), request, pk=pk)
    before = department.name
    form = DepartmentForm(request.company, request.POST or None, instance=department)
    if request.method == "POST" and form.is_valid() and save_unique(form, "name", DEPARTMENT_TAKEN) is not None:
        _changed(request, f"department:{department.pk}", "departments", "rename", before=before, name=department.name)
        messages.success(request, _("Department renamed."))
        return redirect("dashboard:settings_departments")
    context = {"nav": "settings", "form": form, "department": department}
    return render(request, "dashboard/settings/department_form.html", context)


@company_admin_only
@require_POST
def department_delete(request, pk):
    """Refused while employees are in it: they must be moved first, on purpose."""
    department = get_scoped_or_404(Department.objects.all(), request, pk=pk)
    staff = scoped(Employee.objects.filter(department=department), request).count()
    if staff:
        messages.error(
            request,
            ngettext(
                "%(name)s still has %(n)d employee. Move them to another department first.",
                "%(name)s still has %(n)d employees. Move them to another department first.",
                staff,
            )
            % {"name": department.name, "n": staff},
        )
        return redirect("dashboard:settings_departments")
    _changed(request, f"department:{department.pk}", "departments", "delete", name=department.name)
    department.delete()
    messages.success(request, _("Department deleted."))
    return redirect("dashboard:settings_departments")
```

- [ ] **Step 6: URLs and the settings home**

In `server/dashboard/urls.py`, add `settings_people,` to the `from dashboard.views import (…)` block, directly after `settings_index,`. Then directly after the line `    path("settings/tokens/<int:pk>/revoke", settings_devices.token_revoke, name="settings_token_revoke"),` add:

```python
    path("settings/windows-accounts", settings_people.windows_accounts, name="settings_windows_accounts"),
    path("settings/windows-accounts/<int:pk>", settings_people.windows_account_map, name="settings_windows_account_map"),
    path("settings/employees", settings_people.employee_list, name="settings_employees"),
    path("settings/employees/new", settings_people.employee_new, name="settings_employee_new"),
    path("settings/employees/<int:pk>", settings_people.employee_edit, name="settings_employee_edit"),
    path("settings/departments", settings_people.department_list, name="settings_departments"),
    path("settings/departments/<int:pk>", settings_people.department_edit, name="settings_department_edit"),
    path("settings/departments/<int:pk>/delete", settings_people.department_delete, name="settings_department_delete"),
```

In `server/dashboard/views/settings_index.py`, directly above `]  # end SECTIONS`, add:

```python
    ("dashboard:settings_windows_accounts", _("Windows accounts"), _("Which employee each Windows sign-in belongs to.")),
    ("dashboard:settings_employees", _("Employees"), _("Names, departments, managers, and who is active.")),
    ("dashboard:settings_departments", _("Departments"), _("Departments, for rules, reports and managers.")),
```

- [ ] **Step 7: Write the templates**

`server/dashboard/templates/dashboard/settings/windows_accounts.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "Windows accounts" %} · Argus{% endblock %}
{% block content %}
{% include "dashboard/settings/_back.html" %}
<div class="page-head"><h1>{% translate "Windows accounts" %}</h1></div>
<p class="muted">{% translate "A Windows account appears when someone first signs in to a monitored PC. Map it to the employee who uses it. Its earlier activity, screenshots, recordings and alerts move with it, and daily summaries are recalculated." %}</p>
{% if accounts %}
<table class="table stack">
  <thead>
    <tr>
      <th scope="col">{% translate "Windows account" %}</th>
      <th scope="col">{% translate "Employee" %}</th>
    </tr>
  </thead>
  <tbody>
    {% for account in accounts %}
    <tr>
      <td data-label="{% translate 'Windows account' %}">
        <div class="cell-main">
          <span><strong>{{ account }}</strong>{% if not account.employee_id %} <span class="badge">{% translate "Not mapped" %}</span>{% endif %}</span>
          <span class="muted help">{{ account.sid }}</span>
        </div>
      </td>
      <td data-label="{% translate 'Employee' %}">
        <form class="map-form" method="post" action="{% url 'dashboard:settings_windows_account_map' account.pk %}">
          {% csrf_token %}
          <label class="visually-hidden" for="wa-{{ account.pk }}">{% blocktranslate with name=account %}Employee for {{ name }}{% endblocktranslate %}</label>
          <select id="wa-{{ account.pk }}" name="employee">
            <option value="">{% translate "Not mapped" %}</option>
            {% if account.employee and not account.employee.active %}<option value="{{ account.employee.pk }}" selected>{{ account.employee.name }} ({% translate "inactive" %})</option>{% endif %}
            {% for e in employees %}<option value="{{ e.pk }}"{% if e.pk == account.employee_id %} selected{% endif %}>{{ e.name }}</option>{% endfor %}
          </select>
          <button class="btn" type="submit">{% translate "Save" %}</button>
        </form>
      </td>
    </tr>
    {% endfor %}
  </tbody>
</table>
{% else %}
<p class="empty">{% translate "No Windows accounts yet. They appear once a PC is enrolled and someone signs in." %}</p>
{% endif %}
{% endblock %}
```

`server/dashboard/templates/dashboard/settings/employees.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "Employees" %} · Argus{% endblock %}
{% block content %}
{% include "dashboard/settings/_back.html" %}
<div class="page-head">
  <h1>{% translate "Employees" %}</h1>
  <a class="btn btn-primary" href="{% url 'dashboard:settings_employee_new' %}">{% translate "New employee" %}</a>
</div>
{% if employees %}
<table class="table stack">
  <thead>
    <tr>
      <th scope="col">{% translate "Name" %}</th>
      <th scope="col">{% translate "Department" %}</th>
      <th scope="col">{% translate "Manager" %}</th>
      <th scope="col" class="num">{% translate "Windows accounts" %}</th>
      <th scope="col">{% translate "Status" %}</th>
    </tr>
  </thead>
  <tbody>
    {% for e in employees %}
    <tr>
      <td data-label="{% translate 'Name' %}"><a class="cell-link" href="{% url 'dashboard:settings_employee_edit' e.pk %}">{{ e.name }}</a></td>
      <td data-label="{% translate 'Department' %}">{{ e.department.name|default:"—" }}</td>
      <td data-label="{% translate 'Manager' %}">{{ e.manager.email|default:"—" }}</td>
      <td class="num" data-label="{% translate 'Windows accounts' %}">{{ e.account_count }}</td>
      <td data-label="{% translate 'Status' %}">{% if e.active %}{% translate "Active" %}{% else %}<span class="badge">{% translate "Inactive" %}</span>{% endif %}</td>
    </tr>
    {% endfor %}
  </tbody>
</table>
{% else %}
<p class="empty">{% translate "No employees yet." %}</p>
{% endif %}
{% endblock %}
```

`server/dashboard/templates/dashboard/settings/employee_form.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% if subject %}{{ subject.name }}{% else %}{% translate "New employee" %}{% endif %} · Argus{% endblock %}
{% block content %}
<p><a class="back" href="{% url 'dashboard:settings_employees' %}">‹ {% translate "Employees" %}</a></p>
<div class="page-head"><h1>{% if subject %}{{ subject.name }}{% else %}{% translate "New employee" %}{% endif %}</h1></div>
<form class="card section settings-form" method="post" novalidate>
  {% csrf_token %}
  {% include "dashboard/partials/form_fields.html" %}
  <div class="form-actions">
    <button class="btn btn-primary" type="submit">{% translate "Save" %}</button>
    <a class="btn" href="{% url 'dashboard:settings_employees' %}">{% translate "Cancel" %}</a>
  </div>
</form>
{% endblock %}
```

`server/dashboard/templates/dashboard/settings/departments.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "Departments" %} · Argus{% endblock %}
{% block content %}
{% include "dashboard/settings/_back.html" %}
<div class="page-head"><h1>{% translate "Departments" %}</h1></div>
<form class="card section settings-form" method="post" novalidate>
  {% csrf_token %}
  <h2>{% translate "Add a department" %}</h2>
  {% include "dashboard/partials/form_fields.html" %}
  <div class="form-actions"><button class="btn btn-primary" type="submit">{% translate "Add" %}</button></div>
</form>
{% if departments %}
<table class="table stack">
  <thead>
    <tr>
      <th scope="col">{% translate "Name" %}</th>
      <th scope="col" class="num">{% translate "Employees" %}</th>
      <th scope="col" class="num">{% translate "Managers" %}</th>
      <th scope="col"><span class="visually-hidden">{% translate "Actions" %}</span></th>
    </tr>
  </thead>
  <tbody>
    {% for d in departments %}
    <tr>
      <td data-label="{% translate 'Name' %}"><a class="cell-link" href="{% url 'dashboard:settings_department_edit' d.pk %}">{{ d.name }}</a></td>
      <td class="num" data-label="{% translate 'Employees' %}">{{ d.staff }}</td>
      <td class="num" data-label="{% translate 'Managers' %}">{{ d.manager_count }}</td>
      <td data-label="{% translate 'Actions' %}">
        <form method="post" action="{% url 'dashboard:settings_department_delete' d.pk %}" data-confirm="{% translate 'Delete this department? Its own productivity rules are deleted too, and its managers no longer see it.' %}">
          {% csrf_token %}
          <button class="btn btn-danger" type="submit">{% translate "Delete" %}</button>
        </form>
      </td>
    </tr>
    {% endfor %}
  </tbody>
</table>
{% else %}
<p class="empty">{% translate "No departments yet." %}</p>
{% endif %}
{% endblock %}
```

`server/dashboard/templates/dashboard/settings/department_form.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{{ department.name }} · Argus{% endblock %}
{% block content %}
<p><a class="back" href="{% url 'dashboard:settings_departments' %}">‹ {% translate "Departments" %}</a></p>
<div class="page-head"><h1>{% translate "Rename department" %}</h1></div>
<form class="card section settings-form" method="post" novalidate>
  {% csrf_token %}
  {% include "dashboard/partials/form_fields.html" %}
  <div class="form-actions">
    <button class="btn btn-primary" type="submit">{% translate "Save" %}</button>
    <a class="btn" href="{% url 'dashboard:settings_departments' %}">{% translate "Cancel" %}</a>
  </div>
</form>
{% endblock %}
```

- [ ] **Step 8: Add the CSS**

Append to `server/dashboard/static/dashboard/argus.css`:

```css

/* Plan 4c. Windows-account mapping: the select and its Save button share a row and wrap on narrow screens. */
.map-form { display: flex; flex: 1; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 0.5rem; min-width: 0; }
.map-form select { flex: 1 1 12rem; min-width: 0; }
```

- [ ] **Step 9: Run the tests**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_settings_people.py dashboard/tests/test_isolation.py monitoring/tests 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: no `F` or `E`. `test_settings_people.py` has 13 tests.

- [ ] **Step 10: Run the full suite.** Expected: 922 passed (877 + 13 + 32 isolation).

- [ ] **Step 11: Commit**

```bash
git add server/dashboard
git commit -m "feat(dashboard): Windows-account mapping, employees and departments settings

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---
### Task 9: Passwords: change your own, forgot password, set a password from a link

**How the links work:**
- Invitations (Task 10) and "Forgot your password?" both email a link to `password/reset/<uidb64>/<token>`. That URL is Django's `PasswordResetConfirmView` with our template.
- The token comes from `PasswordResetTokenGenerator` (`default_token_generator`). A link stops working after `PASSWORD_RESET_TIMEOUT` (set here to 3 days), once the password is set, and after the user next signs in.
- Links are built from `ARGUS_PUBLIC_BASE_URL`, never from the request's Host header, so a forged Host cannot point a link at another site.

**Rate limit and enumeration:**
- django-axes does not cover the forgot-password form, so a cache counter limits it to 5 requests per hour per IP and 5 per hour per email address.
- Too many from one IP gets a 429 page. Too many for one address is dropped silently.
- A known address, an unknown one and an address over its limit all get the same redirect to the same page.
- A link goes to any active user, including an invited user who never set a password, so an expired invitation can be renewed this way.

**Files:**
- Modify: `server/argus/settings.py`
- Create: `server/dashboard/services/passwords.py`, `server/dashboard/services/throttle.py`
- Create: `server/dashboard/views/account.py`
- Modify: `server/dashboard/urls.py`
- Create: `server/dashboard/templates/dashboard/account/password.html`, `auth/password_forgot.html`, `auth/password_forgot_sent.html`, `auth/password_throttled.html`, `auth/password_set.html`, `emails/invite_subject.txt`, `emails/invite.txt`, `emails/password_reset_subject.txt`, `emails/password_reset.txt`
- Modify: `server/dashboard/templates/dashboard/auth/base_auth.html`, `auth/login.html`, `app.html`
- Modify: `server/dashboard/static/dashboard/argus.css`
- Modify: `server/dashboard/tests/test_isolation.py`
- Test: `server/dashboard/tests/test_passwords.py`

- [ ] **Step 1: Write the failing tests** (`server/dashboard/tests/test_passwords.py`)

```python
import re
from datetime import datetime, timedelta

import pytest
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.core import mail
from django.core.cache import cache
from django.test import Client

from audit.models import AuditLog
from dashboard.services.passwords import password_link
from dashboard.services.throttle import allow
from dashboard.tests.helpers import PASSWORD

pytestmark = pytest.mark.django_db
FORGOT = "/app/password/forgot"
SENT = "/app/password/forgot/sent"
NEW = "Shapla-river-boat-2026"


@pytest.fixture(autouse=True)
def private_cache(settings):
    """A private in-memory cache: the throttle must never touch the shared dev Redis."""
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "pw"}}
    cache.clear()
    yield
    cache.clear()


def emailed_path(message, settings):
    link = re.search(r"https?://\S+/app/password/reset/\S+", message.body).group(0)
    assert link.startswith(settings.ARGUS_PUBLIC_BASE_URL)
    return link.removeprefix(settings.ARGUS_PUBLIC_BASE_URL)


def test_links_last_three_days(settings):
    assert settings.PASSWORD_RESET_TIMEOUT == 3 * 24 * 3600


def test_links_use_the_public_base_url(settings, company_admin):
    settings.ARGUS_PUBLIC_BASE_URL = "https://argus.example"
    assert password_link(company_admin).startswith("https://argus.example/app/password/reset/")


def test_the_throttle_allows_five_per_window():
    assert [allow("t:x", 5, 3600) for _ in range(6)] == [True] * 5 + [False]
    assert allow("t:y", 5, 3600)


def test_changing_your_password_keeps_you_signed_in_and_is_audited(admin_client, company_admin):
    r = admin_client.post("/app/account/password", {"old_password": PASSWORD, "new_password1": NEW, "new_password2": NEW})
    assert r.status_code == 302 and r.url == "/app/account/password"
    company_admin.refresh_from_db()
    assert company_admin.check_password(NEW)
    assert admin_client.get("/app/").status_code == 200
    row = AuditLog.objects.get(action=AuditLog.Action.PASSWORD_CHANGE)
    assert row.user == company_admin and row.target == f"user:{company_admin.pk}"


def test_a_wrong_current_password_changes_nothing(admin_client, company_admin):
    r = admin_client.post("/app/account/password", {"old_password": "nope", "new_password1": NEW, "new_password2": NEW})
    assert r.status_code == 200 and "old_password" in r.context["form"].errors
    company_admin.refresh_from_db()
    assert company_admin.check_password(PASSWORD)


def test_a_super_admin_without_a_company_can_change_their_password(super_client):
    assert super_client.get("/app/account/password").status_code == 200


def test_the_sign_in_page_links_to_forgot_password(client):
    assert 'href="/app/password/forgot"' in client.get("/app/login").content.decode()


def test_a_known_email_gets_a_link(client, company_admin):
    r = client.post(FORGOT, {"email": "  ADMIN@este.test "})
    assert r.status_code == 302 and r.url == SENT
    (message,) = mail.outbox
    assert message.to == ["admin@este.test"] and "/app/password/reset/" in message.body
    row = AuditLog.objects.get(action=AuditLog.Action.PASSWORD_RESET_REQUEST)
    assert row.target == f"user:{company_admin.pk}" and row.user is None
    assert row.company == company_admin.company and row.extra == {"sent": True}


def test_an_unknown_email_looks_exactly_the_same(client, company_admin):
    known = client.post(FORGOT, {"email": "admin@este.test"})
    unknown = client.post(FORGOT, {"email": "nobody@este.test"})
    assert (known.status_code, known.url) == (unknown.status_code, unknown.url) == (302, SENT)
    assert len(mail.outbox) == 1
    assert b"nobody" not in client.get(SENT).content


def test_forgot_password_is_limited_per_ip(client, company_admin):
    for _ in range(5):
        assert client.post(FORGOT, {"email": "someone@else.test"}).status_code == 302
    r = client.post(FORGOT, {"email": "admin@este.test"})
    assert r.status_code == 429 and "Try again in an hour" in r.content.decode()
    assert mail.outbox == []
    assert Client(REMOTE_ADDR="198.51.100.9").post(FORGOT, {"email": "admin@este.test"}).status_code == 302
    assert len(mail.outbox) == 1


def test_forgot_password_is_limited_per_email(company_admin):
    for i in range(6):
        r = Client(REMOTE_ADDR=f"198.51.100.{i + 1}").post(FORGOT, {"email": "admin@este.test"})
        assert r.status_code == 302 and r.url == SENT
    assert len(mail.outbox) == 5


def test_inactive_users_get_no_link(client, company_admin):
    company_admin.is_active = False
    company_admin.save()
    assert client.post(FORGOT, {"email": "admin@este.test"}).url == SENT
    assert mail.outbox == []


def test_the_link_sets_a_new_password_and_is_audited(client, company_admin, settings):
    client.post(FORGOT, {"email": "admin@este.test"})
    r = client.get(emailed_path(mail.outbox[0], settings))
    assert r.status_code == 302 and r.url.endswith("/set-password")
    set_url = r.url
    r = client.get(set_url)
    assert r.status_code == 200 and r.context["validlink"]
    r = client.post(set_url, {"new_password1": NEW, "new_password2": NEW})
    assert r.status_code == 302 and r.url == "/app/login"
    company_admin.refresh_from_db()
    assert company_admin.check_password(NEW)
    row = AuditLog.objects.get(action=AuditLog.Action.PASSWORD_SET)
    assert row.user == company_admin and row.company == company_admin.company
    assert "Your password is set" in client.get("/app/login").content.decode()


def test_a_link_works_only_once(client, company_admin, settings):
    path = password_link(company_admin).removeprefix(settings.ARGUS_PUBLIC_BASE_URL)
    set_url = client.get(path).url
    client.post(set_url, {"new_password1": NEW, "new_password2": NEW})
    r = Client().get(path)
    assert r.status_code == 200 and r.context["validlink"] is False
    assert "This link has expired" in r.content.decode()


def test_an_expired_link_is_refused(client, company_admin, settings, monkeypatch):
    monkeypatch.setattr(PasswordResetTokenGenerator, "_now", lambda self: datetime.now() - timedelta(days=4))
    path = password_link(company_admin).removeprefix(settings.ARGUS_PUBLIC_BASE_URL)
    monkeypatch.undo()
    assert client.get(path).context["validlink"] is False
```

- [ ] **Step 2: Add the isolation entries**

In `server/dashboard/tests/test_isolation.py`:

Directly above `}  # end ACCOUNT_URLS`, add:

```python
    "dashboard:account_password",
    "dashboard:password_forgot",
    "dashboard:password_forgot_sent",
    "dashboard:password_reset_confirm",
```

Replace `ANONYMOUS_PAGES = ["dashboard:switch_company"]  # end ANONYMOUS_PAGES` with:

```python
ANONYMOUS_PAGES = ["dashboard:switch_company", "dashboard:account_password"]  # end ANONYMOUS_PAGES
```

- [ ] **Step 3: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_passwords.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'dashboard.services.passwords'`.

- [ ] **Step 4: Set the link lifetime**

In `server/argus/settings.py`, directly after the closing `]` of `AUTH_PASSWORD_VALIDATORS`, add:

```python
# Invitation and "forgot password" links (Django's PasswordResetTokenGenerator) work for 3 days.
PASSWORD_RESET_TIMEOUT = 3 * 24 * 3600
```

- [ ] **Step 5: Write the services**

`server/dashboard/services/passwords.py`:

```python
"""Links that let someone set their password: invitations and "forgot your password?".

Both use Django's default_token_generator. A link stops working after PASSWORD_RESET_TIMEOUT, once the password
is set, and after the user next signs in. Links use ARGUS_PUBLIC_BASE_URL, never the request's Host header.
"""
import hashlib
import logging
from smtplib import SMTPException

from django import forms
from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.utils.translation import gettext_lazy as _

log = logging.getLogger(__name__)
TEMPLATES = {"invite": "dashboard/emails/invite", "reset": "dashboard/emails/password_reset"}


def password_link(user):
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    return settings.ARGUS_PUBLIC_BASE_URL + reverse("dashboard:password_reset_confirm", args=[uid, token])


def send_password_email(user, kind, invited_by=None):
    """Email `user` a link to set a password ("invite" or "reset"). Returns False, and logs, when the mail
    server refused it."""
    context = {
        "user": user,
        "email": user.email,
        "company": user.company,
        "invited_by": invited_by,
        "link": password_link(user),
        "days": settings.PASSWORD_RESET_TIMEOUT // 86400,
    }
    base = TEMPLATES[kind]
    subject = " ".join(render_to_string(f"{base}_subject.txt", context).split())
    body = render_to_string(f"{base}.txt", context)
    try:
        send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [user.email])
    except (SMTPException, OSError):
        log.exception("password email failed user=%s kind=%s", user.pk, kind)
        return False
    return True


def email_key(email):
    """The throttle key for an address (hashed, so addresses never sit in the cache)."""
    return hashlib.sha256(email.encode()).hexdigest()


class ForgotPasswordForm(forms.Form):
    email = forms.EmailField(label=_("Email"), max_length=254)
```

`server/dashboard/services/throttle.py`:

```python
"""A fixed-window attempt counter in the cache, for forms django-axes does not cover."""
from django.core.cache import cache

PREFIX = "argus:throttle:"


def allow(key, limit, window):
    """Count one attempt for `key`. True while it is at most the `limit`-th attempt in the current window of
    `window` seconds; the window starts at the first attempt."""
    full = PREFIX + key
    cache.add(full, 0, window)
    try:
        count = cache.incr(full)
    except ValueError:  # the key expired between add() and incr()
        cache.set(full, 1, window)
        count = 1
    return count <= limit
```

- [ ] **Step 6: Write the views** (`server/dashboard/views/account.py`)

```python
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth.views import PasswordResetConfirmView
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods

from accounts.models import User
from accounts.usernames import canonical_email
from audit.ip import client_ip
from audit.log import audit
from audit.models import AuditLog
from dashboard.access import no_company, public
from dashboard.services.passwords import ForgotPasswordForm, email_key, send_password_email
from dashboard.services.throttle import allow

FORGOT_LIMIT = 5
FORGOT_WINDOW = 3600


@no_company
@require_http_methods(["GET", "POST"])
def password_change(request):
    """Anyone signed in changes their own password. Works for a super admin with no company chosen."""
    form = PasswordChangeForm(request.user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        update_session_auth_hash(request, user)  # keeps this session (and its second factor) signed in
        audit(request, AuditLog.Action.PASSWORD_CHANGE, target=f"user:{user.pk}")
        messages.success(request, _("Your password is changed."))
        return redirect("dashboard:account_password")
    return render(request, "dashboard/account/password.html", {"nav": "account", "form": form})


@public
@require_http_methods(["GET", "POST"])
def password_forgot(request):
    """Always ends on the same "check your email" page, whether or not the address has an account."""
    form = ForgotPasswordForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if not allow(f"pwforgot:ip:{client_ip(request)}", FORGOT_LIMIT, FORGOT_WINDOW):
            return render(request, "dashboard/auth/password_throttled.html", status=429)
        email = canonical_email(form.cleaned_data["email"])
        if allow(f"pwforgot:email:{email_key(email)}", FORGOT_LIMIT, FORGOT_WINDOW):
            user = User.objects.filter(email__iexact=email, is_active=True).select_related("company").first()
            if user is not None:
                sent = send_password_email(user, "reset")
                audit(
                    request, AuditLog.Action.PASSWORD_RESET_REQUEST, target=f"user:{user.pk}", company=user.company,
                    sent=sent,
                )
        return redirect("dashboard:password_forgot_sent")
    return render(request, "dashboard/auth/password_forgot.html", {"form": form})


@public
@require_GET
def password_forgot_sent(request):
    return render(request, "dashboard/auth/password_forgot_sent.html")


class ArgusPasswordResetConfirmView(PasswordResetConfirmView):
    """The page an invitation or a reset link opens. Django checks the token and the new password."""

    template_name = "dashboard/auth/password_set.html"
    success_url = reverse_lazy("dashboard:login")
    post_reset_login = False

    def form_valid(self, form):
        response = super().form_valid(form)
        user = form.user
        audit(self.request, AuditLog.Action.PASSWORD_SET, target=f"user:{user.pk}", actor=user)
        messages.success(self.request, _("Your password is set. Sign in with it now."))
        return response


password_reset_confirm = public(ArgusPasswordResetConfirmView.as_view())
```

- [ ] **Step 7: Add the URLs**

In `server/dashboard/urls.py`, add `account,` as the first name in the `from dashboard.views import (…)` block. Then directly after the line `    path("logout", auth.logout_view, name="logout"),` add:

```python
    path("password/forgot", account.password_forgot, name="password_forgot"),
    path("password/forgot/sent", account.password_forgot_sent, name="password_forgot_sent"),
    path("password/reset/<uidb64>/<token>", account.password_reset_confirm, name="password_reset_confirm"),
    path("account/password", account.password_change, name="account_password"),
```

- [ ] **Step 8: Write the page templates**

`server/dashboard/templates/dashboard/account/password.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "Change password" %} · Argus{% endblock %}
{% block content %}
<div class="page-head"><h1>{% translate "Change password" %}</h1></div>
<form class="card section settings-form" method="post" novalidate>
  {% csrf_token %}
  {% include "dashboard/partials/form_fields.html" %}
  <div class="form-actions"><button class="btn btn-primary" type="submit">{% translate "Change password" %}</button></div>
</form>
{% endblock %}
```

`server/dashboard/templates/dashboard/auth/password_forgot.html`:

```django
{% extends "dashboard/auth/base_auth.html" %}
{% load i18n %}
{% block title %}{% translate "Forgot your password?" %} · Argus{% endblock %}
{% block card %}
<h1>{% translate "Forgot your password?" %}</h1>
<p class="muted">{% translate "Enter your email address. If it belongs to an Argus account, we email a link to set a new password." %}</p>
<form method="post" novalidate>
  {% csrf_token %}
  <div class="field">
    <label for="id_email">{% translate "Email" %}</label>
    <input type="email" name="email" id="id_email" value="{{ form.email.value|default:'' }}"
           autocomplete="username" autocapitalize="none" spellcheck="false" required autofocus>
    {% if form.email.errors %}<ul class="errors">{% for error in form.email.errors %}<li>{{ error }}</li>{% endfor %}</ul>{% endif %}
  </div>
  <button class="btn btn-primary btn-block" type="submit">{% translate "Email me a link" %}</button>
</form>
<p class="auth-links"><a href="{% url 'dashboard:login' %}">‹ {% translate "Back to sign in" %}</a></p>
{% endblock %}
```

`server/dashboard/templates/dashboard/auth/password_forgot_sent.html`:

```django
{% extends "dashboard/auth/base_auth.html" %}
{% load i18n %}
{% block title %}{% translate "Check your email" %} · Argus{% endblock %}
{% block card %}
<h1>{% translate "Check your email" %}</h1>
<p>{% translate "If that address has an Argus account, a link to set a new password is on its way. It works once, for 3 days." %}</p>
<p class="muted">{% translate "Nothing arrived? Look in the spam folder, or ask your company admin." %}</p>
<a class="btn btn-block" href="{% url 'dashboard:login' %}">{% translate "Back to sign in" %}</a>
{% endblock %}
```

`server/dashboard/templates/dashboard/auth/password_throttled.html`:

```django
{% extends "dashboard/auth/base_auth.html" %}
{% load i18n %}
{% block title %}{% translate "Too many requests" %} · Argus{% endblock %}
{% block card %}
<h1>{% translate "Too many requests" %}</h1>
<p>{% translate "Too many password links were asked for from this network. Try again in an hour." %}</p>
<a class="btn btn-block" href="{% url 'dashboard:login' %}">{% translate "Back to sign in" %}</a>
{% endblock %}
```

`server/dashboard/templates/dashboard/auth/password_set.html`:

```django
{% extends "dashboard/auth/base_auth.html" %}
{% load i18n %}
{% block title %}{% translate "Set your password" %} · Argus{% endblock %}
{% block card %}
{% if validlink %}
<h1>{% translate "Set your password" %}</h1>
<form method="post" novalidate>
  {% csrf_token %}
  <input type="email" name="username" value="{{ form.user.email }}" autocomplete="username" hidden>
  {% if form.non_field_errors %}<ul class="errors" role="alert">{% for error in form.non_field_errors %}<li>{{ error }}</li>{% endfor %}</ul>{% endif %}
  <div class="field">
    <label for="id_new_password1">{% translate "New password" %}</label>
    <input type="password" name="new_password1" id="id_new_password1" autocomplete="new-password" required autofocus>
    <span class="muted help">{% translate "At least 10 characters. Common passwords are refused." %}</span>
    {% if form.new_password1.errors %}<ul class="errors">{% for error in form.new_password1.errors %}<li>{{ error }}</li>{% endfor %}</ul>{% endif %}
  </div>
  <div class="field">
    <label for="id_new_password2">{% translate "Type it again" %}</label>
    <input type="password" name="new_password2" id="id_new_password2" autocomplete="new-password" required>
    {% if form.new_password2.errors %}<ul class="errors">{% for error in form.new_password2.errors %}<li>{{ error }}</li>{% endfor %}</ul>{% endif %}
  </div>
  <button class="btn btn-primary btn-block" type="submit">{% translate "Set password" %}</button>
</form>
{% else %}
<h1>{% translate "This link has expired" %}</h1>
<p>{% translate "A link works once, for 3 days. Ask for a new one." %}</p>
<a class="btn btn-primary btn-block" href="{% url 'dashboard:password_forgot' %}">{% translate "Email me a new link" %}</a>
{% endif %}
{% endblock %}
```

The hidden `username` input lets password managers save the new password under the right account. `SetPasswordForm` ignores it.

- [ ] **Step 9: Write the email templates**

`server/dashboard/templates/dashboard/emails/invite_subject.txt`:

```django
{% load i18n %}{% autoescape off %}{% if company %}{% blocktranslate with company=company.name %}Your Argus account for {{ company }}{% endblocktranslate %}{% else %}{% translate "Your Argus account" %}{% endif %}{% endautoescape %}
```

`server/dashboard/templates/dashboard/emails/invite.txt`:

```django
{% load i18n %}{% autoescape off %}{% translate "Hello," %}

{% if company %}{% blocktranslate with company=company.name %}You have been invited to Argus, the monitoring dashboard for {{ company }}.{% endblocktranslate %}{% else %}{% translate "You have been invited to Argus." %}{% endif %}
{% if invited_by %}{% blocktranslate with who=invited_by.email %}The invitation is from {{ who }}.{% endblocktranslate %}
{% endif %}
{% translate "Set your password here:" %}
{{ link }}

{% blocktranslate %}The link works once, for {{ days }} days. You sign in with this email address: {{ email }}.{% endblocktranslate %}
{% translate "If the link has expired, use “Forgot your password?” on the sign-in page." %}
{% endautoescape %}
```

`server/dashboard/templates/dashboard/emails/password_reset_subject.txt`:

```django
{% load i18n %}{% translate "Set a new Argus password" %}
```

`server/dashboard/templates/dashboard/emails/password_reset.txt`:

```django
{% load i18n %}{% autoescape off %}{% blocktranslate %}Someone, probably you, asked for a new password for the Argus account {{ email }}.{% endblocktranslate %}

{% translate "Set it here:" %}
{{ link }}

{% blocktranslate %}The link works once, for {{ days }} days. If you did not ask for it, ignore this email: your password stays the same.{% endblocktranslate %}
{% endautoescape %}
```

- [ ] **Step 10: Messages on the sign-in pages, the forgot link, the account link**

In `server/dashboard/templates/dashboard/auth/base_auth.html`, replace:

```django
    {% block card %}{% endblock %}
```

with:

```django
    {% if messages %}
    <ul class="messages" role="status">
      {% for message in messages %}<li{% if message.tags %} class="{{ message.tags }}"{% endif %}>{{ message }}</li>{% endfor %}
    </ul>
    {% endif %}
    {% block card %}{% endblock %}
```

In `server/dashboard/templates/dashboard/auth/login.html`, replace:

```django
  <button class="btn btn-primary btn-block" type="submit">{% translate "Sign in" %}</button>
</form>
```

with:

```django
  <button class="btn btn-primary btn-block" type="submit">{% translate "Sign in" %}</button>
</form>
<p class="auth-links"><a href="{% url 'dashboard:password_forgot' %}">{% translate "Forgot your password?" %}</a></p>
```

In `server/dashboard/templates/dashboard/app.html`, directly above the line `      {% if not request.user.otp_enabled %}`, add:

```django
      <a href="{% url 'dashboard:account_password' %}"{% if nav == "account" %} aria-current="page"{% endif %}>{% translate "Change password" %}</a>
```

- [ ] **Step 11: Add the CSS**

Append to `server/dashboard/static/dashboard/argus.css`:

```css

/* Plan 4c. Links under the sign-in forms (forgot password, back to sign in): full tap targets. */
.auth-links { margin: 0.75rem 0 0; text-align: center; }
.auth-links a { display: inline-flex; align-items: center; min-height: var(--tap); }
.auth-card .messages { margin-top: 0.5rem; }
```

- [ ] **Step 12: Run the tests**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_passwords.py dashboard/tests/test_auth.py dashboard/tests/test_isolation.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: no `F` or `E`. `test_passwords.py` has 15 tests.

- [ ] **Step 13: Run the full suite.** Expected: 938 passed (922 + 15 + 1 isolation).

- [ ] **Step 14: Commit**

```bash
git add server/argus/settings.py server/dashboard
git commit -m "feat(dashboard): change your password, rate-limited forgot-password with no enumeration, set-password links

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---
### Task 10: Users & roles services (invite, role change, deactivate, 2FA reset, guard rails)

**Files:**
- Create: `server/dashboard/services/users.py`
- Test: `server/dashboard/tests/test_users_service.py`

**Guard rails:**
- Nobody can demote, deactivate or reset the 2FA of their own account.
- A company always keeps at least one active company admin.
- The company's active admin rows are locked (`SELECT … FOR UPDATE`) while a change is checked, so two admins demoting each other at the same moment cannot both succeed.
- A super admin is never a member of the company, so a super admin working in the company does not count as one of its admins.

**Invites:**
- An invite creates the user with an unusable password (`create_user(email, None)`) and emails the set-password link from Task 9.
- If the mail server fails, the account still exists, and the person can use "Forgot your password?".

**2FA reset:** deletes every TOTP device and every static (backup-code) device of the user. The `dashboard.signals` receiver then sets `otp_enabled` to false. At their next request the user is no longer verified. An admin is sent to set up a new authenticator, and a manager simply continues without 2FA.

- [ ] **Step 1: Write the failing tests** (`server/dashboard/tests/test_users_service.py`)

```python
import re

import pytest
from django.core import mail
from django.core.exceptions import ValidationError
from django_otp.plugins.otp_static.models import StaticDevice, StaticToken
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.models import Role, User
from dashboard.services.twofactor import issue_backup_codes
from dashboard.services.users import Refused, change_user, invite_user, reset_two_factor, set_active
from dashboard.tests.helpers import login_as, make_staff

pytestmark = pytest.mark.django_db
NEW = "Shapla-river-boat-2026"


def test_an_invite_creates_a_user_without_a_password_and_emails_a_link(world, company_admin):
    user, emailed = invite_user(
        world.company, " Nasrin@Este.test ", Role.MANAGER, name="Nasrin", departments=[world.pharmacy],
        invited_by=company_admin,
    )
    assert emailed and user.email == "nasrin@este.test" and user.company == world.company and user.name == "Nasrin"
    assert user.role == Role.MANAGER and user.is_active and not user.has_usable_password()
    assert list(user.managed_departments.all()) == [world.pharmacy]
    (message,) = mail.outbox
    assert message.to == ["nasrin@este.test"] and message.subject == "Your Argus account for Este Medical"
    assert "/app/password/reset/" in message.body and "admin@este.test" in message.body and "3 days" in message.body


def test_the_invite_link_lets_the_user_set_a_password_and_sign_in(client, world, company_admin, settings):
    invite_user(world.company, "nasrin@este.test", Role.MANAGER, invited_by=company_admin)
    link = re.search(r"https?://\S+/app/password/reset/\S+", mail.outbox[0].body).group(0)
    set_url = client.get(link.removeprefix(settings.ARGUS_PUBLIC_BASE_URL)).url
    assert client.post(set_url, {"new_password1": NEW, "new_password2": NEW}).status_code == 302
    r = client.post("/app/login", {"username": "nasrin@este.test", "password": NEW})
    assert r.status_code == 302 and r.url == "/app/"


def test_an_email_already_in_use_is_refused_whatever_its_case(world, other_company):
    make_staff(other_company, email="taken@other.test")
    with pytest.raises(ValidationError) as exc:
        invite_user(world.company, "TAKEN@other.test", Role.MANAGER)
    assert "email" in exc.value.error_dict
    assert mail.outbox == []


def test_a_failed_email_still_creates_the_account(world, monkeypatch):
    def refuse(*args, **kwargs):
        raise ConnectionRefusedError

    monkeypatch.setattr("dashboard.services.passwords.send_mail", refuse)
    user, emailed = invite_user(world.company, "n@este.test", Role.COMPANY_ADMIN)
    assert not emailed and User.objects.filter(pk=user.pk, role=Role.COMPANY_ADMIN).exists()


def test_admins_have_no_departments_and_managers_keep_theirs(world, company_admin):
    member = make_staff(world.company, departments=[world.sales])
    change_user(company_admin, member, Role.MANAGER, "Mina", [world.pharmacy])
    member.refresh_from_db()
    assert member.name == "Mina" and list(member.managed_departments.all()) == [world.pharmacy]
    change_user(company_admin, member, Role.COMPANY_ADMIN, "Mina", [world.pharmacy])
    member.refresh_from_db()
    assert member.role == Role.COMPANY_ADMIN and not member.managed_departments.exists()


def test_you_cannot_demote_yourself(world, company_admin):
    make_staff(world.company, Role.COMPANY_ADMIN)  # another admin exists, so only the self rule applies
    with pytest.raises(Refused, match="your own admin role"):
        change_user(company_admin, company_admin, Role.MANAGER, "", [])
    company_admin.refresh_from_db()
    assert company_admin.role == Role.COMPANY_ADMIN


def test_the_last_active_admin_cannot_be_demoted(world, company_admin, super_admin):
    with pytest.raises(Refused, match="last active admin"):
        change_user(super_admin, company_admin, Role.MANAGER, "", [])
    company_admin.refresh_from_db()
    assert company_admin.role == Role.COMPANY_ADMIN


def test_an_admin_can_be_demoted_while_another_remains(world, company_admin):
    other = make_staff(world.company, Role.COMPANY_ADMIN)
    change_user(company_admin, other, Role.MANAGER, "", [])
    other.refresh_from_db()
    assert other.role == Role.MANAGER


def test_you_cannot_deactivate_yourself(world, company_admin):
    make_staff(world.company, Role.COMPANY_ADMIN)
    with pytest.raises(Refused, match="deactivate yourself"):
        set_active(company_admin, company_admin, False)


def test_the_last_active_admin_cannot_be_deactivated(world, company_admin, super_admin):
    with pytest.raises(Refused, match="last active admin"):
        set_active(super_admin, company_admin, False)
    company_admin.refresh_from_db()
    assert company_admin.is_active


def test_inactive_admins_do_not_count_until_reactivated(world, company_admin, super_admin):
    other = make_staff(world.company, Role.COMPANY_ADMIN)
    other.is_active = False
    other.save()
    with pytest.raises(Refused):
        set_active(super_admin, company_admin, False)
    set_active(super_admin, other, True)
    set_active(super_admin, company_admin, False)
    company_admin.refresh_from_db()
    assert not company_admin.is_active


def test_reset_two_factor_removes_authenticators_and_backup_codes(world, company_admin):
    member = make_staff(world.company, Role.COMPANY_ADMIN)
    TOTPDevice.objects.create(user=member, name="Phone", confirmed=True)
    TOTPDevice.objects.create(user=member, name="Pending", confirmed=False)
    issue_backup_codes(member)
    member.refresh_from_db()
    assert member.otp_enabled
    assert reset_two_factor(company_admin, member) == {"totp": 2, "static": 1}
    member.refresh_from_db()
    assert not TOTPDevice.objects.filter(user=member).exists()
    assert not StaticDevice.objects.filter(user=member).exists()
    assert not StaticToken.objects.filter(device__user=member).exists()
    assert not member.otp_enabled


def test_you_cannot_reset_your_own_two_factor(world, company_admin):
    with pytest.raises(Refused):
        reset_two_factor(company_admin, company_admin)


def test_a_deactivated_user_is_signed_out(client, world, super_admin):
    member = make_staff(world.company)
    login_as(client, member)
    assert client.get("/app/").status_code == 200
    set_active(super_admin, member, False)
    r = client.get("/app/")
    assert r.status_code == 302 and r.url.startswith("/app/login")
```

- [ ] **Step 2: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_users_service.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'dashboard.services.users'`.

- [ ] **Step 3: Write the service** (`server/dashboard/services/users.py`)

```python
"""Dashboard users of one company: invites, role changes, deactivation and two-factor resets.

Guard rails: nobody changes their own role, active state or second factor here, and a company always keeps
at least one active company admin. The company's active admin rows are locked while a change is checked.
"""
from django import forms
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django_otp.plugins.otp_static.models import StaticDevice
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.models import Role, User
from accounts.usernames import canonical_email
from companies.models import Department
from dashboard.services.passwords import send_password_email

COMPANY_ROLES = (Role.COMPANY_ADMIN, Role.MANAGER)
ROLE_CHOICES = [(Role.COMPANY_ADMIN, gettext_lazy("Company admin")), (Role.MANAGER, gettext_lazy("Manager"))]


class Refused(Exception):
    """A change the guard rails do not allow. str(exc) is the message for the person who tried."""


def _email_taken():
    return ValidationError({"email": _("This email address already has an Argus account.")})


def invite_user(company, email, role, name="", departments=(), invited_by=None):
    """Create a company user with no usable password and email them a link to set one.

    Returns (user, emailed). A failed email leaves the account in place ("Forgot your password?" works too).
    Emails are unique across all companies, ignoring case.
    """
    if role not in COMPANY_ROLES:
        raise ValueError(f"role must be one of {COMPANY_ROLES}")
    email = canonical_email(email)
    if User.objects.filter(email__iexact=email).exists():
        raise _email_taken()
    try:
        with transaction.atomic():
            user = User.objects.create_user(email, None, role=role, company=company, name=name.strip())
            user.managed_departments.set(departments if role == Role.MANAGER else [])
    except IntegrityError:  # the same address invited a moment ago
        raise _email_taken()
    return user, send_password_email(user, "invite", invited_by=invited_by)


def _lock_active_admins(company):
    """Lock and return the pks of the company's active company admins."""
    return set(
        User.objects.select_for_update()
        .filter(company=company, role=Role.COMPANY_ADMIN, is_active=True)
        .values_list("pk", flat=True)
    )


def _keep_an_admin(user, admins):
    if admins == {user.pk}:
        raise Refused(_("This is the company's last active admin. Make someone else an admin first."))


def change_user(actor, user, role, name, departments=()):
    """Set `user`'s name, role and (for managers) departments. Admins see every department, so theirs are cleared."""
    if role not in COMPANY_ROLES:
        raise ValueError(f"role must be one of {COMPANY_ROLES}")
    with transaction.atomic():
        admins = _lock_active_admins(user.company)
        user.refresh_from_db(fields=["role", "is_active"])
        if user.role == Role.COMPANY_ADMIN and role != Role.COMPANY_ADMIN:
            if user.pk == actor.pk:
                raise Refused(_("You cannot remove your own admin role. Ask another admin."))
            _keep_an_admin(user, admins)
        user.name = name.strip()
        user.role = role
        user.save(update_fields=["name", "role"])
        user.managed_departments.set(departments if role == Role.MANAGER else [])
    return user


def set_active(actor, user, active):
    """Deactivate or reactivate `user`. A deactivated user's sessions stop working at once (Django's auth
    backend refuses inactive users)."""
    with transaction.atomic():
        admins = _lock_active_admins(user.company)
        user.refresh_from_db(fields=["role", "is_active"])
        if not active:
            if user.pk == actor.pk:
                raise Refused(_("You cannot deactivate yourself."))
            _keep_an_admin(user, admins)
        user.is_active = active
        user.save(update_fields=["is_active"])
    return user


def reset_two_factor(actor, user):
    """Delete every TOTP and static (backup-code) device of `user`. Returns how many of each went."""
    if user.pk == actor.pk:
        raise Refused(_("You cannot reset your own two-factor sign-in here. Ask another admin."))
    with transaction.atomic():
        totp = TOTPDevice.objects.filter(user=user)
        static = StaticDevice.objects.filter(user=user)
        counts = {"totp": totp.count(), "static": static.count()}
        totp.delete()
        static.delete()
    return counts


class UserForm(forms.Form):
    name = forms.CharField(label=gettext_lazy("Name"), max_length=200, required=False)
    role = forms.ChoiceField(label=gettext_lazy("Role"), choices=ROLE_CHOICES, initial=Role.MANAGER)
    departments = forms.ModelMultipleChoiceField(
        label=gettext_lazy("Departments"), queryset=Department.objects.none(), required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=gettext_lazy("Managers see only employees in these departments. Admins see everyone."),
    )

    def __init__(self, company, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["departments"].queryset = Department.objects.filter(company=company).order_by("name")


class InviteForm(UserForm):
    email = forms.EmailField(label=gettext_lazy("Email"), max_length=254)
    field_order = ["email", "name", "role", "departments"]
```

- [ ] **Step 4: Run the tests**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_users_service.py dashboard/tests/test_twofactor.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: no `F` or `E`. `test_users_service.py` has 14 tests.

- [ ] **Step 5: Run the full suite.** Expected: 952 passed.

- [ ] **Step 6: Commit**

```bash
git add server/dashboard/services/users.py server/dashboard/tests/test_users_service.py
git commit -m "feat(dashboard): user services: invite by email link, role and department changes, deactivation, 2FA reset, last-admin guard rails

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---
### Task 11: Users & roles pages

**Files:**
- Create: `server/dashboard/views/settings_users.py`
- Modify: `server/dashboard/views/settings_index.py`, `server/dashboard/urls.py`
- Create: `server/dashboard/templates/dashboard/settings/users.html`, `user_invite.html`, `user_form.html`
- Modify: `server/dashboard/tests/test_isolation.py`
- Test: `server/dashboard/tests/test_settings_users.py`

- [ ] **Step 1: Write the failing tests** (`server/dashboard/tests/test_settings_users.py`)

```python
import pytest
from django.core import mail
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.models import Role, User
from audit.models import AuditLog
from dashboard.scoping import SESSION_COMPANY_KEY
from dashboard.tests.helpers import add_department, make_staff

pytestmark = pytest.mark.django_db
USERS = "/app/settings/users"


def rows(action):
    return list(AuditLog.objects.filter(action=action).order_by("pk"))


def test_the_users_page_lists_only_this_companys_users(admin_client, world, other_company):
    make_staff(world.company, email="mina@este.test", departments=[world.pharmacy])
    make_staff(other_company, email="foreign@other.test")
    html = admin_client.get(USERS).content.decode()
    assert "mina@este.test" in html and "admin@este.test" in html and "foreign@other.test" not in html
    assert "Pharmacy" in html and "Invite pending" not in html


def test_inviting_sends_the_email_and_is_audited(admin_client, world, company_admin):
    data = {"email": "Nasrin@este.test", "name": "Nasrin", "role": Role.MANAGER, "departments": [world.sales.pk]}
    html = admin_client.post(f"{USERS}/invite", data, follow=True).content.decode()
    assert "Invitation sent to nasrin@este.test" in html and "Invite pending" in html
    nasrin = User.objects.get(email="nasrin@este.test")
    assert len(mail.outbox) == 1
    (row,) = rows(AuditLog.Action.USER_INVITE)
    assert row.user == company_admin and row.company == world.company and row.target == f"user:{nasrin.pk}"
    assert row.extra == {"email": "nasrin@este.test", "role": "manager", "departments": [world.sales.pk], "emailed": True}


def test_inviting_a_used_email_shows_the_error(admin_client, world):
    r = admin_client.post(f"{USERS}/invite", {"email": "ADMIN@este.test", "role": Role.MANAGER})
    assert r.status_code == 200 and "already has an Argus account" in r.content.decode()
    assert mail.outbox == [] and not rows(AuditLog.Action.USER_INVITE)


def test_changing_a_role_and_departments_is_audited(admin_client, world):
    mina = make_staff(world.company, email="mina@este.test", departments=[world.pharmacy])
    data = {"name": "Mina", "role": Role.MANAGER, "departments": [world.pharmacy.pk, world.sales.pk]}
    assert admin_client.post(f"{USERS}/{mina.pk}", data).status_code == 302
    assert set(mina.managed_departments.all()) == {world.pharmacy, world.sales}
    (row,) = rows(AuditLog.Action.USER_CHANGE)
    assert row.extra == {
        "op": "update",
        "before": {"name": "", "role": "manager", "departments": [world.pharmacy.pk]},
        "name": "Mina",
        "role": "manager",
        "departments": sorted([world.pharmacy.pk, world.sales.pk]),
    }


def test_demoting_yourself_shows_why_not(admin_client, world, company_admin):
    make_staff(world.company, Role.COMPANY_ADMIN)
    r = admin_client.post(f"{USERS}/{company_admin.pk}", {"name": "", "role": Role.MANAGER})
    assert r.status_code == 200 and "cannot remove your own admin role" in r.content.decode()
    company_admin.refresh_from_db()
    assert company_admin.role == Role.COMPANY_ADMIN and not rows(AuditLog.Action.USER_CHANGE)


def test_deactivating_and_reactivating_are_audited(admin_client, world):
    mina = make_staff(world.company, email="mina@este.test")
    assert admin_client.post(f"{USERS}/{mina.pk}/active", {"active": "0"}).status_code == 302
    mina.refresh_from_db()
    assert not mina.is_active
    admin_client.post(f"{USERS}/{mina.pk}/active", {"active": "1"})
    mina.refresh_from_db()
    assert mina.is_active
    assert [r.extra for r in rows(AuditLog.Action.USER_CHANGE)] == [
        {"op": "deactivate", "email": "mina@este.test"}, {"op": "reactivate", "email": "mina@este.test"},
    ]


def test_a_super_admin_cannot_deactivate_the_last_admin(super_client, world, company_admin):
    session = super_client.session
    session[SESSION_COMPANY_KEY] = world.company.pk
    session.save()
    r = super_client.post(f"{USERS}/{company_admin.pk}/active", {"active": "0"}, follow=True)
    assert "last active admin" in r.content.decode()
    company_admin.refresh_from_db()
    assert company_admin.is_active and not rows(AuditLog.Action.USER_CHANGE)


def test_resetting_two_factor_is_audited(admin_client, world, company_admin):
    other = make_staff(world.company, Role.COMPANY_ADMIN, email="other@este.test")
    TOTPDevice.objects.create(user=other, name="Phone", confirmed=True)
    r = admin_client.post(f"{USERS}/{other.pk}/reset-2fa", follow=True)
    assert "Two-factor sign-in reset" in r.content.decode()
    assert not TOTPDevice.objects.filter(user=other).exists()
    (row,) = rows(AuditLog.Action.OTP_RESET)
    assert row.target == f"user:{other.pk}" and row.extra == {"email": "other@este.test", "totp": 1, "static": 0}
    r = admin_client.post(f"{USERS}/{company_admin.pk}/reset-2fa", follow=True)
    assert "cannot reset your own" in r.content.decode()
    assert TOTPDevice.objects.filter(user=company_admin).exists()


def test_only_this_companys_departments_are_offered(admin_client, world, other_company):
    foreign = add_department(other_company, "Foreign dept")
    mina = make_staff(world.company)
    html = admin_client.get(f"{USERS}/{mina.pk}").content.decode()
    assert "Pharmacy" in html and "Foreign dept" not in html
    r = admin_client.post(f"{USERS}/{mina.pk}", {"role": Role.MANAGER, "departments": [foreign.pk]})
    assert r.status_code == 200 and "departments" in r.context["form"].errors
```

- [ ] **Step 2: Add the isolation entries**

In `server/dashboard/tests/test_isolation.py`, directly above `}  # end ADMIN_URLS`, add:

```python
    "dashboard:settings_users": ("get", admin_url("dashboard:settings_users"), 200, False),
    "dashboard:settings_user_invite": ("get", admin_url("dashboard:settings_user_invite"), 200, False),
    "dashboard:settings_user_edit": ("get", admin_object_url("dashboard:settings_user_edit", make_staff), 200, True),
    "dashboard:settings_user_active": ("post", admin_object_url("dashboard:settings_user_active", make_staff), 302, True),
    "dashboard:settings_user_reset_2fa": (
        "post", admin_object_url("dashboard:settings_user_reset_2fa", make_staff), 302, True,
    ),
```

- [ ] **Step 3: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_settings_users.py`
Expected: FAIL (404 on `/app/settings/users`).

- [ ] **Step 4: Write the views** (`server/dashboard/views/settings_users.py`)

```python
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from accounts.models import User
from audit.log import audit
from audit.models import AuditLog
from dashboard.access import company_admin_only
from dashboard.scoping import get_scoped_or_404, scoped
from dashboard.services.users import (
    InviteForm,
    Refused,
    UserForm,
    change_user,
    invite_user,
    reset_two_factor,
    set_active,
)


def _department_ids(member):
    return sorted(member.managed_departments.values_list("pk", flat=True))


def _member(request, pk):
    """A user of the company being worked in (scope_for_user limits User by company like any tenant row)."""
    return get_scoped_or_404(User.objects.all(), request, pk=pk)


@company_admin_only
@require_GET
def user_list(request):
    members = scoped(User.objects.prefetch_related("managed_departments"), request).order_by("-is_active", "email")
    return render(request, "dashboard/settings/users.html", {"nav": "settings", "members": members})


@company_admin_only
@require_http_methods(["GET", "POST"])
def user_invite(request):
    form = InviteForm(request.company, request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            member, emailed = invite_user(
                request.company, data["email"], data["role"], data["name"], data["departments"], invited_by=request.user
            )
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            audit(
                request, AuditLog.Action.USER_INVITE, target=f"user:{member.pk}", email=member.email, role=member.role,
                departments=_department_ids(member), emailed=emailed,
            )
            if emailed:
                messages.success(request, _("Invitation sent to %(email)s.") % {"email": member.email})
            else:
                messages.warning(
                    request,
                    _("%(email)s is added, but the invitation email could not be sent. They can use “Forgot your password?” on the sign-in page.")
                    % {"email": member.email},
                )
            return redirect("dashboard:settings_users")
    return render(request, "dashboard/settings/user_invite.html", {"nav": "settings", "form": form})


@company_admin_only
@require_http_methods(["GET", "POST"])
def user_edit(request, pk):
    member = _member(request, pk)
    initial = {"name": member.name, "role": member.role, "departments": member.managed_departments.all()}
    form = UserForm(request.company, request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        before = {"name": member.name, "role": member.role, "departments": _department_ids(member)}
        data = form.cleaned_data
        try:
            change_user(request.user, member, data["role"], data["name"], data["departments"])
        except Refused as exc:
            form.add_error(None, str(exc))
        else:
            audit(
                request, AuditLog.Action.USER_CHANGE, target=f"user:{member.pk}", op="update", before=before,
                name=member.name, role=member.role, departments=_department_ids(member),
            )
            messages.success(request, _("%(email)s saved.") % {"email": member.email})
            return redirect("dashboard:settings_users")
    context = {"nav": "settings", "form": form, "member": member, "is_self": member.pk == request.user.pk}
    return render(request, "dashboard/settings/user_form.html", context)


@company_admin_only
@require_POST
def user_active(request, pk):
    """`active=1` reactivates; anything else deactivates."""
    member = _member(request, pk)
    active = request.POST.get("active") == "1"
    try:
        set_active(request.user, member, active)
    except Refused as exc:
        messages.error(request, str(exc))
        return redirect("dashboard:settings_user_edit", pk=member.pk)
    audit(
        request, AuditLog.Action.USER_CHANGE, target=f"user:{member.pk}", op="reactivate" if active else "deactivate",
        email=member.email,
    )
    if active:
        messages.success(request, _("%(email)s can sign in again.") % {"email": member.email})
    else:
        messages.success(request, _("%(email)s is deactivated and signed out.") % {"email": member.email})
    return redirect("dashboard:settings_users")


@company_admin_only
@require_POST
def user_reset_2fa(request, pk):
    member = _member(request, pk)
    try:
        counts = reset_two_factor(request.user, member)
    except Refused as exc:
        messages.error(request, str(exc))
        return redirect("dashboard:settings_user_edit", pk=member.pk)
    audit(request, AuditLog.Action.OTP_RESET, target=f"user:{member.pk}", email=member.email, **counts)
    messages.success(
        request,
        _("Two-factor sign-in reset for %(email)s. Admins set it up again at their next sign-in.") % {"email": member.email},
    )
    return redirect("dashboard:settings_user_edit", pk=member.pk)
```

- [ ] **Step 5: URLs and the settings home**

In `server/dashboard/urls.py`, add `settings_users,` to the `from dashboard.views import (…)` block, directly after `settings_rules,`. Then directly after the line `    path("settings/departments/<int:pk>/delete", settings_people.department_delete, name="settings_department_delete"),` add:

```python
    path("settings/users", settings_users.user_list, name="settings_users"),
    path("settings/users/invite", settings_users.user_invite, name="settings_user_invite"),
    path("settings/users/<int:pk>", settings_users.user_edit, name="settings_user_edit"),
    path("settings/users/<int:pk>/active", settings_users.user_active, name="settings_user_active"),
    path("settings/users/<int:pk>/reset-2fa", settings_users.user_reset_2fa, name="settings_user_reset_2fa"),
```

In `server/dashboard/views/settings_index.py`, directly above `]  # end SECTIONS`, add:

```python
    ("dashboard:settings_users", _("Users and roles"), _("Who can use this dashboard, and what they see.")),
```

- [ ] **Step 6: Write the templates**

`server/dashboard/templates/dashboard/settings/users.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "Users and roles" %} · Argus{% endblock %}
{% block content %}
{% include "dashboard/settings/_back.html" %}
<div class="page-head">
  <h1>{% translate "Users and roles" %}</h1>
  <a class="btn btn-primary" href="{% url 'dashboard:settings_user_invite' %}">{% translate "Invite someone" %}</a>
</div>
<p class="muted">{% translate "Company admins see everything and change settings. Managers see only their departments' employees and cannot change settings." %}</p>
<table class="table stack">
  <thead>
    <tr>
      <th scope="col">{% translate "Email" %}</th>
      <th scope="col">{% translate "Name" %}</th>
      <th scope="col">{% translate "Role" %}</th>
      <th scope="col">{% translate "Departments" %}</th>
      <th scope="col">{% translate "Two-factor" %}</th>
      <th scope="col">{% translate "Status" %}</th>
    </tr>
  </thead>
  <tbody>
    {% for m in members %}
    <tr>
      <td data-label="{% translate 'Email' %}"><a class="cell-link" href="{% url 'dashboard:settings_user_edit' m.pk %}">{{ m.email }}</a>{% if m.pk == request.user.pk %} <span class="badge">{% translate "You" %}</span>{% endif %}</td>
      <td data-label="{% translate 'Name' %}">{{ m.name|default:"—" }}</td>
      <td data-label="{% translate 'Role' %}">{{ m.get_role_display }}</td>
      <td data-label="{% translate 'Departments' %}">{% if m.role == "manager" %}{% for d in m.managed_departments.all %}{{ d.name }}{% if not forloop.last %}, {% endif %}{% empty %}{% translate "None" %}{% endfor %}{% else %}{% translate "All" %}{% endif %}</td>
      <td data-label="{% translate 'Two-factor' %}">{% if m.otp_enabled %}{% translate "On" %}{% else %}{% translate "Off" %}{% endif %}</td>
      <td data-label="{% translate 'Status' %}">{% if not m.is_active %}<span class="badge">{% translate "Deactivated" %}</span>{% elif not m.has_usable_password %}<span class="badge">{% translate "Invite pending" %}</span>{% else %}{% translate "Active" %}{% endif %}</td>
    </tr>
    {% endfor %}
  </tbody>
</table>
{% endblock %}
```

`server/dashboard/templates/dashboard/settings/user_invite.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "Invite someone" %} · Argus{% endblock %}
{% block content %}
<p><a class="back" href="{% url 'dashboard:settings_users' %}">‹ {% translate "Users and roles" %}</a></p>
<div class="page-head"><h1>{% translate "Invite someone" %}</h1></div>
<p class="muted">{% translate "They get an email with a link to set their password. The link works once, for 3 days. Admins also set up two-factor sign-in when they first sign in." %}</p>
<form class="card section settings-form" method="post" novalidate>
  {% csrf_token %}
  {% include "dashboard/partials/form_fields.html" %}
  <div class="form-actions">
    <button class="btn btn-primary" type="submit">{% translate "Send invitation" %}</button>
    <a class="btn" href="{% url 'dashboard:settings_users' %}">{% translate "Cancel" %}</a>
  </div>
</form>
{% endblock %}
```

`server/dashboard/templates/dashboard/settings/user_form.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{{ member.email }} · Argus{% endblock %}
{% block content %}
<p><a class="back" href="{% url 'dashboard:settings_users' %}">‹ {% translate "Users and roles" %}</a></p>
<div class="page-head">
  <h1>{{ member.email }}</h1>
  {% if not member.is_active %}<span class="badge">{% translate "Deactivated" %}</span>{% endif %}
</div>
<div class="grid grid-2">
  <form class="card settings-form" method="post" novalidate>
    {% csrf_token %}
    <h2>{% translate "Role" %}</h2>
    {% include "dashboard/partials/form_fields.html" %}
    <div class="form-actions"><button class="btn btn-primary" type="submit">{% translate "Save" %}</button></div>
  </form>
  <div>
    <section class="card section" aria-labelledby="h-2fa">
      <h2 id="h-2fa">{% translate "Two-factor sign-in" %}</h2>
      <p>{% if member.otp_enabled %}{% translate "On." %}{% else %}{% translate "Off." %}{% endif %}</p>
      {% if not is_self %}
      <form method="post" action="{% url 'dashboard:settings_user_reset_2fa' member.pk %}" data-confirm="{% translate 'Reset two-factor sign-in? Their authenticator and backup codes stop working.' %}">
        {% csrf_token %}
        <button class="btn btn-danger" type="submit">{% translate "Reset two-factor sign-in" %}</button>
      </form>
      <p class="muted help">{% translate "For someone who lost their phone and their backup codes. Admins set up a new authenticator at their next sign-in." %}</p>
      {% endif %}
    </section>
    <section class="card section" aria-labelledby="h-access">
      <h2 id="h-access">{% translate "Access" %}</h2>
      {% if is_self %}
      <p class="muted">{% translate "You cannot deactivate yourself." %}</p>
      {% elif member.is_active %}
      <form method="post" action="{% url 'dashboard:settings_user_active' member.pk %}" data-confirm="{% translate 'Deactivate this user? They are signed out at once.' %}">
        {% csrf_token %}
        <input type="hidden" name="active" value="0">
        <button class="btn btn-danger" type="submit">{% translate "Deactivate" %}</button>
      </form>
      {% else %}
      <form method="post" action="{% url 'dashboard:settings_user_active' member.pk %}">
        {% csrf_token %}
        <input type="hidden" name="active" value="1">
        <button class="btn" type="submit">{% translate "Reactivate" %}</button>
      </form>
      {% endif %}
    </section>
  </div>
</div>
{% endblock %}
```

- [ ] **Step 7: Run the tests**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_settings_users.py dashboard/tests/test_isolation.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: no `F` or `E`. `test_settings_users.py` has 9 tests.

- [ ] **Step 8: Run the full suite.** Expected: 982 passed (952 + 9 + 21 isolation).

- [ ] **Step 9: Commit**

```bash
git add server/dashboard
git commit -m "feat(dashboard): users and roles pages: invite, role and departments, deactivate, reset 2FA

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---
### Task 12: Audit log viewer and its CSV

`AuditLog` is not a tenant model, so these admin-only views filter `company=request.company` themselves.

The export is audited too (`report_export`, target `report:audit`). It stops at the last row that existed before the export started, so its own audit row is never part of it.

Audit details can hold text typed by other users (search queries) or captured from a PC, so every CSV cell goes through `safe_cell`.

**Files:**
- Create: `server/dashboard/services/audit_log.py`
- Create: `server/dashboard/views/settings_audit.py`
- Modify: `server/dashboard/views/settings_index.py`, `server/dashboard/urls.py`
- Modify: `server/dashboard/templatetags/argus_tags.py`
- Create: `server/dashboard/templates/dashboard/settings/audit.html`
- Modify: `server/dashboard/static/dashboard/argus.css`
- Modify: `server/dashboard/tests/test_isolation.py`
- Test: `server/dashboard/tests/test_settings_audit.py`

- [ ] **Step 1: Write the failing tests** (`server/dashboard/tests/test_settings_audit.py`)

```python
from datetime import date, timedelta

import pytest
from django.utils import timezone

from audit.models import AuditLog
from dashboard.services.audit_log import parse_audit_filters
from dashboard.services.days import local_today
from dashboard.templatetags.argus_tags import json_text
from dashboard.tests.helpers import local, make_staff

pytestmark = pytest.mark.django_db
AUDIT = "/app/settings/audit"


def log(company, action=AuditLog.Action.SEARCH, user=None, at=None, target="t", **extra):
    return AuditLog.objects.create(
        company=company, user=user, action=action, target=target, at=at or timezone.now(), extra=extra
    )


def test_filters_from_the_query_string(company):
    now = local(date(2026, 11, 24), 12)
    params = {"action": "search", "user": "7", "from": "2026-11-20", "to": "2026-11-10"}
    f = parse_audit_filters(params, {7}, company, now=now)
    assert (f.action, f.user_id, f.start, f.end) == ("search", 7, date(2026, 11, 10), date(2026, 11, 20))
    f = parse_audit_filters({"action": "drop_table", "user": "8", "from": "2030-01-01", "to": "x"}, {7}, company, now=now)
    assert (f.action, f.user_id, f.start, f.end) == ("", None, None, None)


def test_the_log_shows_only_this_company(admin_client, world, other_company):
    log(world.company, q="own-row")
    log(other_company, q="foreign-row")
    html = admin_client.get(AUDIT).content.decode()
    assert "own-row" in html and "foreign-row" not in html


def test_filtering_by_action_user_and_dates(admin_client, world, company_admin):
    today = local_today(world.company)
    mina = make_staff(world.company, email="mina@este.test")
    log(world.company, AuditLog.Action.SEARCH, mina, at=local(today, 0, 30), q="mina-search")
    log(world.company, AuditLog.Action.LOGIN, mina, at=local(today, 1), q="mina-login")
    log(world.company, AuditLog.Action.SEARCH, company_admin, at=local(today - timedelta(days=2), 10), q="old-admin-search")
    html = admin_client.get(f"{AUDIT}?action=search&user={mina.pk}").content.decode()
    assert "mina-search" in html and "mina-login" not in html and "old-admin-search" not in html
    html = admin_client.get(f"{AUDIT}?from={today:%Y-%m-%d}&to={today:%Y-%m-%d}").content.decode()
    assert "mina-search" in html and "mina-login" in html and "old-admin-search" not in html


def test_fifty_per_page(admin_client, world):
    for i in range(51):
        log(world.company, q=f"row-{i:02d}")
    first = admin_client.get(AUDIT).content.decode()
    second = admin_client.get(f"{AUDIT}?page=2").content.decode()
    assert first.count('data-label="When"') == 50 and second.count('data-label="When"') == 1
    assert "Page 1 of 2" in first


def test_csv_export_escapes_cells_and_is_audited(admin_client, world, company_admin):
    log(world.company, AuditLog.Action.SEARCH, company_admin, target="=1+2", q="salary")
    r = admin_client.get(f"{AUDIT}/export.csv?action=search")
    lines = b"".join(r.streaming_content).decode("utf-8-sig").splitlines()
    assert lines[0] == "Time,User,Action,Action code,Target,IP address,Details"
    assert len(lines) == 2
    assert "admin@este.test,Searched captured text,search,'=1+2," in lines[1]
    export = AuditLog.objects.get(action=AuditLog.Action.REPORT_EXPORT)
    assert export.user == company_admin and export.target == "report:audit"
    assert export.extra == {"format": "csv", "rows": 1, "filters": {"action": "search", "user": "", "from": "", "to": ""}}


def test_json_text_is_compact_sorted_and_keeps_bangla():
    assert json_text({"b": 1, "a": "রহিম"}) == '{"a": "রহিম", "b": 1}'
```

- [ ] **Step 2: Add the isolation entries**

In `server/dashboard/tests/test_isolation.py`, directly above `}  # end ADMIN_URLS`, add:

```python
    "dashboard:settings_audit": ("get", admin_url("dashboard:settings_audit"), 200, False),
    "dashboard:settings_audit_csv": ("get", admin_url("dashboard:settings_audit_csv"), 200, False),
```

- [ ] **Step 3: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_settings_audit.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'dashboard.services.audit_log'`.

- [ ] **Step 4: Add the `json_text` filter**

In `server/dashboard/templatetags/argus_tags.py`, replace `import re` (the first line) with:

```python
import json
import re
```

and append:

```python
@register.filter
def json_text(value):
    """A JSON value as compact, sorted text for a table cell. It is plain text: autoescape still applies."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True)
```

- [ ] **Step 5: Write the service** (`server/dashboard/services/audit_log.py`)

```python
"""The audit log viewer: filters, pages and the CSV export."""
import json
from dataclasses import dataclass
from datetime import date
from zoneinfo import ZoneInfo

from django.utils.translation import gettext_lazy as _

from analytics.rollup import day_bounds
from audit.models import AuditLog
from dashboard.services.days import EARLIEST_DAY, iso_day, local_today

PAGE_SIZE = 50
AUDIT_CSV_HEADER = [_("Time"), _("User"), _("Action"), _("Action code"), _("Target"), _("IP address"), _("Details")]


@dataclass(frozen=True)
class AuditFilters:
    action: str = ""
    user_id: int | None = None
    start: date | None = None
    end: date | None = None

    def params(self):
        return {
            "action": self.action,
            "user": self.user_id or "",
            "from": self.start.isoformat() if self.start else "",
            "to": self.end.isoformat() if self.end else "",
        }


def parse_audit_filters(params, user_ids, company, now=None):
    """Filters from GET params. Unknown actions, users outside `user_ids` and bad dates mean "any". Dates are
    company-local whole days within [EARLIEST_DAY, today], swapped when reversed."""
    action = params.get("action", "")
    try:
        user_id = int(params.get("user"))
    except (TypeError, ValueError):
        user_id = None
    today = local_today(company, now)
    start, end = (
        day if day is not None and EARLIEST_DAY <= day <= today else None
        for day in (iso_day(params.get("from")), iso_day(params.get("to")))
    )
    if start and end and start > end:
        start, end = end, start
    return AuditFilters(
        action=action if action in AuditLog.Action.values else "",
        user_id=user_id if user_id in user_ids else None,
        start=start,
        end=end,
    )


def filter_audit(rows, filters, tz_name):
    """One company's rows narrowed by `filters`, newest first."""
    if filters.action:
        rows = rows.filter(action=filters.action)
    if filters.user_id is not None:
        rows = rows.filter(user_id=filters.user_id)
    if filters.start:
        rows = rows.filter(at__gte=day_bounds(filters.start, tz_name)[0])
    if filters.end:
        rows = rows.filter(at__lt=day_bounds(filters.end, tz_name)[1])
    return rows.select_related("user").order_by("-at", "-pk")


def audit_csv_rows(rows, tz_name):
    """CSV rows, read in chunks so a long log never sits in memory at once. Times are company-local."""
    tz = ZoneInfo(tz_name)
    for row in rows.iterator(chunk_size=2000):
        yield [
            row.at.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S"),
            row.user.email if row.user else "",
            row.get_action_display(),
            row.action,
            row.target,
            row.ip or "",
            json.dumps(row.extra, ensure_ascii=False, sort_keys=True),
        ]
```

- [ ] **Step 6: Write the views** (`server/dashboard/views/settings_audit.py`)

```python
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.shortcuts import render
from django.views.decorators.http import require_GET

from accounts.models import User
from audit.log import audit
from audit.models import AuditLog
from dashboard.access import company_admin_only
from dashboard.services.audit_log import (
    AUDIT_CSV_HEADER,
    PAGE_SIZE,
    audit_csv_rows,
    filter_audit,
    parse_audit_filters,
)
from dashboard.services.csv_export import csv_response
from dashboard.services.days import local_today


def _filtered(request):
    """(filtered rows, users to filter by, filters). AuditLog is not a tenant model: this company's rows only."""
    company_rows = AuditLog.objects.filter(company=request.company)
    users = list(User.objects.filter(pk__in=company_rows.exclude(user=None).values("user_id")).order_by("email"))
    filters = parse_audit_filters(request.GET, {u.pk for u in users}, request.company)
    return filter_audit(company_rows, filters, request.company.timezone), users, filters


@company_admin_only
@require_GET
def audit_list(request):
    rows, users, filters = _filtered(request)
    context = {
        "nav": "settings",
        "page": Paginator(rows, PAGE_SIZE).get_page(request.GET.get("page")),
        "filters": filters,
        "users": users,
        "actions": AuditLog.Action.choices,
        "today": local_today(request.company),
        "export_query": urlencode(filters.params()),
    }
    return render(request, "dashboard/settings/audit.html", context)


@company_admin_only
@require_GET
def audit_csv(request):
    rows, _users, filters = _filtered(request)
    # Stop at the newest row now, so the export's own audit row (written next) is not in it.
    newest = AuditLog.objects.order_by("-pk").values_list("pk", flat=True).first() or 0
    rows = rows.filter(pk__lte=newest)
    audit(
        request, AuditLog.Action.REPORT_EXPORT, target="report:audit", format="csv", rows=rows.count(),
        filters=filters.params(),
    )
    filename = f"argus-audit-{local_today(request.company):%Y%m%d}.csv"
    return csv_response(filename, AUDIT_CSV_HEADER, audit_csv_rows(rows, request.company.timezone))
```

- [ ] **Step 7: URLs and the settings home**

In `server/dashboard/urls.py`, add `settings_audit,` to the `from dashboard.views import (…)` block, directly before `settings_capture,`. Then directly after the line `    path("settings/users/<int:pk>/reset-2fa", settings_users.user_reset_2fa, name="settings_user_reset_2fa"),` add:

```python
    path("settings/audit", settings_audit.audit_list, name="settings_audit"),
    path("settings/audit/export.csv", settings_audit.audit_csv, name="settings_audit_csv"),
```

In `server/dashboard/views/settings_index.py`, directly above `]  # end SECTIONS`, add:

```python
    ("dashboard:settings_audit", _("Audit log"), _("Who viewed or changed what, and when.")),
```

- [ ] **Step 8: Write the template** (`server/dashboard/templates/dashboard/settings/audit.html`)

```django
{% extends "dashboard/app.html" %}
{% load i18n argus_tags %}
{% block title %}{% translate "Audit log" %} · Argus{% endblock %}
{% block content %}
{% include "dashboard/settings/_back.html" %}
<div class="page-head">
  <h1>{% translate "Audit log" %}</h1>
  <a class="btn" href="{% url 'dashboard:settings_audit_csv' %}?{{ export_query }}">{% translate "Download CSV" %}</a>
</div>
<form class="card section filters" method="get" action="{% url 'dashboard:settings_audit' %}">
  <div class="field">
    <label for="a-action">{% translate "Action" %}</label>
    <select id="a-action" name="action">
      <option value="">{% translate "All actions" %}</option>
      {% for value, label in actions %}<option value="{{ value }}"{% if value == filters.action %} selected{% endif %}>{{ label }}</option>{% endfor %}
    </select>
  </div>
  <div class="field">
    <label for="a-user">{% translate "User" %}</label>
    <select id="a-user" name="user">
      <option value="">{% translate "Everyone" %}</option>
      {% for u in users %}<option value="{{ u.pk }}"{% if u.pk == filters.user_id %} selected{% endif %}>{{ u.email }}</option>{% endfor %}
    </select>
  </div>
  <div class="field">
    <label for="a-from">{% translate "From" %}</label>
    <input type="date" id="a-from" name="from" value="{{ filters.start|date:'Y-m-d' }}" max="{{ today|date:'Y-m-d' }}">
  </div>
  <div class="field">
    <label for="a-to">{% translate "To" %}</label>
    <input type="date" id="a-to" name="to" value="{{ filters.end|date:'Y-m-d' }}" max="{{ today|date:'Y-m-d' }}">
  </div>
  <div class="form-actions"><button class="btn" type="submit">{% translate "Filter" %}</button></div>
</form>
{% if page.object_list %}
<table class="table stack">
  <thead>
    <tr>
      <th scope="col">{% translate "When" %}</th>
      <th scope="col">{% translate "User" %}</th>
      <th scope="col">{% translate "Action" %}</th>
      <th scope="col">{% translate "Target" %}</th>
      <th scope="col">{% translate "IP address" %}</th>
      <th scope="col">{% translate "Details" %}</th>
    </tr>
  </thead>
  <tbody>
    {% for row in page %}
    <tr>
      <td data-label="{% translate 'When' %}">{{ row.at|date:"j M Y, H:i:s" }}</td>
      <td data-label="{% translate 'User' %}">{{ row.user.email|default:"—" }}</td>
      <td data-label="{% translate 'Action' %}">{{ row.get_action_display }}</td>
      <td data-label="{% translate 'Target' %}">{{ row.target|default:"—" }}</td>
      <td data-label="{% translate 'IP address' %}">{{ row.ip|default:"—" }}</td>
      <td data-label="{% translate 'Details' %}">{% if row.extra %}<span class="audit-extra">{{ row.extra|json_text|truncatechars:240 }}</span>{% else %}—{% endif %}</td>
    </tr>
    {% endfor %}
  </tbody>
</table>
{% if page.has_other_pages %}
<nav class="pager" aria-label="{% translate 'Pages' %}">
  {% if page.has_previous %}<a class="btn" href="{% querystring page=page.previous_page_number %}" rel="prev">‹ {% translate "Newer" %}</a>{% endif %}
  <span class="muted">{% blocktranslate with n=page.number total=page.paginator.num_pages %}Page {{ n }} of {{ total }}{% endblocktranslate %}</span>
  {% if page.has_next %}<a class="btn" href="{% querystring page=page.next_page_number %}" rel="next">{% translate "Older" %} ›</a>{% endif %}
</nav>
{% endif %}
{% else %}
<p class="empty">{% translate "No entries match." %}</p>
{% endif %}
{% endblock %}
```

- [ ] **Step 9: Add the CSS**

Append to `server/dashboard/static/dashboard/argus.css`:

```css

/* Plan 4c. Audit log: details as small monospace text that wraps anywhere. */
.audit-extra { font: 0.8125rem/1.4 var(--mono); overflow-wrap: anywhere; }
```

- [ ] **Step 10: Run the tests**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_settings_audit.py dashboard/tests/test_isolation.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: no `F` or `E`. `test_settings_audit.py` has 6 tests.

- [ ] **Step 11: Run the full suite.** Expected: 994 passed (982 + 6 + 6 isolation).

- [ ] **Step 12: Commit**

```bash
git add server/dashboard
git commit -m "feat(dashboard): audit log viewer with filters, 50 per page, and an audited, formula-safe CSV export

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---
### Task 13: Super-admin console: companies, first admin, server health

**Access:** a new `super_admin_only` decorator returns a 404 to everyone except super admins. It is also the `dashboard_no_company` marker, so the console works before any company is chosen. Apply it as the outermost decorator.

**Seats used:** the number of the company's devices that are not revoked, the same count enrolment checks against.

**Server health shows:**
- Media storage (`ops.storage_watch.storage_used_bytes`) and its ratio of `ARGUS_STORAGE_CAPACITY_BYTES`.
- The database size (`pg_database_size`).
- Row counts for the main tables. A table the planner estimates at 100 000 rows or more shows its `pg_class.reltuples` estimate, marked "about", so the page never runs a slow `count(*)`.
- The last rollup, taken as the newest `DailySummary.updated_at` (the field exists, `auto_now=True`).
- PCs online.
- Unsent alert emails: alerts with `notified_at` empty that are older than 10 minutes.

**Files:**
- Modify: `server/dashboard/access.py`
- Create: `server/dashboard/services/superadmin.py`, `server/dashboard/services/health.py`
- Create: `server/dashboard/views/superadmin.py`
- Modify: `server/dashboard/urls.py`
- Create: `server/dashboard/templates/dashboard/superadmin/companies.html`, `company_new.html`, `company_edit.html`, `health.html`
- Modify: `server/dashboard/templates/dashboard/app.html`
- Modify: `server/dashboard/tests/test_isolation.py`
- Test: `server/dashboard/tests/test_superadmin.py`

- [ ] **Step 1: Write the failing tests** (`server/dashboard/tests/test_superadmin.py`)

```python
from datetime import timedelta

import pytest
from django.core import mail
from django.db import connection
from django.test import Client
from django.utils import timezone

from accounts.models import Role, User
from alerts.models import Alert
from analytics.models import DailySummary
from audit.models import AuditLog
from companies.models import Company
from dashboard.services import health as health_service
from dashboard.services.days import local_today
from dashboard.services.health import server_health, table_counts
from dashboard.services.superadmin import timezone_choices
from dashboard.tests.helpers import add_alert, add_device, add_shot, add_summary, login_as

pytestmark = pytest.mark.django_db
CONSOLE = "/app/superadmin/"
NEW = "/app/superadmin/companies/new"


def company_data(**changes):
    """The company form. A change of None leaves the field out (an unticked box)."""
    data = {"name": "Dhaka Dental", "timezone": "Asia/Dhaka", "plan": "pro", "seat_limit": 5, "stealth": "on", **changes}
    return {key: value for key, value in data.items() if value is not None}


def test_companies_list_shows_seats_used(super_client, company, other_company):
    add_device(company)
    add_device(company)
    add_device(company, revoked=True)
    html = super_client.get(CONSOLE).content.decode()
    assert "Este Medical" in html and "Other Co" in html
    assert "2 / 10" in html and "0 / 10" in html


def test_timezones_come_from_zoneinfo_and_default_to_dhaka(super_client):
    names = [value for value, _ in timezone_choices()]
    assert "Asia/Dhaka" in names and "Europe/London" in names and "UTC" in names and names == sorted(names)
    html = super_client.get(NEW).content.decode()
    assert '<option value="Asia/Dhaka" selected>Asia/Dhaka</option>' in html


def test_creating_a_company_is_audited(super_client, super_admin):
    r = super_client.post(NEW, company_data())
    company = Company.objects.get(name="Dhaka Dental")
    assert r.status_code == 302 and r.url == f"/app/superadmin/companies/{company.pk}"
    assert (company.timezone, company.seat_limit, company.stealth) == ("Asia/Dhaka", 5, True)
    row = AuditLog.objects.get(action=AuditLog.Action.COMPANY_CHANGE)
    assert row.user == super_admin and row.company == company
    assert row.extra == {
        "op": "create",
        "fields": {"name": "Dhaka Dental", "timezone": "Asia/Dhaka", "plan": "pro", "seat_limit": 5, "stealth": True},
    }


def test_editing_a_company_is_audited(super_client, company):
    data = company_data(name="Este Medical", timezone="Asia/Kolkata", seat_limit=12, stealth=None)
    assert super_client.post(f"/app/superadmin/companies/{company.pk}", data).status_code == 302
    company.refresh_from_db()
    assert (company.timezone, company.seat_limit, company.stealth) == ("Asia/Kolkata", 12, False)
    extra = AuditLog.objects.get(action=AuditLog.Action.COMPANY_CHANGE).extra
    assert extra["op"] == "update" and extra["before"]["seat_limit"] == 10 and extra["fields"]["seat_limit"] == 12


@pytest.mark.parametrize("field,value", [("seat_limit", 0), ("timezone", "Mars/Olympus"), ("name", "")])
def test_bad_company_values_are_refused(super_client, field, value):
    r = super_client.post(NEW, company_data(**{field: value}))
    assert r.status_code == 200 and field in r.context["form"].errors
    assert not Company.objects.filter(name="Dhaka Dental").exists()


def test_inviting_the_first_admin(super_client, super_admin, company):
    r = super_client.post(f"/app/superadmin/companies/{company.pk}/invite", {"email": "Owner@este.test", "name": "Owner"})
    assert r.status_code == 302 and r.url == f"/app/superadmin/companies/{company.pk}"
    owner = User.objects.get(email="owner@este.test")
    assert (owner.role, owner.company, owner.has_usable_password()) == (Role.COMPANY_ADMIN, company, False)
    assert mail.outbox[0].to == ["owner@este.test"]
    row = AuditLog.objects.get(action=AuditLog.Action.USER_INVITE)
    assert row.user == super_admin and row.company == company and row.extra["role"] == "company_admin"
    html = super_client.get(f"/app/superadmin/companies/{company.pk}").content.decode()
    assert "owner@este.test" in html and "Invite pending" in html


def test_inviting_a_taken_email_shows_the_error(super_client, company, company_admin):
    r = super_client.post(f"/app/superadmin/companies/{company.pk}/invite", {"email": "admin@este.test"})
    assert r.status_code == 200 and "already has an Argus account" in r.content.decode()


def test_server_health_numbers(world, settings):
    settings.ARGUS_STORAGE_CAPACITY_BYTES = 1000
    add_shot(world.rahim, timezone.now())  # 1000 bytes
    add_summary(world.rahim, local_today(world.company))
    late = add_alert(world.rahim)
    Alert.objects.filter(pk=late.pk).update(created_at=timezone.now() - timedelta(minutes=20))
    add_alert(world.rahim)  # just raised: the email still has 10 minutes
    sent = add_alert(world.rahim, notified_at=timezone.now())
    Alert.objects.filter(pk=sent.pk).update(created_at=timezone.now() - timedelta(hours=1))
    health = server_health()
    assert health["storage_used"] == 1000 and health["storage_percent"] == 100.0
    assert health["db_size"] > 0
    assert (health["devices_online"], health["devices_total"]) == (3, 3)
    assert health["alerts_unsent"] == 1
    assert health["last_rollup"] == DailySummary.objects.get().updated_at
    counts = {c.table: c for c in health["tables"]}
    assert counts["monitoring_employee"].rows == 3 and not counts["monitoring_employee"].estimated


def test_big_tables_use_the_planner_estimate(company, monkeypatch):
    with connection.cursor() as cursor:
        cursor.execute("ANALYZE companies_company")
    monkeypatch.setattr(health_service, "EXACT_BELOW", 0)
    counts = {c.table: c for c in table_counts()}
    assert counts["companies_company"].estimated


def test_the_health_page_renders(super_client):
    html = super_client.get("/app/superadmin/health").content.decode()
    assert "Server health" in html and "Database" in html and "Unsent alert emails" in html


def test_the_admin_console_is_in_the_sidebar_for_super_admins_only(super_client, company_admin):
    assert 'href="/app/superadmin/"' in super_client.get(CONSOLE).content.decode()
    other = login_as(Client(), company_admin)
    assert 'href="/app/superadmin/"' not in other.get("/app/").content.decode()
```

- [ ] **Step 2: Add the console to the isolation suite**

In `server/dashboard/tests/test_isolation.py`:

Directly above `def all_suite_urls():`, add:

```python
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
```

Replace the function `all_suite_urls` with:

```python
def all_suite_urls():
    return (
        set(OBJECT_URLS) | set(LIST_URLS) | set(ADMIN_URLS) | ACCOUNT_URLS | SPECIAL_URLS | set(REPORT_EXPORTS)
        | set(SUPER_URLS)
    )
```

Append at the end of the file:

```python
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
```

- [ ] **Step 3: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_superadmin.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'dashboard.services.health'`.

- [ ] **Step 4: Add `super_admin_only`**

Append to `server/dashboard/access.py`:

```python
def super_admin_only(view):
    """The super-admin console. Anyone else gets a 404, and it runs with no company chosen.

    Apply it as the outermost decorator: the wrapper carries the dashboard_no_company marker that
    DashboardAccessMiddleware reads.
    """

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if getattr(request.user, "role", None) != Role.SUPER_ADMIN:
            raise Http404
        return view(request, *args, **kwargs)

    wrapper.dashboard_no_company = True
    return wrapper
```

- [ ] **Step 5: Write the services**

`server/dashboard/services/superadmin.py`:

```python
"""The super-admin console: companies, their seats and their first admin."""
from dataclasses import dataclass
from zoneinfo import available_timezones

from django import forms
from django.db.models import Count
from django.utils.translation import gettext_lazy as _

from accounts.models import User
from companies.models import Company
from devices.models import Device


def timezone_choices():
    """IANA zones such as Asia/Dhaka, sorted. Legacy names without a region (EST5EDT, Factory) are left out."""
    return [(name, name) for name in sorted(tz for tz in available_timezones() if "/" in tz or tz == "UTC")]


class CompanyForm(forms.ModelForm):
    timezone = forms.ChoiceField(label=_("Time zone"), choices=timezone_choices, initial="Asia/Dhaka")
    seat_limit = forms.IntegerField(label=_("Seats (PCs)"), min_value=1, max_value=10000, initial=10)

    class Meta:
        model = Company
        fields = ["name", "timezone", "plan", "seat_limit", "stealth"]
        labels = {"name": _("Name"), "plan": _("Plan"), "stealth": _("Stealth mode")}
        help_texts = {"stealth": _("No tray icon on the PCs. The company admin can change it later.")}


class AdminInviteForm(forms.Form):
    email = forms.EmailField(label=_("Email"), max_length=254)
    name = forms.CharField(label=_("Name"), max_length=200, required=False)


@dataclass(frozen=True)
class CompanyRow:
    company: Company
    seats_used: int
    users: int


def _per_company(queryset):
    return dict(queryset.values("company_id").annotate(n=Count("pk")).values_list("company_id", "n"))


def seats_used(company):
    """PCs that count against the seat limit: every device not revoked (what enrolment checks)."""
    return Device.objects.filter(company=company, revoked=False).count()


def company_rows():
    """Every company with its seats used and its active dashboard users."""
    seats = _per_company(Device.objects.filter(revoked=False))
    users = _per_company(User.objects.filter(company__isnull=False, is_active=True))
    return [CompanyRow(c, seats.get(c.pk, 0), users.get(c.pk, 0)) for c in Company.objects.order_by("name", "pk")]


def company_fields(company):
    """The company as audit `extra`."""
    return {
        "name": company.name,
        "timezone": company.timezone,
        "plan": company.plan,
        "seat_limit": company.seat_limit,
        "stealth": company.stealth,
    }
```

`server/dashboard/services/health.py`:

```python
"""Server health for the super-admin console. Cheap queries only: big tables use the planner's estimate."""
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db import connection
from django.db.models import Max
from django.utils import timezone

from accounts.models import User
from alerts.models import Alert
from analytics.models import DailySummary
from audit.models import AuditLog
from capture.models import Screenshot, VideoSegment
from companies.models import Company
from devices.models import Device
from monitoring.models import ActivityEvent, Employee, KeystrokeBlock, ScreenText, Session
from ops.storage_watch import storage_used_bytes

COUNTED = (
    Company, User, Employee, Device, Session, ActivityEvent, Screenshot, VideoSegment, KeystrokeBlock, ScreenText,
    DailySummary, Alert, AuditLog,
)
# Tables the planner estimates at this many rows or more show the estimate instead of a count(*).
EXACT_BELOW = 100_000
# An alert email normally goes out within a minute; the sweep retries every 10 minutes.
UNSENT_AFTER = timedelta(minutes=10)


@dataclass(frozen=True)
class TableCount:
    label: str
    table: str
    rows: int
    estimated: bool


def table_counts():
    """Rows per main table. pg_class.reltuples is -1 for a table never analysed; those are counted exactly."""
    tables = [model._meta.db_table for model in COUNTED]
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT relname, reltuples::bigint FROM pg_class WHERE relkind IN ('r', 'p') AND relname = ANY(%s)",
            [tables],
        )
        estimates = dict(cursor.fetchall())
    counts = []
    for model in COUNTED:
        table = model._meta.db_table
        estimate = estimates.get(table, -1)
        label = str(model._meta.verbose_name_plural)
        if estimate >= EXACT_BELOW:
            counts.append(TableCount(label, table, estimate, True))
        else:
            counts.append(TableCount(label, table, model._default_manager.count(), False))
    return counts


def db_size_bytes():
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_database_size(current_database())")
        return cursor.fetchone()[0]


def server_health(now=None):
    now = now or timezone.now()
    used = storage_used_bytes()
    capacity = settings.ARGUS_STORAGE_CAPACITY_BYTES
    ratio = used / capacity if capacity else 0
    return {
        "storage_used": used,
        "storage_capacity": capacity,
        "storage_ratio": ratio,
        "storage_percent": min(round(ratio * 100, 1), 100.0),
        "storage_alert_ratio": settings.ARGUS_STORAGE_ALERT_RATIO,
        "db_size": db_size_bytes(),
        "tables": table_counts(),
        "last_rollup": DailySummary.objects.aggregate(at=Max("updated_at"))["at"],
        "devices_online": Device.objects.filter(revoked=False, status=Device.Status.ONLINE).count(),
        "devices_total": Device.objects.filter(revoked=False).count(),
        "alerts_unsent": Alert.objects.filter(notified_at__isnull=True, created_at__lt=now - UNSENT_AFTER).count(),
    }
```

- [ ] **Step 6: Write the views** (`server/dashboard/views/superadmin.py`)

```python
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from accounts.models import Role, User
from audit.log import audit
from audit.models import AuditLog
from companies.models import Company
from dashboard.access import super_admin_only
from dashboard.services.health import server_health
from dashboard.services.superadmin import AdminInviteForm, CompanyForm, company_fields, company_rows, seats_used
from dashboard.services.users import invite_user


@super_admin_only
@require_GET
def company_list(request):
    return render(request, "dashboard/superadmin/companies.html", {"nav": "superadmin", "rows": company_rows()})


@super_admin_only
@require_http_methods(["GET", "POST"])
def company_new(request):
    form = CompanyForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        company = form.save()  # alerts.signals adds the default alert rules
        audit(
            request, AuditLog.Action.COMPANY_CHANGE, target=f"company:{company.pk}", company=company, op="create",
            fields=company_fields(company),
        )
        messages.success(request, _("%(name)s created. Invite its first admin below.") % {"name": company.name})
        return redirect("dashboard:superadmin_company", pk=company.pk)
    return render(request, "dashboard/superadmin/company_new.html", {"nav": "superadmin", "form": form})


def _edit_page(request, company, form, invite_form):
    context = {
        "nav": "superadmin",
        "subject": company,
        "form": form,
        "invite_form": invite_form,
        "seats_used": seats_used(company),
        "members": User.objects.filter(company=company).order_by("-is_active", "role", "email"),
    }
    return render(request, "dashboard/superadmin/company_edit.html", context)


@super_admin_only
@require_http_methods(["GET", "POST"])
def company_edit(request, pk):
    company = get_object_or_404(Company, pk=pk)
    before = company_fields(company)
    form = CompanyForm(request.POST or None, instance=company)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit(
            request, AuditLog.Action.COMPANY_CHANGE, target=f"company:{company.pk}", company=company, op="update",
            before=before, fields=company_fields(company),
        )
        messages.success(request, _("Saved."))
        return redirect("dashboard:superadmin_company", pk=company.pk)
    return _edit_page(request, company, form, AdminInviteForm())


@super_admin_only
@require_POST
def company_invite(request, pk):
    """Invite a company admin (the first one, usually) with the same email link as any other invite."""
    company = get_object_or_404(Company, pk=pk)
    invite = AdminInviteForm(request.POST)
    if invite.is_valid():
        data = invite.cleaned_data
        try:
            member, emailed = invite_user(company, data["email"], Role.COMPANY_ADMIN, data["name"], invited_by=request.user)
        except ValidationError as exc:
            invite.add_error(None, exc)
        else:
            audit(
                request, AuditLog.Action.USER_INVITE, target=f"user:{member.pk}", company=company, email=member.email,
                role=member.role, departments=[], emailed=emailed,
            )
            if emailed:
                messages.success(request, _("Invitation sent to %(email)s.") % {"email": member.email})
            else:
                messages.warning(
                    request, _("%(email)s is added, but the invitation email could not be sent.") % {"email": member.email}
                )
            return redirect("dashboard:superadmin_company", pk=company.pk)
    return _edit_page(request, company, CompanyForm(instance=company), invite)


@super_admin_only
@require_GET
def health(request):
    return render(request, "dashboard/superadmin/health.html", {"nav": "superadmin", "health": server_health()})
```

- [ ] **Step 7: Add the URLs**

In `server/dashboard/urls.py`, add `superadmin,` to the `from dashboard.views import (…)` block, directly before `twofactor,`. Then directly after the line `    path("settings/audit/export.csv", settings_audit.audit_csv, name="settings_audit_csv"),` add:

```python
    path("superadmin/", superadmin.company_list, name="superadmin"),
    path("superadmin/companies/new", superadmin.company_new, name="superadmin_company_new"),
    path("superadmin/companies/<int:pk>", superadmin.company_edit, name="superadmin_company"),
    path("superadmin/companies/<int:pk>/invite", superadmin.company_invite, name="superadmin_company_invite"),
    path("superadmin/health", superadmin.health, name="superadmin_health"),
```

- [ ] **Step 8: Write the templates**

`server/dashboard/templates/dashboard/superadmin/companies.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "Admin console" %} · Argus{% endblock %}
{% block content %}
<div class="page-head">
  <h1>{% translate "Companies" %}</h1>
  <div class="row-actions">
    <a class="btn" href="{% url 'dashboard:superadmin_health' %}">{% translate "Server health" %}</a>
    <a class="btn btn-primary" href="{% url 'dashboard:superadmin_company_new' %}">{% translate "New company" %}</a>
  </div>
</div>
{% if rows %}
<table class="table stack">
  <thead>
    <tr>
      <th scope="col">{% translate "Company" %}</th>
      <th scope="col">{% translate "Time zone" %}</th>
      <th scope="col">{% translate "Plan" %}</th>
      <th scope="col" class="num">{% translate "Seats used" %}</th>
      <th scope="col" class="num">{% translate "Users" %}</th>
      <th scope="col">{% translate "Stealth" %}</th>
      <th scope="col">{% translate "Created" %}</th>
    </tr>
  </thead>
  <tbody>
    {% for row in rows %}
    <tr>
      <td data-label="{% translate 'Company' %}"><a class="cell-link" href="{% url 'dashboard:superadmin_company' row.company.pk %}">{{ row.company.name }}</a></td>
      <td data-label="{% translate 'Time zone' %}">{{ row.company.timezone }}</td>
      <td data-label="{% translate 'Plan' %}">{{ row.company.plan }}</td>
      <td class="num" data-label="{% translate 'Seats used' %}">{{ row.seats_used }} / {{ row.company.seat_limit }}</td>
      <td class="num" data-label="{% translate 'Users' %}">{{ row.users }}</td>
      <td data-label="{% translate 'Stealth' %}">{% if row.company.stealth %}{% translate "On" %}{% else %}{% translate "Off" %}{% endif %}</td>
      <td data-label="{% translate 'Created' %}">{{ row.company.created_at|date:"j M Y" }}</td>
    </tr>
    {% endfor %}
  </tbody>
</table>
{% else %}
<p class="empty">{% translate "No companies yet." %}</p>
{% endif %}
{% endblock %}
```

`server/dashboard/templates/dashboard/superadmin/company_new.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "New company" %} · Argus{% endblock %}
{% block content %}
<p><a class="back" href="{% url 'dashboard:superadmin' %}">‹ {% translate "Companies" %}</a></p>
<div class="page-head"><h1>{% translate "New company" %}</h1></div>
<form class="card section settings-form" method="post" novalidate>
  {% csrf_token %}
  {% include "dashboard/partials/form_fields.html" %}
  <div class="form-actions">
    <button class="btn btn-primary" type="submit">{% translate "Create company" %}</button>
    <a class="btn" href="{% url 'dashboard:superadmin' %}">{% translate "Cancel" %}</a>
  </div>
</form>
{% endblock %}
```

`server/dashboard/templates/dashboard/superadmin/company_edit.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{{ subject.name }} · Argus{% endblock %}
{% block content %}
<p><a class="back" href="{% url 'dashboard:superadmin' %}">‹ {% translate "Companies" %}</a></p>
<div class="page-head">
  <h1>{{ subject.name }}</h1>
  <span class="badge">{% blocktranslate with n=seats_used limit=subject.seat_limit %}{{ n }} of {{ limit }} seats used{% endblocktranslate %}</span>
</div>
{% if seats_used > subject.seat_limit %}<p class="notice warn">{% translate "More PCs are enrolled than the seat limit allows. New PCs cannot enrol until some are revoked." %}</p>{% endif %}
<div class="grid grid-2">
  <form class="card settings-form" method="post" novalidate>
    {% csrf_token %}
    <h2>{% translate "Company" %}</h2>
    {% include "dashboard/partials/form_fields.html" %}
    <div class="form-actions"><button class="btn btn-primary" type="submit">{% translate "Save" %}</button></div>
  </form>
  <div>
    <section class="card section" aria-labelledby="h-people">
      <h2 id="h-people">{% translate "Dashboard users" %}</h2>
      {% if members %}
      <table class="table stack">
        <thead><tr><th scope="col">{% translate "Email" %}</th><th scope="col">{% translate "Role" %}</th><th scope="col">{% translate "Status" %}</th></tr></thead>
        <tbody>
          {% for m in members %}
          <tr>
            <td data-label="{% translate 'Email' %}">{{ m.email }}</td>
            <td data-label="{% translate 'Role' %}">{{ m.get_role_display }}</td>
            <td data-label="{% translate 'Status' %}">{% if not m.is_active %}{% translate "Deactivated" %}{% elif not m.has_usable_password %}{% translate "Invite pending" %}{% else %}{% translate "Active" %}{% endif %}</td>
          </tr>
          {% endfor %}
        </tbody>
      </table>
      {% else %}
      <p class="empty">{% translate "Nobody yet. Invite the first company admin." %}</p>
      {% endif %}
    </section>
    <form class="card section" method="post" action="{% url 'dashboard:superadmin_company_invite' subject.pk %}" novalidate>
      {% csrf_token %}
      <h2>{% translate "Invite a company admin" %}</h2>
      {% include "dashboard/partials/form_fields.html" with form=invite_form %}
      <div class="form-actions"><button class="btn btn-primary" type="submit">{% translate "Send invitation" %}</button></div>
    </form>
  </div>
</div>
{% endblock %}
```

`server/dashboard/templates/dashboard/superadmin/health.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n l10n %}
{% block title %}{% translate "Server health" %} · Argus{% endblock %}
{% block content %}
<p><a class="back" href="{% url 'dashboard:superadmin' %}">‹ {% translate "Companies" %}</a></p>
<div class="page-head"><h1>{% translate "Server health" %}</h1></div>
<p class="muted">{% translate "Times in UTC." %}</p>
{% if health.storage_ratio >= health.storage_alert_ratio %}
<p class="notice warn">{% translate "Media storage is nearly full. Add disk space or shorten video retention." %}</p>
{% endif %}
<div class="stats section">
  <div class="card stat">
    <span class="label">{% translate "Media storage" %}</span>
    <span class="value">{{ health.storage_used|filesizeformat }}</span>
    <span class="muted">{% blocktranslate with pct=health.storage_percent cap=health.storage_capacity|filesizeformat %}{{ pct }}% of {{ cap }}{% endblocktranslate %}</span>
    <span class="meter" aria-hidden="true"><span style="width: {{ health.storage_percent|unlocalize }}%"></span></span>
  </div>
  <div class="card stat">
    <span class="label">{% translate "Database" %}</span>
    <span class="value">{{ health.db_size|filesizeformat }}</span>
  </div>
  <div class="card stat">
    <span class="label">{% translate "PCs online" %}</span>
    <span class="value">{{ health.devices_online }}</span>
    <span class="muted">{% blocktranslate with n=health.devices_total %}of {{ n }} enrolled{% endblocktranslate %}</span>
  </div>
  <div class="card stat">
    <span class="label">{% translate "Unsent alert emails" %}</span>
    <span class="value">{{ health.alerts_unsent }}</span>
    <span class="muted">{% translate "older than 10 minutes" %}</span>
  </div>
</div>
<section class="card section" aria-labelledby="h-rollup">
  <h2 id="h-rollup">{% translate "Last rollup" %}</h2>
  <p>{% if health.last_rollup %}{% blocktranslate with at=health.last_rollup|date:"j M Y, H:i" ago=health.last_rollup|timesince %}{{ at }} ({{ ago }} ago){% endblocktranslate %}{% else %}{% translate "Never" %}{% endif %}</p>
</section>
<section class="card section" aria-labelledby="h-rows">
  <h2 id="h-rows">{% translate "Rows" %}</h2>
  <table class="table stack">
    <thead><tr><th scope="col">{% translate "Table" %}</th><th scope="col" class="num">{% translate "Rows" %}</th></tr></thead>
    <tbody>
      {% for t in health.tables %}
      <tr>
        <td data-label="{% translate 'Table' %}">{{ t.label|capfirst }}</td>
        <td class="num" data-label="{% translate 'Rows' %}">{% if t.estimated %}{% translate "about" %} {% endif %}{{ t.rows }}</td>
      </tr>
      {% endfor %}
    </tbody>
  </table>
</section>
{% endblock %}
```

- [ ] **Step 9: Add the sidebar entry**

In `server/dashboard/templates/dashboard/app.html`, directly after the line that starts with `      {% if request.user.role != "manager" %}<a href="{% url 'dashboard:settings' %}"`, add:

```django
      {% if request.user.role == "super_admin" %}<a href="{% url 'dashboard:superadmin' %}"{% if nav == "superadmin" %} aria-current="page"{% endif %}>{% translate "Admin console" %}</a>{% endif %}
```

- [ ] **Step 10: Run the tests**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_superadmin.py dashboard/tests/test_isolation.py dashboard/tests/test_tenant.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: no `F` or `E`. `test_superadmin.py` has 13 tests.

- [ ] **Step 11: Run the full suite.** Expected: 1027 passed (994 + 13 + 20 isolation).

- [ ] **Step 12: Commit**

```bash
git add server/dashboard
git commit -m "feat(dashboard): super-admin console: companies with seats, first admin invite, server health

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---
### Task 14: Mobile checks, spec notes, manual check

Regression guards for the new pages on phones, the no-fixed-width rule for the Plan 4c CSS and templates, and the spec updates.

**Files:**
- Modify: `server/dashboard/tests/test_mobile.py`
- Modify: `docs/superpowers/specs/2026-11-24-argus-phase1-design.md`

- [ ] **Step 1: Write the checks**

In `server/dashboard/tests/test_mobile.py`, replace the import block with:

```python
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
```

and append:

```python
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
```

- [ ] **Step 2: Run them**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_mobile.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: no `F` or `E`, 28 tests more than before. Tasks 3 to 13 already built the behaviour, so these are regression guards. If one fails, fix the CSS or the template, not the test.

- [ ] **Step 3: Update the spec**

In `docs/superpowers/specs/2026-11-24-argus-phase1-design.md`:

Replace
`- `superadmin`: Nexity console`
with
`- `superadmin`: Nexity console (built inside the `dashboard` app under `/app/superadmin/`, super admins only, no company needed)`

Replace
`| `GET /api/agent/config` | Current config |`
with
`| `GET /api/agent/config` | Current config: the defaults with the company's `capture_config` changes on top, plus `stealth`, `timezone` and `uninstall_password_hash` (Django `pbkdf2_sha256$<iterations>$<salt>$<hash>`, blank when unset) so the agent can check an uninstall password offline |`

Replace
`5. **Reports:** productivity, apps/web and attendance (first/last activity), by employee, department and range. CSV and PDF export (WeasyPrint).`
with
`5. **Reports:** productivity (from DailySummary), apps & websites (ActivityEvent time clipped to the range, summed in SQL) and attendance (first/last activity, active time per day), grouped by employee or department, over a company-local range of up to 92 days (default the last 7). CSV export streamed as UTF-8 with a BOM, every text cell protected against formula injection; PDF export with WeasyPrint (A4 landscape, Noto Sans and Noto Sans Bengali, no external fetches). Each export writes a `report_export` audit row. Admins and managers, scoped as everywhere else.`

Replace these five lines:

```markdown
7. **Settings:**
   - Productivity rules, privacy list, capture intervals, retention, stealth flag, uninstall password
   - Devices (revoke) and installer download (new token per download)
   - Windows-account → employee mapping
   - Users and roles, audit log
```

with:

```markdown
7. **Settings** (company admins, and super admins working in a company; a manager gets a 404):
   - Productivity rules, company-wide or per department. A change marks every (employee, day) with a summary in the last 31 local days dirty, so `rollup_recent` recalculates them within 10 minutes; older days keep their old classification.
   - Capture & privacy: screenshot interval 60–3600 s, idle threshold 60–1800 s, video on/off, 1–5 fps, width 640–1920, OCR, keystrokes, private apps and URL patterns (one per line, at most 100), stealth. Only keys that differ from `DEFAULT_CAPTURE_CONFIG` are stored; the page shows the effective config.
   - Retention: video 7–90 days, everything else 30–730, video never longer than the rest. Shortening deletes data at the next nightly purge, and the page says so.
   - Uninstall password: at least 10 characters, entered twice, common passwords refused, stored as a PBKDF2 hash and never shown. Every PC holds the hash, so the password must be strong.
   - PCs: hostname, Windows version, agent version, status, last seen, a short health summary; revoke and restore (restore needs a free seat).
   - Enrolment tokens: 1–30 days, 1–200 uses, the raw token shown once with a copy button; list with uses, expiry and state; revoke.
   - Windows-account → employee mapping (unmapped first) through `map_windows_account`.
   - Employees (name, department, manager, active; switching off Active stands in for deleting) and departments (a department with employees cannot be deleted).
   - Users and roles: invite by email link (valid 3 days), company admin or manager with departments, deactivate and reactivate, reset 2FA (removes TOTP and backup-code devices). Nobody demotes, deactivates or resets their own account, and the last active company admin cannot be demoted or deactivated.
   - Audit log: filters (action, user, dates), 50 per page, audited CSV export.
   - Installer download is Plan 8.
```

Replace
`8. **Super-admin:** companies, seats, agent versions and staged rollout, server health.`
with
`8. **Super-admin** (`/app/superadmin/`, super admins only, works with no company chosen): companies (name, time zone from zoneinfo with Asia/Dhaka as default, plan, seat limit, stealth) with seats used (devices not revoked), the first company admin by invite, and server health (media storage and ratio, database size, row counts with planner estimates for big tables, last rollup, PCs online, alert emails unsent after 10 minutes). Agent versions and staged rollout are Plan 7.`

Directly after the line that starts with `- Audit actions for the data screens:`, add:

```markdown
- Audit actions for the admin screens: `report_export` (reports and the audit log, with format, filters and row count), `settings_change` (with a `section`: productivity_rules, capture, retention, uninstall_password, employees, departments; before and after values, never the uninstall password), `user_invite`, `user_change`, `otp_reset`, `device_revoke`, `token_issue` and `token_revoke` (never the raw token), `windows_account_map` (before and after employee), `password_change`, `password_reset_request`, `password_set`, `company_change`.
- Passwords: invitations and "forgot your password?" use Django's `PasswordResetTokenGenerator` (valid 3 days, once, links built from `ARGUS_PUBLIC_BASE_URL`). The forgot form is limited to 5 requests per hour per IP and 5 per hour per email (django-axes does not cover it) and answers the same way whether or not the email exists.
- The uninstall password hash reaches every PC so it can be checked offline. An attacker with admin rights on a PC can try passwords against it offline; PBKDF2 makes each guess slow, so the dashboard requires 10+ characters and refuses common passwords.
```

- [ ] **Step 4: Run the full suite.** Expected: 1055 passed, no missing migrations, `System check identified no issues`.

- [ ] **Step 5: Manual check (in a browser)**

There is no JS test runner, so check these once by hand. Start the dev stack with `docker compose -f docker-compose.dev.yml up web`, sign in at `http://localhost:8000/app/login`, and set the browser's device toolbar to 375 px wide. Confirm:
- Reports: the tabs scroll sideways inside their bar and the page itself does not. Each table becomes cards, the Total row included. "Download PDF" saves a PDF, and a Bangla employee name in it shows Bengali letters, not boxes.
- Settings, Capture and privacy: the effective-config box scrolls sideways inside itself.
- Settings, Enrolment tokens: create a token. "Copy token" copies it on `localhost`, which counts as a secure context. Reload the token list: the token is not shown again.
- Settings, Windows accounts: on a phone the employee select and Save wrap under the account name.
- Sign out, then "Forgot your password?". The console backend prints the email in the `web` logs, and its link opens the set-password page.
- As a super admin: "Admin console" is in the sidebar, the companies list and server health open without choosing a company, and a new company defaults to Asia/Dhaka.

- [ ] **Step 6: Commit**

```bash
git add server/dashboard docs/superpowers/specs/2026-11-24-argus-phase1-design.md
git commit -m "test(dashboard): mobile and fixed-width checks for the admin screens; spec notes for plan 4c

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

## Deploy notes (for the user, never run by the agent)

The image changes, because the Dockerfile gains pango and fonts and WeasyPrint is a new package. There is also one migration (`audit 0006_plan4c_actions`) and new static files. After pulling, the user runs this one line on the VPS:
`docker compose build web worker beat && docker compose run --rm web sh -c "python manage.py migrate && python manage.py collectstatic --noinput" && docker compose up -d`

Production settings to check before inviting anyone:
- `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS` and `DEFAULT_FROM_EMAIL` must work, because invitations and password links are sent by email.
- `ARGUS_PUBLIC_BASE_URL` must be the public `https://` address, because every emailed link is built from it.

Files that change on the server in this plan:
- `server/Dockerfile`, `server/requirements.txt` (and `server/requirements-dev.txt`, used by the image build)
- `server/argus/settings.py`
- `server/audit/models.py`, `server/audit/log.py`, `server/audit/migrations/0006_plan4c_actions.py`
- `server/devices/config.py`
- `server/dashboard/`:
  - top level: `access.py`, `urls.py`, `templatetags/argus_tags.py`
  - `services/`: `days.py`, `durations.py`, `csv_export.py`, `reports.py`, `pdf.py`, `saving.py`, `recompute.py`, `productivity_rules.py`, `capture_settings.py`, `devices.py`, `people.py`, `passwords.py`, `throttle.py`, `users.py`, `audit_log.py`, `superadmin.py`, `health.py`
  - `views/`: `reports.py`, `settings_index.py`, `settings_rules.py`, `settings_capture.py`, `settings_devices.py`, `settings_people.py`, `settings_users.py`, `settings_audit.py`, `account.py`, `superadmin.py`
  - static: `argus.css`, `argus.js`
  - templates: `app.html`, `auth/base_auth.html`, `auth/login.html`, and everything new under `templates/dashboard/reports/`, `settings/`, `account/`, `auth/password_*.html`, `emails/`, `superadmin/` and `partials/form_fields.html`
- Tests (`server/*/tests/`) and the spec do not need to be on the server, but uploading them does no harm.

---

## Self-review notes (for the controller)

- **Scope coverage (brief → task):**
  1. Reports:
     - `/app/reports` for admins and scoped managers, a range of up to 92 days (company-local, default the last 7 days), grouped by employee or department → Tasks 2 and 3.
     - Productivity from DailySummary: productive, unproductive, neutral and idle totals and productivity % → Task 2 (`productivity_rows`, SQL `Sum`).
     - Apps & websites: `overlapping` plus `clipped_duration`, summed in SQL → Task 2 (`usage_rows`).
     - Attendance: first and last activity and active hours per employee per day → Task 2.
     - CSV export: streaming, BOM, formula-injection protection, tested → Tasks 2 and 3.
     - PDF export: WeasyPrint 68.1 (checked in the trixie image with Bengali), Dockerfile packages, a print template, a `%PDF` test and a Bengali-font test → Task 4.
     - A `report_export` audit row on each export → Tasks 3 and 4.
  2. Settings (all admin-only, a manager gets 404, a super admin counts as an admin):
     - a. Productivity rules: CRUD, normalisation, duplicate errors (form check plus `save_unique` for races), 31-day recompute noted on the page → Task 5.
     - b. Capture & privacy: every field and range, the diff against the defaults, the deep merge, the effective config → Task 6.
     - c. Retention: ranges and the purge warning → Task 6.
     - d. Uninstall password: PBKDF2, at least 10 characters, entered twice, delivered in `build_agent_config`, the trade-off noted, never shown → Task 6.
     - e. PCs: list with health, and revoke/restore as a POST with confirmation → Task 7.
     - f. Enrolment tokens: issue (days 1–30, max_uses 1–200), shown once with a copy button, list, revoke → Task 7.
     - g. Windows accounts: unmapped first; map, change and unmap through `map_windows_account` → Task 8.
     - h. Employees CRUD and departments CRUD, with delete blocked while a department has employees → Task 8.
     - i. Users & roles: list, invite with an unusable password and a 3-day link, role and departments, deactivate and reactivate, 2FA reset of TOTP and static devices, guard rails → Tasks 9, 10 and 11.
     - j. Audit log: filters, 50 per page, a CSV that is audited and formula-safe → Task 12.
     - k. Account: your own password, forgot-password with a cache limit (5 per hour per IP and per email) and no enumeration, a set-password page shared with invites → Task 9.
     - Audit actions with labels and a migration → Task 1. Every settings change writes a row → Tasks 5 to 13.
  3. Super-admin console:
     - Super admins only, everyone else 404, works without a company → Task 13 (`super_admin_only`).
     - Companies: list, create and edit; time zones from zoneinfo with Asia/Dhaka as default; plan, seat_limit, stealth → Task 13.
     - First admin invite through `invite_user` → Task 13.
     - Seats used = devices not revoked → Task 13.
     - Health: storage and ratio, `pg_database_size`, row counts, last rollup (`DailySummary.updated_at` exists), PCs online, alerts unsent after 10 minutes → Task 13.
     - "Admin console" in the sidebar → Task 13.
  4. Tests:
     - Every new URL is in the isolation suite, in the task that adds it:
       - admin pages: cross-company 404 for object URLs, manager 404, super admin only in the chosen company, anonymous redirect;
       - console: works without a company, 404 for company admins and managers, anonymous redirect;
       - report exports: scoped names, anonymous redirect;
       - account and password URLs: their own module, plus an anonymous check for `account_password`.
     - Report numbers → Task 2. CSV escaping → Tasks 2, 3 and 12. PDF bytes start with `%PDF` → Task 4.
     - Settings validation → Tasks 5 to 8. Capture diff storage → Task 6. Uninstall hash in the agent config → Task 6.
     - Token shown once → Task 7. Mapping audit → Task 8. Invite email and token flow → Tasks 9 and 10.
     - Last-admin guard rails → Tasks 10 and 11. 2FA reset removes both device types → Task 10.
     - Forgot-password rate limit and no enumeration → Task 9. Mobile → Task 14.
     - Services are unit-tested in every task.
- **Test counts:** 733 → 736 (T1) → 758 (T2) → 771 (T3) → 779 (T4) → 809 (T5) → 846 (T6) → 877 (T7) → 922 (T8) → 938 (T9) → 952 (T10) → 982 (T11) → 994 (T12) → 1027 (T13) → 1055 (T14). If a count is off by a few because the baseline moved, what matters is no `F` or `E` and that each task's new tests are among the dots.
- **Decisions not dictated by the brief:**
  - **Department delete:** blocked while the department has employees, with a message naming how many, rather than clearing their department. Clearing it would silently change which productivity rules apply to them. Deleting a department also deletes its own productivity rules (model CASCADE), and the confirm text says so.
  - **Employees are never hard-deleted.** "Active" off is the delete. A hard delete would cascade-delete DailySummary rows and leave captured rows unattributed.
  - **Recompute after a rule change:** marks only (employee, day) pairs that already have a `DailySummary` in the last 31 local days. Days without a summary had no activity, and marking them would only create empty summaries. Moving an employee to another department recomputes just that employee's 31 days.
  - **Privacy lists:** app names are lower-cased (Windows ignores case); URL patterns are kept as typed. Both are trimmed and de-duplicated, with at most 100 lines of at most 255 characters each.
  - **Uninstall password:** hashed with `hasher="pbkdf2_sha256"` named explicitly, so a later change of Django's default hasher cannot break the agent's offline check. Common passwords are refused through `validate_password`. The effective-config display drops the hash.
  - **Retention:** recordings can never be kept longer than everything else.
  - **Restoring a revoked PC:** needs a free seat. Enrolment already enforces the seat limit, and restore must not get round it.
  - **New token page:** the raw token is rendered in the POST response, not after a redirect, so it is never stored anywhere to show again. A browser refresh would re-POST and issue a second token; browsers warn about that.
  - **Copy button:** uses `navigator.clipboard` only in a secure context. Over plain http it selects the text instead.
  - **Self-protection:** nobody can reset their own 2FA from the users page. This prevents an accidental lock-out and stops a stolen verified session from re-enrolling a new authenticator. Deactivation needs no extra session handling: Django's auth backend refuses inactive users, and a test checks it.
  - **Forgot password:**
    - Over the IP limit gets a 429 page. Over the email limit is dropped silently. Neither reveals whether the address exists.
    - Links go to any active user, including invitees who never set a password, so an expired invitation can be renewed this way.
    - Unknown addresses write no audit row, so the log cannot be flooded.
  - **Invites:**
    - An address already used in another company is refused with "already has an Argus account". Emails are globally unique, so this cannot be avoided, and only admins see it.
    - A failed invitation email keeps the account and shows a warning.
  - **Audit extras:** `audit()` gained `actor=` and `company=`. Without them, the set-password row (nobody signed in) and console rows (no company chosen) would lose their user or company.
  - **Audit CSV:** stops at the newest row that existed before the export, so its own `report_export` row is not in it. Its filters are nested under `filters` because `action` is a parameter name of `audit()`.
  - **Row counts:** tables the planner estimates at 100 000 rows or more show `pg_class.reltuples`, marked "about", so the page never runs a slow `count(*)`.
  - **PDF:** the URL fetcher refuses everything. Apps & websites show the top 15 per group, and attendance is cut at 2000 rows with a note, while the CSV has everything. The `.stack` card CSS is not loaded in the PDF.
  - **Console:** built in the `dashboard` app with the same app shell. The topbar company name is blank when no company is chosen.
  - **Isolation suite:** report exports and the console have their own tables (`REPORT_EXPORTS`, `SUPER_URLS`). The `ADMIN_URLS` table now builds any object kind through `admin_object_url(name, make)`.
- **Known limits:**
  - Agents pick up capture, stealth and uninstall-password changes on their next `GET /api/agent/config`. A WebSocket push comes with Plan 7.
  - The forgot-password form still takes a little longer when the address exists (it sends an email). The page and the redirect are the same; the timing difference is not hidden.
  - The PDF is built in the request. A 92-day attendance PDF for a larger company could take a few seconds; the 2000-row cap (attendance, or apps plus websites) bounds it.
  - The per-email forgot-password limit (5 per hour) can be used up by anyone who knows a user's address, which delays that user's reset emails for up to an hour. Nothing is revealed about whether the address exists. Accepted for now.

---

## Review fixes

Done after Task 14, one commit per fix. Each fix started with a failing test. Suite: 1055 → 1090, no `F` or `E`. No migrations.

- **I1. Row bounds.** `reports.cut_rows(query, data, limit)` cuts attendance rows, or app plus website rows together. When both lists must be cut, each keeps at least half of the limit unless the other needs less. The PDF uses `MAX_PDF_ROWS` (2000) and the page `MAX_PAGE_ROWS` (2000). Both show "Only the first 2000 rows … Download the CSV for all of them." The CSV is never cut.
- **I2. Same-named employees.** `ProductivityRow` and `UsageRow` carry `group_id`, and `AttendanceRow` carries `employee_id`. The apps template regroups on `group_id`. `reports.employee_labels(employees)` runs over the viewer's scope. It labels a shared name "Rahim (Pharmacy)", or "Rahim #12" with no department, and adds `#id` when the department is shared as well. Department names are unique per company, so department groups need no label. Every CSV has an `Employee ID` or `Department ID` column after the name. The total row leaves it empty.
- **I3. Health page.** `ops.storage_watch.check_storage` caches `{used_bytes, ratio, at}` under `argus:storage-usage` for 24 h. `analytics.rollup.rollup_recent` caches its finish time under `argus:last-rollup` with no timeout. The page reads both and shows "Not measured yet" or "Never" when they are missing. A test checks that the page runs no `SUM(` or `MAX(`.
- **M1.** `ArgusPasswordResetConfirmView.get_user()` returns None for an inactive user. Django's token hash does not include `is_active`, so a link would otherwise outlive a deactivation.
- **M2.** The CSV writer uses `csv.QUOTE_ALL`. The BOM and `safe_cell` stay.
- **M4.**
  - `analytics.dirty.mark_pairs(company, pairs)` upserts every `(employee, date)` in one `INSERT … ON CONFLICT` that rotates the token. `mark_dates` and `mark_recent_days_dirty` both use it.
  - A department rule marks only that department's employees. A company rule marks everyone. An edit that moves a rule marks both departments, or everyone if either side is the whole company.
  - `analytics.tasks.rollup_recent` takes `cache.add("argus:rollup-recent-lock", 1, 30 min)` and releases it in `finally`. An overlapping beat returns None.
- **M5.** On the edit form the time zone help text says that existing daily summaries will be recomputed for the last 31 days. A save that changes the zone calls `mark_recent_days_dirty(company, every_day=True)`. That marks every day of the 31-day window, in the new zone, for each employee with a summary in it. A day without a summary may now have activity, and a day with one may now have none.
- **M6.** Windows accounts: with 50 active employees or fewer, each row keeps its own `<select>`. With more, the page renders one `<datalist>` of "Name #id" and one text box per row. The server takes an id, a trailing `#id`, or a typed name that matches exactly one active employee in scope (ignoring case). Anything else gets "Pick an employee from the list" and changes nothing. This works without JS. A test checks the option count does not grow with the number of accounts.
- **Seat race.** Restoring a PC checks the seat limit inside `transaction.atomic()`, after `Company.objects.select_for_update()`, as enrolment does.
- **Decisions:**
  - Same-name labels are worked out within the viewer's scope. A namesake the viewer cannot see adds no suffix.
  - Every report CSV gets the id column, not only apps & websites.
  - A time zone change marks only employees who have a summary in the window, not every employee. Marking someone with no activity would only write empty summaries, and those would bring inactive employees back into reports.
  - A typed name that matches nobody now redirects with an error. It used to be a 404 for anything that was not an id.
