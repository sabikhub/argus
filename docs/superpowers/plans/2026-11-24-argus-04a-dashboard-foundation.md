# Argus Plan 4a: Dashboard Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A secure, mobile-first web dashboard at `/app/`. It covers email/password sign-in with lockout, required TOTP 2FA for admins, audit logging, super-admin company switching, an overview page, an employee list, and employee detail tabs (Timeline, Activity, Screenshots).

**Architecture:**
- A new `audit` app holds the append-only `AuditLog` and the `audit(request, action, target, **extra)` helper. The client IP comes from `REMOTE_ADDR`, and `X-Forwarded-For` is trusted only from configured proxies.
- A new `dashboard` app holds the HTML views. One middleware, `DashboardAccessMiddleware`, gates every view in the `dashboard` URL namespace in this order: signed in, then the second factor, then a company context. It sets `request.company` and activates the company time zone.
- Every tenant query goes through `dashboard/scoping.py` (`scoped()` / `get_scoped_or_404()` = `scope_for_user(qs, user).filter(company=request.company)`), so an out-of-scope object is a 404.
- Views stay thin. The numbers come from small, unit-tested modules in `dashboard/services/`.
- Templates are plain Django templates plus HTMX 2.0.11, vendored. CSS and JS are hand-written, there is no build step, and whitenoise serves the static files.

**Tech Stack:** Django 5.2, django-otp 1.7 (`otp_totp`, `otp_static`), django-axes 9.1, qrcode 8.2 (SVG, no Pillow), whitenoise 6.12, HTMX 2.0.11, PostgreSQL 16, pytest-django. Everything runs inside Docker; never use the host Python.

---

## Conventions (read once)

- **Run all commands from `server/`.** The full-suite command is:
  `docker compose -f docker-compose.dev.yml run --rm web sh -c "python manage.py makemigrations --check --dry-run && python manage.py check && pytest -q"`
  For a single file: `docker compose -f docker-compose.dev.yml run --rm web pytest -q path/to/test.py`
- **Dependencies:** after changing `requirements*.txt`, rebuild the images with `docker compose -f docker-compose.dev.yml build web worker beat`. All three services build from the same Dockerfile.
- **Migrations:** create them with `docker compose -f docker-compose.dev.yml run --rm web python manage.py makemigrations <app>`. Never hand-write schema SQL.
- **Docker:** Docker Desktop must be running. If `docker info` fails, run `open -a Docker` and wait about 20 s.
- **Tenant data:** dashboard code never calls `Model.objects` for tenant rows without going through `dashboard.scoping.scoped()` or `get_scoped_or_404()`. An object outside the viewer's scope is a **404**, never a 403.
- **i18n:** every user-facing string goes through `{% translate %}` / `{% blocktranslate %}` in templates and `gettext` / `gettext_lazy` in Python. Numbers placed into inline `style` attributes use `|unlocalize`.
- **Existing fixtures** (`server/conftest.py`): `company` (Este Medical, `Asia/Dhaka`), `other_company`, `device`, `agent`, `s3`, `agent_session`. This plan adds dashboard fixtures in `server/dashboard/tests/conftest.py`.
- **Commits:** one per task. Each message ends with a blank line and then `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- **Never deploy from here.** Deployment commands go to the user to paste into SSH (see "Deploy notes" at the end).

## File map

| File | Responsibility |
|---|---|
| `requirements.txt` (modify) | django-otp, qrcode, django-axes, whitenoise |
| `argus/settings.py` (modify) | apps, middleware, auth backends, axes, cookies/session, static storage, trusted proxies |
| `argus/urls.py` (modify) | mount `/app/`; admin site requires OTP |
| `conftest.py` (modify) | plain static storage in tests |
| `audit/models.py`, `audit/ip.py`, `audit/log.py`, `audit/admin.py` (new app) | `AuditLog`, `client_ip()`, `audit()`, read-only admin |
| `dashboard/access.py` | view markers: `public`, `otp_step`, `no_company` |
| `dashboard/middleware.py` | `DashboardAccessMiddleware`: login, 2FA, company, time zone |
| `dashboard/scoping.py` | `resolve_company`, `set_company`, `scoped`, `get_scoped_or_404`, `departments_for` |
| `dashboard/forms.py` | `TokenForm` |
| `dashboard/signals.py` | keep `User.otp_enabled` in sync with TOTP devices |
| `dashboard/services/twofactor.py` | pending device, QR SVG, confirm, backup codes, verify |
| `dashboard/services/days.py` | `local_today`, `parse_day` |
| `dashboard/services/presence.py` | online / idle / offline + current app |
| `dashboard/services/durations.py` | `Row`, `with_shares`, `durations_by` (app/domain seconds) |
| `dashboard/services/overview.py` | day totals, merged top apps, recent alerts |
| `dashboard/services/timeline.py` | `Segment`, `Timeline`, `build_timeline`, `day_timeline` |
| `dashboard/services/employees.py` | `EmployeeRow`, `productivity`, `employee_rows` |
| `dashboard/views/auth.py`, `twofactor.py`, `company.py`, `overview.py`, `employees.py`, `media.py` | thin views |
| `dashboard/urls.py` | `app_name = "dashboard"` |
| `dashboard/templatetags/argus_tags.py` | `hm`, `pct`, `minutes` filters |
| `dashboard/static/dashboard/argus.css`, `argus.js`, `htmx-2.0.11.min.js` | styles, behaviour, vendored HTMX |
| `dashboard/templates/dashboard/…` | base, auth pages, app shell, overview, employees, detail tabs, partials |
| `dashboard/tests/…` | `conftest.py`, `helpers.py`, one test module per area, `test_isolation.py` |

URL map when the plan is done (all under `/app/`):

| Name | Path | Notes |
|---|---|---|
| `dashboard:login` | `login` | public |
| `dashboard:logout` | `logout` | POST only |
| `dashboard:otp_setup` | `2fa/setup` | before second factor |
| `dashboard:otp_verify` | `2fa/verify` | before second factor |
| `dashboard:switch_company` | `switch-company` | super admin only, else 404 |
| `dashboard:overview` | `` | |
| `dashboard:overview_partial` | `partials/overview` | HTMX, every 30 s |
| `dashboard:employees` | `employees` | HTMX department filter |
| `dashboard:employee_timeline` | `employees/<pk>/` | `?date=YYYY-MM-DD` |
| `dashboard:employee_activity` | `employees/<pk>/activity` | |
| `dashboard:employee_screenshots` | `employees/<pk>/screenshots` | |
| `dashboard:screenshot_media` | `media/screenshot/<pk>` | audit + 302 to presigned URL |

---

### Task 1: Dependencies and security settings

**Files:**
- Modify: `server/requirements.txt`
- Modify: `server/argus/settings.py`
- Modify: `server/conftest.py`
- Test: `server/argus/tests/test_security_settings.py`

- [ ] **Step 1: Write the failing test** (`argus/tests/test_security_settings.py`)

```python
from datetime import timedelta

from django.conf import settings

import argus.settings as raw


def test_session_and_csrf_cookies_are_hardened():
    assert settings.SESSION_COOKIE_AGE == 12 * 60 * 60
    assert settings.SESSION_COOKIE_HTTPONLY is True
    assert settings.CSRF_COOKIE_HTTPONLY is True
    assert settings.SESSION_COOKIE_SAMESITE == "Lax"
    assert settings.CSRF_COOKIE_SAMESITE == "Lax"
    # pytest-django flips settings.DEBUG at runtime, so check the values as computed at import.
    assert raw.SESSION_COOKIE_SECURE is (not raw.DEBUG)
    assert raw.CSRF_COOKIE_SECURE is (not raw.DEBUG)
    assert settings.ARGUS_PUBLIC_BASE_URL in settings.CSRF_TRUSTED_ORIGINS


def test_login_throttling_uses_axes_by_username_and_ip():
    assert settings.AUTHENTICATION_BACKENDS == [
        "axes.backends.AxesStandaloneBackend",
        "django.contrib.auth.backends.ModelBackend",
    ]
    assert settings.AXES_FAILURE_LIMIT == 5
    assert settings.AXES_COOLOFF_TIME == timedelta(minutes=30)
    assert settings.AXES_LOCKOUT_PARAMETERS == [["username", "ip_address"]]
    assert settings.AXES_RESET_ON_SUCCESS is True
    assert settings.MIDDLEWARE[-1] == "axes.middleware.AxesMiddleware"


def test_otp_and_static_files_are_wired():
    for app in ("django_otp", "django_otp.plugins.otp_totp", "django_otp.plugins.otp_static", "axes"):
        assert app in settings.INSTALLED_APPS
    assert settings.INSTALLED_APPS.index("whitenoise.runserver_nostatic") < settings.INSTALLED_APPS.index(
        "django.contrib.staticfiles"
    )
    mw = settings.MIDDLEWARE
    assert mw[1] == "whitenoise.middleware.WhiteNoiseMiddleware"
    assert mw.index("django_otp.middleware.OTPMiddleware") == mw.index(
        "django.contrib.auth.middleware.AuthenticationMiddleware"
    ) + 1
    assert settings.OTP_TOTP_ISSUER == "Argus"
```

- [ ] **Step 2: Run it and check it fails**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q argus/tests/test_security_settings.py`
Expected: FAIL (`AttributeError: 'Settings' object has no attribute 'AXES_FAILURE_LIMIT'` or similar).

- [ ] **Step 3: Add the dependencies**

Append to `server/requirements.txt`. These versions were checked with `pip index versions` in the web container on 2026-11-24. All support Django 5.2.

```text
django-otp>=1.7.5,<2
qrcode>=8.2,<9
django-axes>=9.1,<10
whitenoise>=6.12,<7
```

`qrcode` is used only with its SVG image factory, so Pillow is not needed. `django-axes` has no extra dependencies: we give it our own IP function in Task 2 instead of `django-ipware`.

- [ ] **Step 4: Rebuild the images**

Run: `docker compose -f docker-compose.dev.yml build web worker beat`
Expected: the build finishes and the pip step installs the four packages.

- [ ] **Step 5: Update `argus/settings.py`**

Add `from datetime import timedelta` below `import os`.

Replace `INSTALLED_APPS` with:

```python
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "whitenoise.runserver_nostatic",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    "rest_framework",
    "django_otp",
    "django_otp.plugins.otp_totp",
    "django_otp.plugins.otp_static",
    "axes",
    "companies",
    "accounts",
    "monitoring",
    "devices",
    "capture",
    "analytics",
    "ops",
    "alerts",
]
```

Replace `MIDDLEWARE` with:

```python
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django_otp.middleware.OTPMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # AxesMiddleware must stay last (django-axes docs).
    "axes.middleware.AxesMiddleware",
]
```

Append to the end of the file:

```python
# Dashboard sessions and cookies (spec §7). Cookies are Secure whenever DEBUG is off.
SESSION_COOKIE_AGE = 12 * 60 * 60
SESSION_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
# Behind Caddy the request reaches Django as plain HTTP; the browser's Origin is the public https URL.
CSRF_TRUSTED_ORIGINS = [ARGUS_PUBLIC_BASE_URL]

# Login throttling (django-axes): lock a username+IP pair for 30 minutes after 5 failures.
AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]
AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = timedelta(minutes=30)
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]
AXES_RESET_ON_SUCCESS = True

# Two-factor authentication: label shown in authenticator apps.
OTP_TOTP_ISSUER = "Argus"

# Static files are served by whitenoise. Production runs collectstatic, which builds the hashed manifest.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        if DEBUG
        else "whitenoise.storage.CompressedManifestStaticFilesStorage"
    },
}
```

- [ ] **Step 6: Use plain static storage in tests**

Tests never run `collectstatic`, so the manifest storage would fail on `{% static %}` whatever `DJANGO_DEBUG` is. Append to `server/conftest.py`:

```python
@pytest.fixture(autouse=True)
def _plain_static_storage(settings):
    """Templates use {% static %}; the manifest storage needs collectstatic, which tests never run."""
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
```

- [ ] **Step 7: Run the test and check it passes**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q argus/tests/test_security_settings.py`
Expected: 3 passed.

- [ ] **Step 8: Run the full suite**

Run: `docker compose -f docker-compose.dev.yml run --rm web sh -c "python manage.py makemigrations --check --dry-run && python manage.py check && pytest -q"`
Expected: `No changes detected`, `System check identified no issues`, and all tests pass (the axes and otp migrations come from the packages).

- [ ] **Step 9: Commit**

```bash
git add server/requirements.txt server/argus/settings.py server/conftest.py server/argus/tests/test_security_settings.py
git commit -m "build(server): add django-otp, django-axes, qrcode, whitenoise; harden session settings

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: `audit` app

**Files:**
- Create: `server/audit/__init__.py`, `apps.py`, `ip.py`, `models.py`, `log.py`, `admin.py`, `migrations/__init__.py`
- Create: `server/audit/tests/__init__.py`, `test_ip.py`, `test_log.py`
- Modify: `server/argus/settings.py`

- [ ] **Step 1: Write the failing tests**

`audit/tests/__init__.py`: empty file.

`audit/tests/test_ip.py`:

```python
from audit.ip import client_ip


def req(rf, remote, forwarded=None):
    meta = {"REMOTE_ADDR": remote}
    if forwarded is not None:
        meta["HTTP_X_FORWARDED_FOR"] = forwarded
    return rf.get("/", **meta)


def test_remote_addr_when_no_proxy_is_trusted(rf, settings):
    settings.ARGUS_TRUSTED_PROXIES = []
    assert client_ip(req(rf, "203.0.113.7", "1.2.3.4")) == "203.0.113.7"


def test_forwarded_for_from_an_untrusted_peer_is_ignored(rf, settings):
    settings.ARGUS_TRUSTED_PROXIES = ["172.18.0.5"]
    assert client_ip(req(rf, "203.0.113.7", "1.2.3.4")) == "203.0.113.7"


def test_trusted_proxy_gives_the_rightmost_untrusted_hop(rf, settings):
    settings.ARGUS_TRUSTED_PROXIES = ["172.18.0.0/16"]
    # A client can prepend anything; only the hop the proxy itself appended counts.
    assert client_ip(req(rf, "172.18.0.5", "6.6.6.6, 198.51.100.4")) == "198.51.100.4"
    assert client_ip(req(rf, "172.18.0.5", "198.51.100.4, 172.18.0.9")) == "198.51.100.4"


def test_trusted_proxy_without_a_usable_header_falls_back_to_the_proxy(rf, settings):
    settings.ARGUS_TRUSTED_PROXIES = ["172.18.0.5"]
    assert client_ip(req(rf, "172.18.0.5")) == "172.18.0.5"
    assert client_ip(req(rf, "172.18.0.5", "not-an-ip")) == "172.18.0.5"


def test_missing_remote_addr(rf):
    request = rf.get("/")
    del request.META["REMOTE_ADDR"]
    assert client_ip(request) is None
```

`audit/tests/test_log.py`:

```python
import pytest
from django.contrib import admin
from django.contrib.auth.models import AnonymousUser

from accounts.models import Role, User
from audit.log import audit
from audit.models import AuditLog

pytestmark = pytest.mark.django_db


def test_audit_records_user_company_ip_target_and_extra(rf, company):
    user = User.objects.create_user("a@este.test", "pw-1234567!", role=Role.COMPANY_ADMIN, company=company)
    request = rf.get("/", REMOTE_ADDR="203.0.113.7")
    request.user = user
    row = audit(request, AuditLog.Action.SCREENSHOT_VIEW, target="screenshot:7", employee=3)
    row.refresh_from_db()
    assert row.user == user
    assert row.company == company
    assert row.ip == "203.0.113.7"
    assert row.target == "screenshot:7"
    assert row.extra == {"employee": 3}
    assert row.at is not None


def test_request_company_wins_over_the_users_company(rf, other_company):
    root = User.objects.create_superuser("root@nexity.test", "pw-1234567!")
    request = rf.get("/")
    request.user = root
    request.company = other_company
    assert audit(request, AuditLog.Action.COMPANY_SWITCH).company == other_company


def test_anonymous_request_has_no_user_or_company(rf):
    request = rf.get("/")
    request.user = AnonymousUser()
    row = audit(request, AuditLog.Action.LOGIN, target="x")
    assert row.user is None and row.company is None


def test_admin_is_append_only(rf):
    model_admin = admin.site._registry[AuditLog]
    request = rf.get("/admin/")
    request.user = User.objects.create_superuser("root@nexity.test", "pw-1234567!")
    assert model_admin.has_view_permission(request)
    assert not model_admin.has_add_permission(request)
    assert not model_admin.has_change_permission(request)
    assert not model_admin.has_delete_permission(request)
```

- [ ] **Step 2: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q audit`
Expected: FAIL (`ModuleNotFoundError: No module named 'audit'`).

- [ ] **Step 3: Implement the app**

`audit/__init__.py` and `audit/migrations/__init__.py`: empty files.

`audit/apps.py`:

```python
from django.apps import AppConfig


class AuditConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "audit"
```

`audit/ip.py`:

```python
import ipaddress

from django.conf import settings


def _parse(value):
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def _trusted_networks():
    return [ipaddress.ip_network(p, strict=False) for p in settings.ARGUS_TRUSTED_PROXIES]


def client_ip(request):
    """The client IP for audit rows and login throttling (also AXES_CLIENT_IP_CALLABLE).

    REMOTE_ADDR, unless the peer is a configured trusted proxy (Caddy). Then it is the right-most
    X-Forwarded-For hop that is not itself a trusted proxy. X-Forwarded-For from anyone else is ignored,
    because a client can put anything in it.
    """
    remote = _parse(request.META.get("REMOTE_ADDR") or "")
    if remote is None:
        return None
    networks = _trusted_networks()
    if not any(remote in n for n in networks):
        return str(remote)
    hops = [h for h in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if h.strip()]
    for hop in reversed(hops):
        ip = _parse(hop)
        if ip is None:
            break
        if not any(ip in n for n in networks):
            return str(ip)
    return str(remote)
```

`audit/models.py`:

```python
from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class AuditLog(models.Model):
    """Append-only record of security-relevant dashboard actions (spec §7).

    Not a TenantModel: company is empty for super-admin actions taken before a company is chosen.
    Rows outlive deleted users and companies (SET_NULL), so the trail is never silently cut.
    """

    class Action(models.TextChoices):
        LOGIN = "login", _("Signed in")
        LOGOUT = "logout", _("Signed out")
        OTP_SETUP = "otp_setup", _("Set up two-factor authentication")
        OTP_VERIFY_FAILED = "otp_verify_failed", _("Two-factor code rejected")
        SCREENSHOT_VIEW = "screenshot_view", _("Viewed a screenshot")
        COMPANY_SWITCH = "company_switch", _("Switched company")

    company = models.ForeignKey(
        "companies.Company", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    action = models.CharField(max_length=32, choices=Action.choices)
    target = models.CharField(max_length=255, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    at = models.DateTimeField(default=timezone.now, editable=False)
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-at"]
        indexes = [models.Index(fields=["company", "-at"], name="audit_company_recent")]

    def __str__(self):
        return f"{self.at:%Y-%m-%d %H:%M} {self.action} {self.target}"
```

`audit/log.py`:

```python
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
```

`audit/admin.py`:

```python
from django.contrib import admin

from audit.models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    """Read-only: audit rows are never added, edited or deleted by hand."""

    list_display = ("at", "action", "user", "company", "target", "ip")
    list_filter = ("action", "company")
    search_fields = ("target", "user__email")
    date_hierarchy = "at"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
```

- [ ] **Step 4: Register the app and the IP settings**

In `argus/settings.py`, add `"audit",` to `INSTALLED_APPS` after `"alerts",`. Append to the end of the file:

```python
# Proxies (IPs or CIDRs, comma-separated) whose X-Forwarded-For is trusted: Caddy's address in production.
# Empty means X-Forwarded-For is never trusted and REMOTE_ADDR is the client.
ARGUS_TRUSTED_PROXIES = [p.strip() for p in os.environ.get("ARGUS_TRUSTED_PROXIES", "").split(",") if p.strip()]
AXES_CLIENT_IP_CALLABLE = "audit.ip.client_ip"
```

- [ ] **Step 5: Create the migration**

Run: `docker compose -f docker-compose.dev.yml run --rm web python manage.py makemigrations audit`
Expected: `audit/migrations/0001_initial.py` with `Create model AuditLog`.

- [ ] **Step 6: Run the tests and check they pass**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q audit`
Expected: 9 passed.

- [ ] **Step 7: Run the full suite** (the command from Conventions). Expected: all pass, no missing migrations.

- [ ] **Step 8: Commit**

```bash
git add server/audit server/argus/settings.py
git commit -m "feat(audit): append-only AuditLog, audit() helper and proxy-aware client_ip

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Dashboard app, static assets, base template, template filters

**Files:**
- Create: `server/dashboard/__init__.py`, `apps.py`
- Create: `server/dashboard/static/dashboard/htmx-2.0.11.min.js` (downloaded), `argus.css`, `argus.js`
- Create: `server/dashboard/templates/dashboard/base.html`
- Create: `server/dashboard/templatetags/__init__.py`, `argus_tags.py`
- Create: `server/dashboard/tests/__init__.py`, `test_assets.py`
- Modify: `server/argus/settings.py`

- [ ] **Step 1: Write the failing tests**

`dashboard/tests/__init__.py`: empty file.

`dashboard/tests/test_assets.py`:

```python
import hashlib
from datetime import timedelta

from django.contrib.staticfiles import finders
from django.template.loader import render_to_string

from dashboard.templatetags.argus_tags import hm, minutes, pct

HTMX = "dashboard/htmx-2.0.11.min.js"
HTMX_SHA256 = "d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717"
VIEWPORT = '<meta name="viewport" content="width=device-width, initial-scale=1">'


def test_static_assets_are_vendored():
    for name in ("dashboard/argus.css", "dashboard/argus.js", HTMX):
        assert finders.find(name), name


def test_htmx_is_the_pinned_build():
    with open(finders.find(HTMX), "rb") as fh:
        assert hashlib.sha256(fh.read()).hexdigest() == HTMX_SHA256


def test_css_has_tokens_dark_mode_and_card_tables():
    with open(finders.find("dashboard/argus.css"), encoding="utf-8") as fh:
        css = fh.read()
    assert ":root {" in css
    assert "@media (prefers-color-scheme: dark)" in css
    assert "@media (max-width: 767.98px)" in css
    assert "content: attr(data-label)" in css


def test_base_template_has_viewport_and_only_local_assets():
    html = render_to_string("dashboard/base.html")
    assert VIEWPORT in html
    assert 'src="/static/dashboard/htmx-2.0.11.min.js"' in html
    assert 'href="/static/dashboard/argus.css"' in html
    assert "https://" not in html


def test_hm_filter():
    assert hm(None) == "0m"
    assert hm(-5) == "0m"
    assert hm(59) == "0m"
    assert hm(720) == "12m"
    assert hm(3600) == "1h 00m"
    assert hm(11100) == "3h 05m"


def test_pct_filter():
    assert pct(None) == "—"
    assert pct(0) == "0%"
    assert pct(49.6) == "50%"


def test_minutes_filter():
    assert minutes(timedelta(minutes=30)) == 30
```

- [ ] **Step 2: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_assets.py`
Expected: FAIL (`ModuleNotFoundError: No module named 'dashboard'`).

- [ ] **Step 3: Create the app and register it**

`dashboard/__init__.py` and `dashboard/templatetags/__init__.py`: empty files.

`dashboard/apps.py`:

```python
from django.apps import AppConfig


class DashboardConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "dashboard"
```

In `argus/settings.py`, add `"dashboard",` to `INSTALLED_APPS` after `"audit",`.

- [ ] **Step 4: Vendor HTMX 2.0.11**

Run (from `server/`): `mkdir -p dashboard/static/dashboard && curl -fsSL -o dashboard/static/dashboard/htmx-2.0.11.min.js https://cdn.jsdelivr.net/npm/htmx.org@2.0.11/dist/htmx.min.js && shasum -a 256 dashboard/static/dashboard/htmx-2.0.11.min.js`
Expected: `d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717  dashboard/static/dashboard/htmx-2.0.11.min.js` (52182 bytes). If the hash differs, stop: do not commit an unverified file.

- [ ] **Step 5: Write `dashboard/static/dashboard/argus.css`**

```css
/* Argus dashboard. Mobile first: base rules are for phones; the 768px block adds the desktop layout. */

:root {
  --bg: #f5f6f8;
  --surface: #ffffff;
  --surface-2: #eef0f3;
  --text: #16202a;
  --muted: #5b6676;
  --border: #dce0e6;
  --accent: #2f5bea;
  --accent-text: #ffffff;
  --danger: #c43c3c;
  --focus: #2f5bea;
  --productive: #1f9d6b;
  --unproductive: #d4544f;
  --neutral: #8a94a3;
  --idle: #dfa22a;
  --online: #1f9d6b;
  --away: #dfa22a;
  --offline: #9aa3af;
  --sev-low: #8a94a3;
  --sev-medium: #dfa22a;
  --sev-high: #d4544f;
  --radius: 10px;
  --radius-sm: 6px;
  --gutter: 16px;
  --tap: 44px;
  --sidebar: 232px;
  --shadow: 0 1px 2px rgb(16 24 40 / 0.05), 0 1px 3px rgb(16 24 40 / 0.07);
  --font: system-ui, -apple-system, "Segoe UI", Roboto, "Noto Sans Bengali", sans-serif;
  --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  color-scheme: light;
}

@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0e1318;
    --surface: #161c23;
    --surface-2: #1f2730;
    --text: #e5e9ee;
    --muted: #9ba5b3;
    --border: #2a3340;
    --accent: #7090ff;
    --accent-text: #0b1020;
    --danger: #ff7a7a;
    --focus: #94abff;
    --productive: #35c48c;
    --unproductive: #ff7a74;
    --neutral: #7d8897;
    --idle: #f1b440;
    --online: #35c48c;
    --away: #f1b440;
    --offline: #687180;
    --sev-low: #7d8897;
    --sev-medium: #f1b440;
    --sev-high: #ff7a74;
    --shadow: none;
    color-scheme: dark;
  }
}

*, *::before, *::after { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body { margin: 0; background: var(--bg); color: var(--text); font: 16px/1.5 var(--font); overflow-x: hidden; }
img, svg { max-width: 100%; height: auto; }
a { color: var(--accent); }
h1, h2 { margin: 0 0 0.5rem; line-height: 1.25; }
h1 { font-size: 1.375rem; }
h2 { font-size: 1.0625rem; }
p { margin: 0 0 1rem; }
:focus-visible { outline: 2px solid var(--focus); outline-offset: 2px; }
.visually-hidden { position: absolute !important; width: 1px; height: 1px; margin: -1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; border: 0; }
.muted { color: var(--muted); }

/* Buttons and form controls. Inputs stay at 16px so iOS does not zoom on focus. */
.btn { display: inline-flex; align-items: center; justify-content: center; gap: 0.4rem; min-width: var(--tap); min-height: var(--tap); padding: 0 1rem; border: 1px solid var(--border); border-radius: var(--radius-sm); background: var(--surface); color: var(--text); font: inherit; font-weight: 500; text-decoration: none; cursor: pointer; }
.btn:hover { background: var(--surface-2); }
.btn-primary { border-color: var(--accent); background: var(--accent); color: var(--accent-text); }
.btn-primary:hover { background: var(--accent); filter: brightness(1.08); }
.btn-block { width: 100%; }
.btn[aria-disabled="true"] { opacity: 0.4; pointer-events: none; }
.field { display: grid; gap: 0.35rem; margin-bottom: 1rem; }
.field label { font-size: 0.9375rem; font-weight: 500; }
input[type="text"], input[type="email"], input[type="password"], input[type="date"], select {
  width: 100%; min-height: var(--tap); padding: 0 0.75rem; border: 1px solid var(--border); border-radius: var(--radius-sm);
  background: var(--surface); color: var(--text); font: inherit;
}
.errors { margin: 0 0 1rem; padding: 0.625rem 0.875rem; border-radius: var(--radius-sm); background: color-mix(in srgb, var(--danger) 12%, transparent); color: var(--danger); list-style: none; }
.field .errors { margin: 0; }

/* Sign-in and other single-card pages */
.auth { display: grid; place-items: center; min-height: 100vh; min-height: 100dvh; padding: var(--gutter); }
.auth-card { width: 100%; max-width: 400px; padding: 1.5rem var(--gutter); border: 1px solid var(--border); border-radius: var(--radius); background: var(--surface); box-shadow: var(--shadow); }
.auth-card form + form { margin-top: 0.75rem; }
.brand { display: inline-flex; align-items: center; gap: 0.5rem; min-height: var(--tap); color: var(--text); font-size: 1.0625rem; font-weight: 700; text-decoration: none; }
.brand-mark { display: grid; place-items: center; width: 28px; height: 28px; border-radius: 8px; background: var(--accent); color: var(--accent-text); font-size: 0.875rem; }
.qr { width: 200px; margin: 0 auto 1rem; padding: 12px; border-radius: var(--radius-sm); background: #fff; }
.qr svg { display: block; width: 100%; height: auto; }
.secret { padding: 0.5rem 0.75rem; border-radius: var(--radius-sm); background: var(--surface-2); font-family: var(--mono); letter-spacing: 0.06em; overflow-wrap: anywhere; }
.codes { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0.5rem; margin: 0 0 1rem; padding: 0; font-family: var(--mono); list-style: none; }
.codes li { padding: 0.5rem; border-radius: var(--radius-sm); background: var(--surface-2); text-align: center; }
.company-list { display: grid; gap: 0.5rem; margin: 0 0 1rem; padding: 0; list-style: none; }

/* App shell: top bar, and a sidebar that is off-canvas on phones */
.topbar { position: sticky; top: 0; z-index: 20; display: flex; align-items: center; gap: 0.5rem; min-height: 56px; padding: 0 var(--gutter); border-bottom: 1px solid var(--border); background: var(--surface); }
.topbar .company { min-width: 0; margin-left: auto; overflow: hidden; font-weight: 600; text-overflow: ellipsis; white-space: nowrap; }
.nav-toggle { padding: 0; }
.nav-toggle svg { width: 22px; height: 22px; }
.sidebar { position: fixed; inset: 0 auto 0 0; z-index: 40; display: flex; flex-direction: column; gap: 1rem; width: min(84vw, var(--sidebar)); padding: 0.5rem 1rem 1rem; overflow-y: auto; border-right: 1px solid var(--border); background: var(--surface); transform: translateX(-100%); visibility: hidden; transition: transform 0.2s ease, visibility 0.2s; }
.nav-open .sidebar { transform: none; visibility: visible; }
.scrim { position: fixed; inset: 0; z-index: 30; display: none; padding: 0; border: 0; background: rgb(0 0 0 / 0.45); }
.nav-open .scrim { display: block; }
.nav { display: grid; gap: 0.25rem; }
.nav a { display: flex; align-items: center; min-height: var(--tap); padding: 0 0.75rem; border-radius: var(--radius-sm); color: var(--text); font-weight: 500; text-decoration: none; }
.nav a:hover { background: var(--surface-2); }
.nav a[aria-current="page"] { background: color-mix(in srgb, var(--accent) 14%, transparent); color: var(--accent); }
.account { display: grid; gap: 0.5rem; margin-top: auto; padding-top: 1rem; border-top: 1px solid var(--border); font-size: 0.9375rem; }
.account a { display: flex; align-items: center; min-height: var(--tap); }
.who { overflow-wrap: anywhere; }
.main { max-width: 1200px; margin: 0 auto; padding: var(--gutter); }
.page-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 0.75rem; margin-bottom: 1rem; }
.page-head h1 { margin: 0; }
@media (max-width: 767.98px) { body.nav-open { overflow: hidden; } }
@media (prefers-reduced-motion: reduce) { .sidebar { transition: none; } }

/* Cards, stats, tiles */
.card { min-width: 0; padding: 1rem; border: 1px solid var(--border); border-radius: var(--radius); background: var(--surface); box-shadow: var(--shadow); }
.section { margin-bottom: var(--gutter); }
.grid { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--gutter); }
.stats { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0.75rem; }
.stat { display: grid; gap: 0.25rem; padding: 0.875rem; }
.stat .label { display: flex; align-items: center; gap: 0.4rem; color: var(--muted); font-size: 0.875rem; }
.stat .value { font-size: 1.375rem; font-weight: 650; font-variant-numeric: tabular-nums; }
.tiles { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 220px), 1fr)); gap: 0.75rem; margin: 0; padding: 0; list-style: none; }
.tile { display: grid; grid-template-columns: minmax(0, 1fr); gap: 0.25rem; padding: 0.875rem; color: inherit; text-decoration: none; }
.tile:hover { border-color: var(--accent); }
.tile .name { display: flex; align-items: center; gap: 0.5rem; font-weight: 600; }
.tile .now { overflow: hidden; color: var(--muted); font-size: 0.875rem; text-overflow: ellipsis; white-space: nowrap; }
.empty { margin: 0; padding: 0.5rem 0; color: var(--muted); }

/* Status dots, category swatches, badges */
.dot { display: inline-block; flex: none; width: 0.625rem; height: 0.625rem; border-radius: 50%; background: var(--offline); }
.dot-online { background: var(--online); }
.dot-idle { background: var(--away); }
.cat-productive { --c: var(--productive); }
.cat-unproductive { --c: var(--unproductive); }
.cat-neutral { --c: var(--neutral); }
.cat-idle { --c: var(--idle); }
.sev-low { --c: var(--sev-low); }
.sev-medium { --c: var(--sev-medium); }
.sev-high { --c: var(--sev-high); }
.swatch { display: inline-block; flex: none; width: 0.75rem; height: 0.75rem; border-radius: 3px; background: var(--c); }
.swatch.cat-idle, .seg.cat-idle { background: repeating-linear-gradient(135deg, var(--idle) 0 3px, color-mix(in srgb, var(--idle) 35%, transparent) 3px 6px); }
.badge { display: inline-flex; align-items: center; gap: 0.35rem; padding: 0.125rem 0.55rem; border-radius: 999px; background: var(--surface-2); font-size: 0.8125rem; white-space: nowrap; }
.badge.sev { background: color-mix(in srgb, var(--c) 18%, transparent); }

/* Tables. Below 768px each row becomes a card and each cell is labelled from data-label. */
.table { width: 100%; border-collapse: collapse; font-size: 0.9375rem; }
.table th, .table td { padding: 0.625rem 0.5rem; border-bottom: 1px solid var(--border); text-align: left; vertical-align: middle; overflow-wrap: anywhere; }
.table th { color: var(--muted); font-size: 0.8125rem; font-weight: 500; letter-spacing: 0.03em; text-transform: uppercase; }
.table .num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.table a { color: inherit; font-weight: 600; }
.cell-main { display: grid; gap: 0.375rem; min-width: 0; }
.meter { display: block; height: 4px; overflow: hidden; border-radius: 2px; background: var(--surface-2); }
.meter span { display: block; height: 100%; background: var(--accent); }
@media (max-width: 767.98px) {
  .stack thead { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); }
  .stack, .stack tbody, .stack tr, .stack td { display: block; width: 100%; }
  .stack tr { margin-bottom: 0.625rem; padding: 0.375rem 0.875rem; border: 1px solid var(--border); border-radius: var(--radius); background: var(--surface); }
  .card .stack tr { margin: 0; padding: 0.5rem 0; border-width: 0 0 1px; border-radius: 0; background: none; }
  .card .stack tr:last-child { border-bottom: 0; }
  .stack td { display: flex; align-items: center; justify-content: space-between; gap: 1rem; padding: 0.375rem 0; border: 0; text-align: right; }
  .stack td::before { content: attr(data-label); flex: none; color: var(--muted); font-size: 0.8125rem; text-align: left; }
  .stack .cell-main { flex: 1; justify-items: end; }
}

/* Ranked lists with bars */
.bar-list { display: grid; gap: 0.625rem; margin: 0; padding: 0; list-style: none; }
.bar-list li { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 0.25rem 0.75rem; align-items: baseline; }
.bar-list .label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bar-list .num { color: var(--muted); font-size: 0.875rem; font-variant-numeric: tabular-nums; }
.bar-list .meter { grid-column: 1 / -1; height: 6px; }

/* Employee detail: tabs, date bar, day timeline */
.tabs { display: flex; gap: 0.25rem; margin-bottom: 1rem; overflow-x: auto; border-bottom: 1px solid var(--border); scrollbar-width: none; }
.tabs a { display: inline-flex; align-items: center; min-height: var(--tap); padding: 0 0.875rem; border-bottom: 2px solid transparent; color: var(--muted); font-weight: 500; text-decoration: none; white-space: nowrap; }
.tabs a[aria-current="page"] { border-bottom-color: var(--accent); color: var(--text); }
.datebar { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; gap: 0.5rem; align-items: center; max-width: 420px; margin-bottom: 1rem; }
.datebar form { display: flex; gap: 0.5rem; }
.lane { display: grid; gap: 0.25rem; margin-bottom: 0.5rem; }
.lane-label { color: var(--muted); font-size: 0.8125rem; }
.timeline { position: relative; height: 40px; overflow: hidden; border-radius: var(--radius-sm); background: var(--surface-2); }
.timeline-idle { height: 14px; }
.seg { position: absolute; top: 0; bottom: 0; min-width: 1px; background: var(--c); }
.ticks { display: flex; justify-content: space-between; color: var(--muted); font-size: 0.75rem; font-variant-numeric: tabular-nums; }
.legend { display: flex; flex-wrap: wrap; gap: 0.5rem 1rem; margin: 0.75rem 0 0; padding: 0; font-size: 0.875rem; list-style: none; }
.legend li { display: inline-flex; align-items: center; gap: 0.4rem; }
details > summary { padding: 0.625rem 0; font-weight: 600; cursor: pointer; }

/* Screenshot gallery and lightbox */
.gallery { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 136px), 1fr)); gap: 0.75rem; margin: 0; padding: 0; list-style: none; }
.gallery a { display: block; overflow: hidden; border: 1px solid var(--border); border-radius: var(--radius-sm); background: var(--surface); color: inherit; text-decoration: none; }
.gallery img { display: block; width: 100%; height: auto; aspect-ratio: 16 / 10; object-fit: cover; background: var(--surface-2); }
.gallery .cap { display: block; padding: 0.375rem 0.5rem; color: var(--muted); font-size: 0.8125rem; font-variant-numeric: tabular-nums; }
.lightbox { max-width: min(96vw, 1600px); max-height: 94vh; padding: 0; border: 0; border-radius: var(--radius); background: var(--surface); color: var(--text); }
.lightbox::backdrop { background: rgb(0 0 0 / 0.78); }
.lightbox .bar { display: flex; align-items: center; justify-content: space-between; gap: 0.5rem; padding: 0.375rem 0.375rem 0.375rem 1rem; }
.lightbox img { display: block; max-width: 100%; max-height: calc(94vh - 60px); margin: 0 auto; }

/* Desktop */
@media (min-width: 768px) {
  .nav-toggle, .scrim, .topbar .brand { display: none !important; }
  .shell { padding-left: var(--sidebar); }
  .sidebar { width: var(--sidebar); transform: none; visibility: visible; transition: none; }
  .main { padding: 1.5rem 2rem; }
  .stats { grid-template-columns: repeat(4, minmax(0, 1fr)); }
  .grid-2 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
```

- [ ] **Step 6: Write `dashboard/static/dashboard/argus.js`**

```js
/* Argus dashboard behaviour: off-canvas menu, screenshot lightbox, auto-submitting date picker.
   Every feature degrades to plain links and forms without JavaScript. */
(function () {
  "use strict";

  function setNav(open) {
    var button = document.querySelector("[data-nav-toggle]");
    if (!button) return;
    document.body.classList.toggle("nav-open", open);
    button.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) {
      var first = document.querySelector("#sidebar a");
      if (first) first.focus();
    } else {
      button.focus();
    }
  }

  function openLightbox(link) {
    var dialog = document.getElementById("lightbox");
    if (!dialog || typeof dialog.showModal !== "function") return false;
    var caption = link.getAttribute("data-caption") || "";
    var img = dialog.querySelector("img");
    img.src = link.getAttribute("href");
    img.alt = caption;
    dialog.querySelector("[data-lightbox-caption]").textContent = caption;
    dialog.showModal();
    return true;
  }

  document.addEventListener("click", function (event) {
    var target = event.target;
    if (target.closest("[data-nav-toggle]")) {
      setNav(!document.body.classList.contains("nav-open"));
      return;
    }
    if (target.closest("[data-nav-close]")) {
      setNav(false);
      return;
    }
    var shot = target.closest("[data-lightbox]");
    if (shot && openLightbox(shot)) {
      event.preventDefault();
      return;
    }
    var dialog = target.closest("dialog.lightbox");
    if (dialog && (target === dialog || target.closest("[data-lightbox-close]"))) {
      dialog.close();
    }
  });

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && document.body.classList.contains("nav-open")) {
      setNav(false);
    }
  });

  document.addEventListener("change", function (event) {
    var input = event.target;
    if (input.matches("[data-autosubmit]") && input.form && input.value) {
      input.form.requestSubmit();
    }
  });
})();
```

- [ ] **Step 7: Write `dashboard/templates/dashboard/base.html`**

```django
{% load static i18n %}<!doctype html>
{% get_current_language as LANGUAGE_CODE %}
<html lang="{{ LANGUAGE_CODE }}">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>{% block title %}Argus{% endblock %}</title>
  <link rel="stylesheet" href="{% static 'dashboard/argus.css' %}">
  <script src="{% static 'dashboard/htmx-2.0.11.min.js' %}" defer></script>
  <script src="{% static 'dashboard/argus.js' %}" defer></script>
</head>
<body>
{% block body %}{% endblock %}
</body>
</html>
```

- [ ] **Step 8: Write `dashboard/templatetags/argus_tags.py`**

```python
from django import template
from django.utils.translation import gettext as _

register = template.Library()


@register.filter
def hm(seconds):
    """Seconds as "3h 05m", or "12m" under an hour. Empty or negative gives "0m"."""
    try:
        total = max(int(seconds or 0), 0)
    except (TypeError, ValueError):
        return ""
    hours, rest = divmod(total, 3600)
    mins = rest // 60
    if hours:
        return _("%(hours)dh %(minutes)02dm") % {"hours": hours, "minutes": mins}
    return _("%(minutes)dm") % {"minutes": mins}


@register.filter
def pct(value):
    """A percentage rounded to a whole number, or an em dash when there was nothing to divide."""
    if value is None:
        return "—"
    return f"{round(value)}%"


@register.filter
def minutes(delta):
    """Whole minutes in a timedelta (the lockout page shows the cool-off)."""
    try:
        return int(delta.total_seconds() // 60)
    except AttributeError:
        return ""
```

- [ ] **Step 9: Run the tests and check they pass**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_assets.py`
Expected: 7 passed.

- [ ] **Step 10: Run the full suite.** Expected: all pass.

- [ ] **Step 11: Commit**

```bash
git add server/dashboard server/argus/settings.py
git commit -m "feat(dashboard): app skeleton, vendored HTMX 2.0.11, mobile-first CSS, base template

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: Access gate, sign-in, lockout, company context

This task adds the middleware with its login and company steps, the scoping helpers, sign-in/out, the lockout page, the super-admin company switch, the app shell, and an Overview page that for now shows only its heading (Task 10 fills it in). The 2FA step is added to the middleware in Task 5.

**Files:**
- Create: `server/dashboard/access.py`, `middleware.py`, `scoping.py`, `urls.py`
- Create: `server/dashboard/views/__init__.py`, `auth.py`, `company.py`, `overview.py`
- Create: `server/dashboard/templates/dashboard/auth/base_auth.html`, `login.html`, `lockout.html`
- Create: `server/dashboard/templates/dashboard/switch_company.html`, `app.html`, `overview.html`
- Create: `server/dashboard/tests/conftest.py`, `helpers.py`, `test_auth.py`, `test_tenant.py`
- Modify: `server/argus/settings.py`, `server/argus/urls.py`

- [ ] **Step 1: Write the test helpers and fixtures**

`dashboard/tests/helpers.py`:

```python
PASSWORD = "Correct-Horse-Battery-9"


def login_as(client, user):
    """Sign `user` in as a completed dashboard login would. Task 5 adds the second factor here."""
    client.force_login(user)
    return client
```

`dashboard/tests/conftest.py`:

```python
import pytest

from accounts.models import Role, User
from dashboard.tests.helpers import PASSWORD, login_as


@pytest.fixture
def make_user(db):
    def make(role, company=None, email=None, departments=()):
        user = User.objects.create_user(email or f"{role}@argus.test", PASSWORD, role=role, company=company)
        if departments:
            user.managed_departments.set(departments)
        return user

    return make


@pytest.fixture
def company_admin(make_user, company):
    return make_user(Role.COMPANY_ADMIN, company, email="admin@este.test")


@pytest.fixture
def super_admin(make_user):
    return make_user(Role.SUPER_ADMIN, email="root@nexity.test")


@pytest.fixture
def admin_client(client, company_admin):
    """A company admin who has fully signed in (password and, from Task 5, second factor)."""
    return login_as(client, company_admin)


@pytest.fixture
def super_client(client, super_admin):
    return login_as(client, super_admin)
```

- [ ] **Step 2: Write the failing tests**

`dashboard/tests/test_auth.py`:

```python
import pytest
from django.test import Client

from accounts.models import Role
from audit.models import AuditLog
from dashboard.tests.helpers import PASSWORD, login_as

pytestmark = pytest.mark.django_db
LOGIN = "/app/login"


@pytest.fixture
def manager(make_user, company):
    # Managers are not forced into 2FA, so these tests stay valid after Task 5.
    return make_user(Role.MANAGER, company, email="m@este.test")


def test_login_page_renders(client):
    r = client.get(LOGIN)
    assert r.status_code == 200
    assert b'name="username"' in r.content and b'autocomplete="current-password"' in r.content


def test_login_success_redirects_and_is_audited(client, manager, company):
    r = client.post(LOGIN, {"username": "m@este.test", "password": PASSWORD})
    assert r.status_code == 302 and r.url == "/app/"
    row = AuditLog.objects.get(action=AuditLog.Action.LOGIN)
    assert row.user == manager and row.company == company and row.ip == "127.0.0.1"


def test_login_failure_shows_an_error(client, manager):
    r = client.post(LOGIN, {"username": "m@este.test", "password": "wrong-password"})
    assert r.status_code == 200 and b'role="alert"' in r.content
    assert not AuditLog.objects.filter(action=AuditLog.Action.LOGIN).exists()


def test_lockout_after_five_failures(client, manager):
    for _ in range(4):
        assert client.post(LOGIN, {"username": "m@este.test", "password": "nope"}).status_code == 200
    r = client.post(LOGIN, {"username": "m@este.test", "password": "nope"})
    assert r.status_code == 429
    assert b"Too many attempts" in r.content and b"30" in r.content
    r = client.post(LOGIN, {"username": "m@este.test", "password": PASSWORD})
    assert r.status_code == 429
    assert "_auth_user_id" not in client.session


def test_lockout_is_per_username_and_ip(client, manager, make_user, company):
    make_user(Role.MANAGER, company, email="other@este.test")
    for _ in range(5):
        client.post(LOGIN, {"username": "m@este.test", "password": "nope"})
    assert client.post(LOGIN, {"username": "other@este.test", "password": PASSWORD}).status_code == 302
    elsewhere = Client(REMOTE_ADDR="198.51.100.9")
    assert elsewhere.post(LOGIN, {"username": "m@este.test", "password": PASSWORD}).status_code == 302


def test_dashboard_requires_login(client):
    r = client.get("/app/")
    assert r.status_code == 302 and r.url == "/app/login?next=%2Fapp%2F"


def test_htmx_request_gets_a_full_page_redirect(client):
    r = client.get("/app/", HTTP_HX_REQUEST="true")
    assert r.status_code == 200 and r["HX-Redirect"] == "/app/login"


def test_logout_is_post_only_and_audited(client, manager):
    login_as(client, manager)
    assert client.get("/app/logout").status_code == 405
    r = client.post("/app/logout")
    assert r.status_code == 302 and r.url == "/app/login"
    assert AuditLog.objects.filter(action=AuditLog.Action.LOGOUT, user=manager).exists()
    assert client.get("/app/").status_code == 302


def test_post_without_csrf_token_is_rejected(manager):
    strict = Client(enforce_csrf_checks=True)
    login_as(strict, manager)
    assert strict.post("/app/logout").status_code == 403


def test_signed_in_admin_sees_overview(admin_client):
    r = admin_client.get("/app/")
    assert r.status_code == 200 and b"Overview" in r.content
```

`dashboard/tests/test_tenant.py`:

```python
import pytest
from django.contrib.sessions.backends.db import SessionStore
from django.http import HttpResponse
from django.urls import resolve
from django.utils import timezone

from accounts.models import Role
from audit.models import AuditLog
from dashboard.middleware import DashboardAccessMiddleware
from dashboard.scoping import SESSION_COMPANY_KEY

pytestmark = pytest.mark.django_db


def test_super_admin_must_choose_a_company(super_client):
    r = super_client.get("/app/")
    assert r.status_code == 302 and r.url == "/app/switch-company"


def test_super_admin_switches_company_and_it_is_audited(super_client, super_admin, company, other_company):
    r = super_client.get("/app/switch-company")
    assert r.status_code == 200 and b"Este Medical" in r.content and b"Other Co" in r.content
    r = super_client.post("/app/switch-company", {"company": other_company.pk})
    assert r.status_code == 302 and r.url == "/app/"
    assert super_client.session[SESSION_COMPANY_KEY] == other_company.pk
    row = AuditLog.objects.get(action=AuditLog.Action.COMPANY_SWITCH)
    assert row.user == super_admin and row.company == other_company
    assert row.target == f"company:{other_company.pk}" and row.extra == {"name": "Other Co"}
    r = super_client.get("/app/")
    assert r.status_code == 200 and b"Other Co" in r.content


def test_switch_to_unknown_company_is_404(super_client):
    assert super_client.post("/app/switch-company", {"company": "999999"}).status_code == 404
    assert super_client.post("/app/switch-company", {"company": "abc"}).status_code == 404


def test_company_users_cannot_switch(admin_client, other_company):
    assert admin_client.get("/app/switch-company").status_code == 404
    assert admin_client.post("/app/switch-company", {"company": other_company.pk}).status_code == 404


def test_company_admin_works_in_own_company(admin_client):
    assert b"Este Medical" in admin_client.get("/app/").content


def test_middleware_sets_company_and_local_timezone(rf, make_user, company):
    user = make_user(Role.MANAGER, company, email="m@este.test")
    user.is_verified = lambda: False  # added by OTPMiddleware; managers without a device are not forced
    request = rf.get("/app/")
    request.user = user
    request.session = SessionStore()
    request.resolver_match = resolve("/app/")
    seen = {}

    def get_response(req):
        assert middleware.process_view(req, req.resolver_match.func, (), {}) is None
        seen["tz"] = timezone.get_current_timezone_name()
        return HttpResponse()

    middleware = DashboardAccessMiddleware(get_response)
    middleware(request)
    assert seen["tz"] == "Asia/Dhaka"
    assert request.company == company
    assert timezone.get_current_timezone_name() == "UTC"
```

- [ ] **Step 3: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_auth.py dashboard/tests/test_tenant.py`
Expected: FAIL (`ModuleNotFoundError: No module named 'dashboard.middleware'`).

- [ ] **Step 4: Write the access markers, scoping helpers and middleware**

`dashboard/access.py`:

```python
"""Markers read by DashboardAccessMiddleware. Apply each one as the outermost decorator."""


def public(view):
    """No sign-in needed (the sign-in page)."""
    view.dashboard_public = True
    return view


def otp_step(view):
    """Reachable when signed in but before the second factor. Needs no company."""
    view.dashboard_otp_step = True
    view.dashboard_no_company = True
    return view


def no_company(view):
    """Fully signed in, but runs before a company is chosen."""
    view.dashboard_no_company = True
    return view
```

`dashboard/scoping.py`:

```python
"""The one way dashboard code reads tenant rows.

Every query is scope_for_user(qs, user).filter(company=request.company): role scoping (managers see
their departments only), then the company being worked in. Anything outside that is a 404.
"""
from django.shortcuts import get_object_or_404

from accounts.models import Role
from companies.models import Company, Department
from companies.tenancy import scope_for_user

SESSION_COMPANY_KEY = "dashboard_company_id"


def resolve_company(request):
    """Company users work in their own company; super admins in the one chosen at /app/switch-company."""
    user = request.user
    if user.role == Role.SUPER_ADMIN:
        company_id = request.session.get(SESSION_COMPANY_KEY)
        return Company.objects.filter(pk=company_id).first() if company_id else None
    return user.company if user.company_id else None


def set_company(request, company):
    request.session[SESSION_COMPANY_KEY] = company.pk
    request.company = company


def scoped(queryset, request):
    return scope_for_user(queryset, request.user).filter(company=request.company)


def get_scoped_or_404(queryset, request, **lookup):
    return get_object_or_404(scoped(queryset, request), **lookup)


def departments_for(request):
    """Departments the viewer may filter by: all of the company's, or a manager's own."""
    departments = Department.objects.filter(company=request.company)
    if request.user.role == Role.MANAGER:
        departments = departments.filter(pk__in=request.user.managed_departments.values("pk"))
    return departments.order_by("name")
```

`dashboard/middleware.py`:

```python
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone

from dashboard.scoping import resolve_company


def _is_htmx(request):
    return bool(request.headers.get("HX-Request"))


def _go(request, url):
    """Redirect. For HTMX requests, ask htmx for a full-page redirect so a page never lands inside a fragment."""
    if _is_htmx(request):
        response = HttpResponse(status=200)
        response["HX-Redirect"] = url
        return response
    return redirect(url)


class DashboardAccessMiddleware:
    """Gate for every view in the `dashboard` URL namespace.

    In order: signed in, then a company context. Task 5 adds the second-factor step between them.
    Sets request.company and activates the company time zone for the rest of the request.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            return self.get_response(request)
        finally:
            timezone.deactivate()

    def process_view(self, request, view_func, view_args, view_kwargs):
        match = request.resolver_match
        if match is None or match.namespace != "dashboard" or getattr(view_func, "dashboard_public", False):
            return None
        user = request.user
        if not user.is_authenticated:
            url = reverse("dashboard:login")
            if not _is_htmx(request):
                url = f"{url}?{urlencode({'next': request.get_full_path()})}"
            return _go(request, url)
        if getattr(view_func, "dashboard_no_company", False):
            return None
        company = resolve_company(request)
        if company is None:
            return _go(request, reverse("dashboard:switch_company"))
        request.company = company
        timezone.activate(ZoneInfo(company.timezone))
        return None
```

- [ ] **Step 5: Write the views**

`dashboard/views/__init__.py`: empty file.

`dashboard/views/auth.py`:

```python
from django.contrib.auth import logout
from django.contrib.auth.views import LoginView
from django.shortcuts import redirect
from django.views.decorators.http import require_POST

from audit.log import audit
from audit.models import AuditLog
from dashboard.access import otp_step, public


class DashboardLoginView(LoginView):
    """Email + password. django-axes counts failures through the auth backend and signals."""

    template_name = "dashboard/auth/login.html"
    redirect_authenticated_user = True

    def form_valid(self, form):
        response = super().form_valid(form)
        audit(self.request, AuditLog.Action.LOGIN, target=f"user:{self.request.user.pk}")
        return response


login_view = public(DashboardLoginView.as_view())


@otp_step
@require_POST
def logout_view(request):
    audit(request, AuditLog.Action.LOGOUT, target=f"user:{request.user.pk}")
    logout(request)
    return redirect("dashboard:login")
```

`dashboard/views/company.py`:

```python
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from accounts.models import Role
from audit.log import audit
from audit.models import AuditLog
from companies.models import Company
from dashboard.access import no_company
from dashboard.scoping import SESSION_COMPANY_KEY, set_company


@no_company
@require_http_methods(["GET", "POST"])
def switch_company(request):
    """Super admins choose the company they work in. Everyone else gets a 404."""
    if request.user.role != Role.SUPER_ADMIN:
        raise Http404
    companies = Company.objects.order_by("name")
    if request.method == "POST":
        try:
            company = companies.get(pk=int(request.POST.get("company", "")))
        except (ValueError, Company.DoesNotExist):
            raise Http404
        set_company(request, company)
        audit(request, AuditLog.Action.COMPANY_SWITCH, target=f"company:{company.pk}", name=company.name)
        return redirect("dashboard:overview")
    context = {"companies": companies, "current_id": request.session.get(SESSION_COMPANY_KEY)}
    return render(request, "dashboard/switch_company.html", context)
```

`dashboard/views/overview.py` (Task 10 replaces this file):

```python
from django.shortcuts import render


def overview(request):
    return render(request, "dashboard/overview.html", {"nav": "overview"})
```

`dashboard/urls.py`:

```python
from django.urls import path

from dashboard.views import auth, company, overview

app_name = "dashboard"

urlpatterns = [
    path("login", auth.login_view, name="login"),
    path("logout", auth.logout_view, name="logout"),
    path("switch-company", company.switch_company, name="switch_company"),
    path("", overview.overview, name="overview"),
]
```

Replace `argus/urls.py` with:

```python
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/agent/", include("devices.urls")),
    path("app/", include("dashboard.urls")),
]
```

- [ ] **Step 6: Wire the settings**

In `argus/settings.py`, insert `"dashboard.middleware.DashboardAccessMiddleware",` into `MIDDLEWARE` right after `"django.middleware.clickjacking.XFrameOptionsMiddleware",` (it stays before `AxesMiddleware`, which must be last). Append to the end of the file:

```python
LOGIN_URL = "dashboard:login"
LOGIN_REDIRECT_URL = "dashboard:overview"
AXES_LOCKOUT_TEMPLATE = "dashboard/auth/lockout.html"
```

- [ ] **Step 7: Write the templates**

`dashboard/templates/dashboard/auth/base_auth.html`:

```django
{% extends "dashboard/base.html" %}
{% block body %}
<main class="auth">
  <div class="auth-card">
    <div class="brand"><span class="brand-mark" aria-hidden="true">A</span>Argus</div>
    {% block card %}{% endblock %}
  </div>
</main>
{% endblock %}
```

`dashboard/templates/dashboard/auth/login.html`:

```django
{% extends "dashboard/auth/base_auth.html" %}
{% load i18n %}
{% block title %}{% translate "Sign in" %} · Argus{% endblock %}
{% block card %}
<h1>{% translate "Sign in" %}</h1>
<form method="post" novalidate>
  {% csrf_token %}
  {% if form.non_field_errors %}
  <ul class="errors" role="alert">{% for error in form.non_field_errors %}<li>{{ error }}</li>{% endfor %}</ul>
  {% endif %}
  <div class="field">
    <label for="id_username">{% translate "Email" %}</label>
    <input type="email" name="username" id="id_username" value="{{ form.username.value|default:'' }}"
           autocomplete="username" autocapitalize="none" spellcheck="false" required autofocus>
  </div>
  <div class="field">
    <label for="id_password">{% translate "Password" %}</label>
    <input type="password" name="password" id="id_password" autocomplete="current-password" required>
  </div>
  <input type="hidden" name="next" value="{{ next }}">
  <button class="btn btn-primary btn-block" type="submit">{% translate "Sign in" %}</button>
</form>
{% endblock %}
```

`dashboard/templates/dashboard/auth/lockout.html` (rendered by django-axes with `failure_limit` and `cooloff_timedelta`, HTTP 429):

```django
{% extends "dashboard/auth/base_auth.html" %}
{% load i18n argus_tags %}
{% block title %}{% translate "Too many attempts" %} · Argus{% endblock %}
{% block card %}
<h1>{% translate "Too many attempts" %}</h1>
<p role="alert">
  {% blocktranslate trimmed with limit=failure_limit minutes=cooloff_timedelta|minutes %}
    Sign-in for this account from your network is paused for {{ minutes }} minutes after {{ limit }} failed attempts.
  {% endblocktranslate %}
</p>
<p class="muted">{% translate "Wait and try again, or ask your administrator for help." %}</p>
<a class="btn btn-block" href="{% url 'dashboard:login' %}">{% translate "Back to sign in" %}</a>
{% endblock %}
```

`dashboard/templates/dashboard/switch_company.html`:

```django
{% extends "dashboard/auth/base_auth.html" %}
{% load i18n %}
{% block title %}{% translate "Choose a company" %} · Argus{% endblock %}
{% block card %}
<h1>{% translate "Choose a company" %}</h1>
<p class="muted">{% translate "Everything you see and do applies to the company you choose." %}</p>
<ul class="company-list">
  {% for company in companies %}
  <li>
    <form method="post">
      {% csrf_token %}
      <input type="hidden" name="company" value="{{ company.pk }}">
      <button class="btn btn-block{% if company.pk == current_id %} btn-primary{% endif %}" type="submit"
              {% if company.pk == current_id %}aria-current="true"{% endif %}>{{ company.name }}</button>
    </form>
  </li>
  {% empty %}
  <li class="empty">{% translate "No companies yet." %}</li>
  {% endfor %}
</ul>
<form method="post" action="{% url 'dashboard:logout' %}">
  {% csrf_token %}
  <button class="btn btn-block" type="submit">{% translate "Sign out" %}</button>
</form>
{% endblock %}
```

`dashboard/templates/dashboard/app.html` (the app shell; Task 5 adds the 2FA link and Task 11 adds the Employees link):

```django
{% extends "dashboard/base.html" %}
{% load i18n %}
{% block body %}
<div class="shell">
  <header class="topbar">
    <button class="btn nav-toggle" type="button" data-nav-toggle aria-controls="sidebar" aria-expanded="false">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M4 12h16M4 17h16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>
      <span class="visually-hidden">{% translate "Menu" %}</span>
    </button>
    <a class="brand" href="{% url 'dashboard:overview' %}"><span class="brand-mark" aria-hidden="true">A</span>Argus</a>
    <span class="company">{{ request.company.name }}</span>
  </header>
  <button class="scrim" type="button" data-nav-close tabindex="-1" aria-hidden="true"></button>
  <aside class="sidebar" id="sidebar">
    <a class="brand" href="{% url 'dashboard:overview' %}"><span class="brand-mark" aria-hidden="true">A</span>Argus</a>
    <nav class="nav" aria-label="{% translate 'Main' %}">
      <a href="{% url 'dashboard:overview' %}"{% if nav == "overview" %} aria-current="page"{% endif %}>{% translate "Overview" %}</a>
    </nav>
    <div class="account">
      <span class="who">{{ request.user.email }}<br><span class="muted">{{ request.user.get_role_display }}</span></span>
      {% if request.user.role == "super_admin" %}
      <a href="{% url 'dashboard:switch_company' %}">{% translate "Switch company" %}</a>
      {% endif %}
      <form method="post" action="{% url 'dashboard:logout' %}">
        {% csrf_token %}
        <button class="btn btn-block" type="submit">{% translate "Sign out" %}</button>
      </form>
    </div>
  </aside>
  <main class="main" id="main">
    {% block content %}{% endblock %}
  </main>
</div>
{% endblock %}
```

`dashboard/templates/dashboard/overview.html` (Task 10 replaces this file):

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "Overview" %} · Argus{% endblock %}
{% block content %}
<div class="page-head"><h1>{% translate "Overview" %}</h1></div>
{% endblock %}
```

- [ ] **Step 8: Run the tests and check they pass**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_auth.py dashboard/tests/test_tenant.py`
Expected: 16 passed.

- [ ] **Step 9: Run the full suite.** Expected: all pass. `python manage.py check` reports no axes warnings (backend first, middleware last).

- [ ] **Step 10: Commit**

```bash
git add server/dashboard server/argus/settings.py server/argus/urls.py
git commit -m "feat(dashboard): sign-in with axes lockout, access middleware, company context and switch

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Two-factor authentication (TOTP + backup codes)

Admins and super admins must use 2FA. After the password step, someone with no confirmed device goes to setup, and someone with a device goes to verify. Managers may turn it on but are not forced. The Django admin site also requires a verified second factor.

**Files:**
- Create: `server/dashboard/forms.py`, `signals.py`
- Create: `server/dashboard/services/__init__.py`, `services/twofactor.py`
- Create: `server/dashboard/views/twofactor.py`
- Create: `server/dashboard/templates/dashboard/auth/otp_setup.html`, `otp_verify.html`, `otp_backup_codes.html`
- Create: `server/dashboard/tests/test_twofactor.py`
- Modify: `server/dashboard/apps.py`, `middleware.py`, `urls.py`, `templates/dashboard/app.html`, `tests/helpers.py`
- Modify: `server/argus/urls.py`

- [ ] **Step 1: Make the test login helper complete the second factor**

Replace `dashboard/tests/helpers.py` with:

```python
from django_otp import DEVICE_ID_SESSION_KEY
from django_otp.plugins.otp_totp.models import TOTPDevice

from dashboard.services.twofactor import otp_required

PASSWORD = "Correct-Horse-Battery-9"


def login_as(client, user, otp=None):
    """Sign `user` in as a completed dashboard login would.

    For roles that need 2FA (or with otp=True) it also stores a confirmed TOTP device in the session
    under DEVICE_ID_SESSION_KEY, exactly what django_otp.login() does. OTPMiddleware then marks the
    user verified on every request, so tests never depend on the current 30-second code.
    """
    client.force_login(user)
    if otp is None:
        otp = otp_required(user)
    if otp:
        device = TOTPDevice.objects.filter(user=user, confirmed=True).first() or TOTPDevice.objects.create(
            user=user, name="Test phone", confirmed=True
        )
        session = client.session
        session[DEVICE_ID_SESSION_KEY] = device.persistent_id
        session.save()
    return client
```

- [ ] **Step 2: Write the failing tests** (`dashboard/tests/test_twofactor.py`)

```python
from base64 import b32encode

import pytest
from django_otp import DEVICE_ID_SESSION_KEY
from django_otp.oath import totp
from django_otp.plugins.otp_static.models import StaticToken
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.models import Role, User
from audit.models import AuditLog
from dashboard.services.twofactor import issue_backup_codes, verify_second_factor
from dashboard.tests.helpers import PASSWORD, login_as

pytestmark = pytest.mark.django_db
LOGIN, SETUP, VERIFY = "/app/login", "/app/2fa/setup", "/app/2fa/verify"


def code(device):
    """The current code an authenticator app would show for this device."""
    value = totp(device.bin_key, step=device.step, t0=device.t0, digits=device.digits, drift=device.drift)
    return f"{value:06d}"


def wrong(device):
    return f"{(int(code(device)) + 1) % 1_000_000:06d}"


def password_login(client, email):
    """Password step only, then the first dashboard request."""
    assert client.post(LOGIN, {"username": email, "password": PASSWORD}).status_code == 302
    return client.get("/app/")


def test_admin_without_device_is_sent_to_setup(client, company_admin):
    r = password_login(client, company_admin.email)
    assert r.status_code == 302 and r.url == SETUP


def test_super_admin_is_forced_too(client, super_admin):
    assert password_login(client, super_admin.email).url == SETUP


def test_setup_shows_qr_and_manual_key_for_one_pending_device(client, company_admin):
    password_login(client, company_admin.email)
    r = client.get(SETUP)
    assert r.status_code == 200 and b"<svg" in r.content
    device = TOTPDevice.objects.get(user=company_admin, confirmed=False)
    assert r.context["manual_key"].replace(" ", "") == b32encode(device.bin_key).decode()
    assert client.get(SETUP).context["manual_key"] == r.context["manual_key"]
    assert TOTPDevice.objects.filter(user=company_admin).count() == 1


def test_setup_confirms_device_and_shows_backup_codes_once(client, company_admin):
    password_login(client, company_admin.email)
    client.get(SETUP)
    device = TOTPDevice.objects.get(user=company_admin, confirmed=False)
    r = client.post(SETUP, {"token": code(device)})
    assert r.status_code == 200
    codes = r.context["codes"]
    assert len(codes) == 10 and len(set(codes)) == 10
    assert all(c.encode() in r.content for c in codes)
    assert StaticToken.objects.filter(device__user=company_admin).count() == 10
    assert "no-store" in r["Cache-Control"]
    device.refresh_from_db()
    company_admin.refresh_from_db()
    assert device.confirmed and company_admin.otp_enabled
    assert client.session[DEVICE_ID_SESSION_KEY] == device.persistent_id
    assert AuditLog.objects.filter(action=AuditLog.Action.OTP_SETUP, user=company_admin).exists()
    assert client.get("/app/").status_code == 200
    again = client.get(SETUP)
    assert again.status_code == 302 and again.url == "/app/"


def test_setup_wrong_code_is_rejected_and_audited(client, company_admin):
    password_login(client, company_admin.email)
    client.get(SETUP)
    device = TOTPDevice.objects.get(user=company_admin, confirmed=False)
    r = client.post(SETUP, {"token": wrong(device)})
    assert r.status_code == 200 and b'role="alert"' in r.content
    assert not TOTPDevice.objects.filter(user=company_admin, confirmed=True).exists()
    assert AuditLog.objects.get(action=AuditLog.Action.OTP_VERIFY_FAILED).extra == {"stage": "setup"}


def test_admin_with_device_must_verify(client, company_admin):
    device = TOTPDevice.objects.create(user=company_admin, name="Phone", confirmed=True)
    r = password_login(client, company_admin.email)
    assert r.status_code == 302 and r.url == VERIFY + "?next=%2Fapp%2F"
    r = client.post(VERIFY, {"token": code(device), "next": "/app/"})
    assert r.status_code == 302 and r.url == "/app/"
    assert client.get("/app/").status_code == 200


def test_verify_wrong_code_is_audited_and_blocks(client, company_admin):
    device = TOTPDevice.objects.create(user=company_admin, name="Phone", confirmed=True)
    password_login(client, company_admin.email)
    r = client.post(VERIFY, {"token": wrong(device)})
    assert r.status_code == 200 and b'role="alert"' in r.content
    assert AuditLog.objects.get(action=AuditLog.Action.OTP_VERIFY_FAILED).extra == {"stage": "verify"}
    assert client.get("/app/").status_code == 302


def test_backup_code_works_once(client, company_admin):
    TOTPDevice.objects.create(user=company_admin, name="Phone", confirmed=True)
    codes = issue_backup_codes(company_admin)
    password_login(client, company_admin.email)
    assert client.post(VERIFY, {"token": codes[0].upper()}).status_code == 302
    assert client.get("/app/").status_code == 200
    assert verify_second_factor(company_admin, codes[1]) is not None
    assert verify_second_factor(company_admin, codes[0]) is None


def test_verify_ignores_unsafe_next(client, company_admin):
    device = TOTPDevice.objects.create(user=company_admin, name="Phone", confirmed=True)
    password_login(client, company_admin.email)
    r = client.post(VERIFY, {"token": code(device), "next": "https://evil.example/"})
    assert r.url == "/app/"


def test_manager_is_not_forced_but_may_turn_it_on(client, make_user, company):
    manager = make_user(Role.MANAGER, company, email="m@este.test")
    r = password_login(client, manager.email)
    assert r.status_code == 200 and b'href="/app/2fa/setup"' in r.content
    client.get(SETUP)
    device = TOTPDevice.objects.get(user=manager, confirmed=False)
    assert client.post(SETUP, {"token": code(device)}).status_code == 200
    manager.refresh_from_db()
    assert manager.otp_enabled


def test_unverified_htmx_request_gets_hx_redirect(client, company_admin):
    password_login(client, company_admin.email)
    r = client.get("/app/", HTTP_HX_REQUEST="true")
    assert r["HX-Redirect"] == SETUP


def test_otp_enabled_follows_confirmed_devices(company_admin):
    device = TOTPDevice.objects.create(user=company_admin, name="Phone", confirmed=True)
    company_admin.refresh_from_db()
    assert company_admin.otp_enabled
    device.delete()
    company_admin.refresh_from_db()
    assert not company_admin.otp_enabled


def test_admin_site_requires_second_factor(client):
    root = User.objects.create_superuser("root@nexity.test", PASSWORD)
    client.force_login(root)
    assert client.get("/admin/").status_code == 302
    login_as(client, root)
    assert client.get("/admin/").status_code == 200


def test_admin_client_fixture_is_verified(admin_client):
    assert admin_client.get("/app/").status_code == 200
```

- [ ] **Step 3: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_twofactor.py`
Expected: FAIL (`ModuleNotFoundError: No module named 'dashboard.services'`).

- [ ] **Step 4: Write the 2FA service**

`dashboard/services/__init__.py`: empty file.

`dashboard/services/twofactor.py`:

```python
from base64 import b32encode

import qrcode
from django.db import transaction
from django_otp.plugins.otp_static.models import StaticDevice, StaticToken
from django_otp.plugins.otp_totp.models import TOTPDevice
from qrcode.image.svg import SvgPathImage

from accounts.models import Role, User

BACKUP_CODE_COUNT = 10
OTP_REQUIRED_ROLES = (Role.SUPER_ADMIN, Role.COMPANY_ADMIN)


def otp_required(user):
    return user.role in OTP_REQUIRED_ROLES


def pending_totp_device(user):
    """The user's unconfirmed TOTP device, created on first use so the QR code stays stable across reloads."""
    device = TOTPDevice.objects.filter(user=user, confirmed=False).order_by("pk").first()
    return device or TOTPDevice.objects.create(user=user, name="Authenticator", confirmed=False)


def manual_key(device):
    """Base32 secret in groups of four, for typing into an authenticator app."""
    key = b32encode(device.bin_key).decode()
    return " ".join(key[i : i + 4] for i in range(0, len(key), 4))


def qr_svg(device):
    """Inline SVG of the otpauth:// URL. qrcode's SVG factory needs no Pillow."""
    return qrcode.make(device.config_url, image_factory=SvgPathImage).to_string(encoding="unicode")


def issue_backup_codes(user):
    """Replace the user's backup codes with BACKUP_CODE_COUNT new single-use ones. Returns the codes."""
    StaticDevice.objects.filter(user=user).delete()
    static = StaticDevice.objects.create(user=user, name="Backup codes")
    codes = [StaticToken.random_token() for _ in range(BACKUP_CODE_COUNT)]
    StaticToken.objects.bulk_create([StaticToken(device=static, token=c) for c in codes])
    return codes


@transaction.atomic
def confirm_totp(device, token):
    """Confirm a pending device with a code from the app. Returns the new backup codes, or None if the code is wrong."""
    if not device.verify_token(token):
        return None
    device.confirmed = True
    device.save(update_fields=["confirmed"])
    TOTPDevice.objects.filter(user_id=device.user_id, confirmed=False).delete()
    return issue_backup_codes(device.user)


def verify_second_factor(user, token):
    """The confirmed device that accepts `token`, or None.

    Six digits are checked against TOTP devices, anything else against backup codes. Each device
    applies its own throttling and replay protection.
    """
    token = "".join((token or "").split()).lower()
    if not token:
        return None
    model = TOTPDevice if len(token) == 6 and token.isdigit() else StaticDevice
    with transaction.atomic():
        for device in model.objects.filter(user=user, confirmed=True).select_for_update():
            if device.verify_token(token):
                return device
    return None


def sync_otp_enabled(user_id):
    """Keep User.otp_enabled equal to "has a confirmed TOTP device" (wired up in dashboard.signals)."""
    enabled = TOTPDevice.objects.filter(user_id=user_id, confirmed=True).exists()
    User.objects.filter(pk=user_id).exclude(otp_enabled=enabled).update(otp_enabled=enabled)
```

`dashboard/signals.py`:

```python
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from django_otp.plugins.otp_totp.models import TOTPDevice

from dashboard.services.twofactor import sync_otp_enabled


@receiver(post_save, sender=TOTPDevice, dispatch_uid="dashboard-otp-enabled-save")
@receiver(post_delete, sender=TOTPDevice, dispatch_uid="dashboard-otp-enabled-delete")
def keep_otp_enabled_in_sync(sender, instance, **kwargs):
    sync_otp_enabled(instance.user_id)
```

Replace `dashboard/apps.py` with:

```python
from django.apps import AppConfig


class DashboardConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "dashboard"

    def ready(self):
        from dashboard import signals  # noqa: F401
```

`dashboard/forms.py`:

```python
from django import forms
from django.utils.translation import gettext_lazy as _


class TokenForm(forms.Form):
    token = forms.CharField(label=_("Code"), max_length=32, strip=True)
```

- [ ] **Step 5: Write the 2FA views**

`dashboard/views/twofactor.py`:

```python
import django_otp
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from django_otp import user_has_device
from django_otp.plugins.otp_totp.models import TOTPDevice

from audit.log import audit
from audit.models import AuditLog
from dashboard.access import otp_step
from dashboard.forms import TokenForm
from dashboard.services.twofactor import (
    confirm_totp,
    manual_key,
    otp_required,
    pending_totp_device,
    qr_svg,
    verify_second_factor,
)


def _safe_next(request):
    url = request.POST.get("next") or request.GET.get("next") or ""
    if url and url_has_allowed_host_and_scheme(url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return url
    return reverse("dashboard:overview")


@otp_step
@never_cache
@require_http_methods(["GET", "POST"])
def otp_setup(request):
    """QR code + manual key + confirm code. On success, shows the backup codes once."""
    user = request.user
    if TOTPDevice.objects.filter(user=user, confirmed=True).exists():
        return redirect("dashboard:overview")
    device = pending_totp_device(user)
    form = TokenForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        codes = confirm_totp(device, form.cleaned_data["token"])
        if codes is not None:
            request.session.cycle_key()
            django_otp.login(request, device)
            audit(request, AuditLog.Action.OTP_SETUP, target=f"user:{user.pk}")
            return render(request, "dashboard/auth/otp_backup_codes.html", {"codes": codes})
        audit(request, AuditLog.Action.OTP_VERIFY_FAILED, target=f"user:{user.pk}", stage="setup")
        form.add_error("token", _("That code did not match. Check that your phone's clock is correct and try again."))
    context = {
        "form": form,
        "qr_svg": mark_safe(qr_svg(device)),  # generated by qrcode from our own otpauth URL
        "manual_key": manual_key(device),
        "required": otp_required(user),
    }
    return render(request, "dashboard/auth/otp_setup.html", context)


@otp_step
@never_cache
@require_http_methods(["GET", "POST"])
def otp_verify(request):
    """Second step of sign-in: a code from the app or a backup code."""
    user = request.user
    next_url = _safe_next(request)
    if user.is_verified():
        return redirect(next_url)
    if not user_has_device(user, confirmed=True):
        return redirect("dashboard:otp_setup")
    form = TokenForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        device = verify_second_factor(user, form.cleaned_data["token"])
        if device is not None:
            request.session.cycle_key()
            django_otp.login(request, device)
            return redirect(next_url)
        audit(request, AuditLog.Action.OTP_VERIFY_FAILED, target=f"user:{user.pk}", stage="verify")
        form.add_error("token", _("That code did not work. Try again, or use one of your backup codes."))
    return render(request, "dashboard/auth/otp_verify.html", {"form": form, "next": next_url})
```

- [ ] **Step 6: Add the 2FA step to the middleware**

Replace `dashboard/middleware.py` with:

```python
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django_otp import user_has_device

from dashboard.scoping import resolve_company
from dashboard.services.twofactor import otp_required


def _is_htmx(request):
    return bool(request.headers.get("HX-Request"))


def _go(request, url):
    """Redirect. For HTMX requests, ask htmx for a full-page redirect so a page never lands inside a fragment."""
    if _is_htmx(request):
        response = HttpResponse(status=200)
        response["HX-Redirect"] = url
        return response
    return redirect(url)


def _with_next(request, url):
    if _is_htmx(request):
        return url
    return f"{url}?{urlencode({'next': request.get_full_path()})}"


class DashboardAccessMiddleware:
    """Gate for every view in the `dashboard` URL namespace.

    1. Signed in, or go to the sign-in page.
    2. Second factor: someone with a confirmed device must verify. Admins and super admins without
       one must set one up. Managers without one pass.
    3. A company: request.company is set, and the company time zone is active for the rest of the request.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            return self.get_response(request)
        finally:
            timezone.deactivate()

    def process_view(self, request, view_func, view_args, view_kwargs):
        match = request.resolver_match
        if match is None or match.namespace != "dashboard" or getattr(view_func, "dashboard_public", False):
            return None
        user = request.user
        if not user.is_authenticated:
            return _go(request, _with_next(request, reverse("dashboard:login")))
        if not user.is_verified() and not getattr(view_func, "dashboard_otp_step", False):
            if user_has_device(user, confirmed=True):
                return _go(request, _with_next(request, reverse("dashboard:otp_verify")))
            if otp_required(user):
                return _go(request, reverse("dashboard:otp_setup"))
        if getattr(view_func, "dashboard_no_company", False):
            return None
        company = resolve_company(request)
        if company is None:
            return _go(request, reverse("dashboard:switch_company"))
        request.company = company
        timezone.activate(ZoneInfo(company.timezone))
        return None
```

- [ ] **Step 7: URLs, admin site, sidebar link**

Replace `dashboard/urls.py` with:

```python
from django.urls import path

from dashboard.views import auth, company, overview, twofactor

app_name = "dashboard"

urlpatterns = [
    path("login", auth.login_view, name="login"),
    path("logout", auth.logout_view, name="logout"),
    path("2fa/setup", twofactor.otp_setup, name="otp_setup"),
    path("2fa/verify", twofactor.otp_verify, name="otp_verify"),
    path("switch-company", company.switch_company, name="switch_company"),
    path("", overview.overview, name="overview"),
]
```

Replace `argus/urls.py` with:

```python
from django.contrib import admin
from django.urls import include, path
from django_otp.admin import OTPAdminSite

# The admin is the super admins' tool, so it needs the same second factor as the dashboard (spec §7).
admin.site.__class__ = OTPAdminSite

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/agent/", include("devices.urls")),
    path("app/", include("dashboard.urls")),
]
```

In `dashboard/templates/dashboard/app.html`, insert this right after the `<span class="who">…</span>` line:

```django
      {% if not request.user.otp_enabled %}
      <a href="{% url 'dashboard:otp_setup' %}">{% translate "Turn on two-factor sign-in" %}</a>
      {% endif %}
```

- [ ] **Step 8: Write the templates**

`dashboard/templates/dashboard/auth/otp_setup.html`:

```django
{% extends "dashboard/auth/base_auth.html" %}
{% load i18n %}
{% block title %}{% translate "Set up two-factor sign-in" %} · Argus{% endblock %}
{% block card %}
<h1>{% translate "Set up two-factor sign-in" %}</h1>
<p class="muted">
  {% if required %}{% translate "Your role needs a second step at sign-in." %}{% else %}{% translate "A second step at sign-in protects your account." %}{% endif %}
  {% translate "Scan this code with an authenticator app such as Google Authenticator or Microsoft Authenticator." %}
</p>
<div class="qr" role="img" aria-label="{% translate 'QR code for your authenticator app' %}">{{ qr_svg }}</div>
<p>{% translate "Can't scan it? Type this key into the app instead:" %}</p>
<p class="secret">{{ manual_key }}</p>
<form method="post" novalidate>
  {% csrf_token %}
  <div class="field">
    <label for="id_token">{% translate "6-digit code from the app" %}</label>
    <input type="text" name="token" id="id_token" inputmode="numeric" autocomplete="one-time-code" maxlength="7" required autofocus>
    {% if form.token.errors %}
    <ul class="errors" role="alert">{% for error in form.token.errors %}<li>{{ error }}</li>{% endfor %}</ul>
    {% endif %}
  </div>
  <button class="btn btn-primary btn-block" type="submit">{% translate "Turn on" %}</button>
</form>
{% if not required %}
<a class="btn btn-block" href="{% url 'dashboard:overview' %}">{% translate "Not now" %}</a>
{% endif %}
<form method="post" action="{% url 'dashboard:logout' %}">
  {% csrf_token %}
  <button class="btn btn-block" type="submit">{% translate "Sign out" %}</button>
</form>
{% endblock %}
```

`dashboard/templates/dashboard/auth/otp_verify.html`:

```django
{% extends "dashboard/auth/base_auth.html" %}
{% load i18n %}
{% block title %}{% translate "Two-factor sign-in" %} · Argus{% endblock %}
{% block card %}
<h1>{% translate "Two-factor sign-in" %}</h1>
<p class="muted">{% translate "Enter the code from your authenticator app. Lost your phone? Use one of your backup codes." %}</p>
<form method="post" novalidate>
  {% csrf_token %}
  <input type="hidden" name="next" value="{{ next }}">
  <div class="field">
    <label for="id_token">{% translate "Code" %}</label>
    <input type="text" name="token" id="id_token" autocomplete="one-time-code" autocapitalize="none" spellcheck="false" maxlength="32" required autofocus>
    {% if form.token.errors %}
    <ul class="errors" role="alert">{% for error in form.token.errors %}<li>{{ error }}</li>{% endfor %}</ul>
    {% endif %}
  </div>
  <button class="btn btn-primary btn-block" type="submit">{% translate "Verify" %}</button>
</form>
<form method="post" action="{% url 'dashboard:logout' %}">
  {% csrf_token %}
  <button class="btn btn-block" type="submit">{% translate "Sign out" %}</button>
</form>
{% endblock %}
```

`dashboard/templates/dashboard/auth/otp_backup_codes.html`:

```django
{% extends "dashboard/auth/base_auth.html" %}
{% load i18n %}
{% block title %}{% translate "Backup codes" %} · Argus{% endblock %}
{% block card %}
<h1>{% translate "Two-factor sign-in is on" %}</h1>
<p>{% translate "Save these backup codes somewhere safe. Each one works once if you lose your phone. They will not be shown again." %}</p>
<ul class="codes">{% for code in codes %}<li>{{ code }}</li>{% endfor %}</ul>
<a class="btn btn-primary btn-block" href="{% url 'dashboard:overview' %}">{% translate "I have saved them" %}</a>
{% endblock %}
```

- [ ] **Step 9: Run the tests and check they pass**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard`
Expected: all dashboard tests pass (14 new). The Task 4 tests still pass because `login_as` now adds the second factor for admins, and the auth tests use a manager.

- [ ] **Step 10: Run the full suite.** Expected: all pass.

- [ ] **Step 11: Commit**

```bash
git add server/dashboard server/argus/urls.py
git commit -m "feat(dashboard): required TOTP 2FA for admins, backup codes, verify step, OTP admin site

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: Services: days, presence, durations, overview numbers

These are pure query services. They take already-scoped querysets or lists, so they are tested without HTTP and never see a request.

**Files:**
- Create: `server/dashboard/services/days.py`, `presence.py`, `durations.py`, `overview.py`
- Create: `server/dashboard/tests/test_presence.py`, `test_overview_numbers.py`
- Modify: `server/dashboard/tests/helpers.py`, `server/dashboard/tests/conftest.py`

- [ ] **Step 1: Add the test data builders**

Replace `dashboard/tests/helpers.py` with:

```python
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone
from django_otp import DEVICE_ID_SESSION_KEY
from django_otp.plugins.otp_totp.models import TOTPDevice

from analytics.models import DailySummary
from capture.models import Screenshot
from dashboard.services.twofactor import otp_required
from devices.models import Device
from monitoring.models import ActivityEvent, Employee, Session, WindowsAccount

PASSWORD = "Correct-Horse-Battery-9"
DHAKA = ZoneInfo("Asia/Dhaka")


def login_as(client, user, otp=None):
    """Sign `user` in as a completed dashboard login would.

    For roles that need 2FA (or with otp=True) it also stores a confirmed TOTP device in the session
    under DEVICE_ID_SESSION_KEY, exactly what django_otp.login() does. OTPMiddleware then marks the
    user verified on every request, so tests never depend on the current 30-second code.
    """
    client.force_login(user)
    if otp is None:
        otp = otp_required(user)
    if otp:
        device = TOTPDevice.objects.filter(user=user, confirmed=True).first() or TOTPDevice.objects.create(
            user=user, name="Test phone", confirmed=True
        )
        session = client.session
        session[DEVICE_ID_SESSION_KEY] = device.persistent_id
        session.save()
    return client


def local(day, hour, minute=0):
    """An aware datetime at hour:minute on `day` in Asia/Dhaka."""
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=DHAKA)


def make_employee(company, name, department=None, online=True):
    """An employee with a PC, a mapped Windows account and an open session (as .device and .session)."""
    employee = Employee.objects.create(company=company, name=name, department=department)
    employee.device = Device.objects.create(
        company=company,
        hostname=f"{name}-PC",
        os_version="Windows 11",
        agent_version="0.1.0",
        status=Device.Status.ONLINE if online else Device.Status.OFFLINE,
    )
    account = WindowsAccount.objects.create(
        company=company, sid=f"S-1-5-21-{uuid.uuid4().int % 10**9}", username=name.lower(), employee=employee
    )
    employee.session = Session.objects.create(
        company=company,
        device=employee.device,
        windows_account=account,
        client_session_id=uuid.uuid4(),
        started_at=timezone.now() - timedelta(days=30),
    )
    return employee


def add_event(employee, start, end, app="chrome.exe", domain="", title="", idle=False):
    return ActivityEvent.objects.create(
        company=employee.company, session=employee.session, employee=employee, event_id=uuid.uuid4(),
        start=start, end=end, app=app, domain=domain, title=title, idle=idle,
    )


def add_summary(employee, day, **fields):
    return DailySummary.objects.create(company=employee.company, employee=employee, date=day, **fields)


def add_shot(employee, taken_at, monitor=0):
    return Screenshot.objects.create(
        company=employee.company, session=employee.session, employee=employee, taken_at=taken_at,
        monitor=monitor, object_key=f"{employee.company_id}/shots/{uuid.uuid4().hex}.webp", size=1000, sha256="0" * 64,
    )
```

Replace `dashboard/tests/conftest.py` with:

```python
from types import SimpleNamespace

import pytest

from accounts.models import Role, User
from companies.models import Department
from dashboard.tests.helpers import PASSWORD, login_as, make_employee


@pytest.fixture
def make_user(db):
    def make(role, company=None, email=None, departments=()):
        user = User.objects.create_user(email or f"{role}@argus.test", PASSWORD, role=role, company=company)
        if departments:
            user.managed_departments.set(departments)
        return user

    return make


@pytest.fixture
def company_admin(make_user, company):
    return make_user(Role.COMPANY_ADMIN, company, email="admin@este.test")


@pytest.fixture
def super_admin(make_user):
    return make_user(Role.SUPER_ADMIN, email="root@nexity.test")


@pytest.fixture
def admin_client(client, company_admin):
    """A company admin who has fully signed in: password plus a verified second factor."""
    return login_as(client, company_admin)


@pytest.fixture
def super_client(client, super_admin):
    return login_as(client, super_admin)


@pytest.fixture
def world(company, other_company):
    """Este Medical with two departments and an employee in each, plus one employee in another company."""
    pharmacy = Department.objects.create(company=company, name="Pharmacy")
    sales = Department.objects.create(company=company, name="Sales")
    return SimpleNamespace(
        company=company,
        pharmacy=pharmacy,
        sales=sales,
        rahim=make_employee(company, "Rahim", pharmacy),
        karim=make_employee(company, "Karim", sales),
        outsider=make_employee(other_company, "Outsider"),
    )
```

- [ ] **Step 2: Write the failing tests**

`dashboard/tests/test_presence.py`:

```python
from datetime import timedelta

import pytest
from django.utils import timezone

from dashboard.services.presence import IDLE, OFFLINE, ONLINE, presence_for
from dashboard.tests.helpers import add_event, make_employee

pytestmark = pytest.mark.django_db


def test_status_and_current_app(world, company):
    now = timezone.now()
    add_event(world.rahim, now - timedelta(minutes=3), now - timedelta(seconds=20), app="excel.exe", title="Stock.xlsx")
    add_event(world.karim, now - timedelta(minutes=10), now - timedelta(minutes=4), app="chrome.exe")
    add_event(world.karim, now - timedelta(minutes=4), now - timedelta(seconds=30), app="chrome.exe", idle=True)
    asleep = make_employee(company, "Asleep", online=False)
    add_event(asleep, now - timedelta(minutes=2), now - timedelta(minutes=1), app="word.exe")
    quiet = make_employee(company, "Quiet")
    add_event(quiet, now - timedelta(hours=1), now - timedelta(minutes=30), app="old.exe")

    result = presence_for([world.rahim, world.karim, asleep, quiet], now)

    assert [(p.employee.name, p.status, p.app) for p in result] == [
        ("Rahim", ONLINE, "excel.exe"),
        ("Karim", IDLE, "chrome.exe"),
        ("Asleep", OFFLINE, ""),
        ("Quiet", ONLINE, ""),
    ]
    assert result[0].title == "Stock.xlsx"
    assert str(result[2].status_label) == "Offline"


def test_ended_session_or_revoked_device_is_offline(world):
    now = timezone.now()
    add_event(world.rahim, now - timedelta(minutes=1), now, app="excel.exe")
    add_event(world.karim, now - timedelta(minutes=1), now, app="excel.exe")
    world.rahim.session.ended_at = now
    world.rahim.session.save()
    world.karim.device.revoked = True
    world.karim.device.save()
    assert [p.status for p in presence_for([world.rahim, world.karim], now)] == [OFFLINE, OFFLINE]
```

`dashboard/tests/test_overview_numbers.py`:

```python
from datetime import date, datetime, timedelta, timezone as dt_tz

import pytest
from django.utils import timezone

from alerts.models import Alert
from analytics.models import DailySummary
from analytics.rollup import day_bounds
from dashboard.services.days import local_today, parse_day
from dashboard.services.durations import Row, durations_by, with_shares
from dashboard.services.overview import day_totals, merged_top_apps, recent_alerts
from dashboard.tests.helpers import add_event, add_summary
from monitoring.models import ActivityEvent

pytestmark = pytest.mark.django_db
DAY = date(2026, 11, 20)


def test_day_totals(world):
    add_summary(world.rahim, DAY, productive_s=3600, unproductive_s=600, neutral_s=300, idle_s=120)
    add_summary(world.karim, DAY, productive_s=1800, idle_s=60)
    add_summary(world.karim, DAY - timedelta(days=1), productive_s=9999)
    assert day_totals(DailySummary.objects.filter(date=DAY)) == {
        "productive_s": 5400, "unproductive_s": 600, "neutral_s": 300, "idle_s": 180,
    }
    assert day_totals(DailySummary.objects.none()) == {
        "productive_s": 0, "unproductive_s": 0, "neutral_s": 0, "idle_s": 0,
    }


def test_merged_top_apps(world):
    add_summary(world.rahim, DAY, top_apps=[{"app": "chrome.exe", "seconds": 600}, {"app": "excel.exe", "seconds": 300}])
    add_summary(world.karim, DAY, top_apps=[{"app": "chrome.exe", "seconds": 100}, {"app": "word.exe", "seconds": 900}])
    rows = merged_top_apps(DailySummary.objects.filter(date=DAY), limit=2)
    assert rows == [Row("word.exe", 900, 100.0), Row("chrome.exe", 700, 77.8)]


def test_durations_clip_to_the_day_and_skip_idle_and_blank(world):
    start, end = day_bounds(DAY, "Asia/Dhaka")
    add_event(world.rahim, start - timedelta(minutes=30), start + timedelta(minutes=30), domain="youtube.com")
    add_event(world.rahim, start + timedelta(hours=9), start + timedelta(hours=10), domain="daraz.com.bd")
    add_event(world.karim, start + timedelta(hours=9), start + timedelta(hours=9, minutes=20), domain="youtube.com")
    add_event(world.karim, start + timedelta(hours=11), start + timedelta(hours=12), domain="youtube.com", idle=True)
    add_event(world.karim, start + timedelta(hours=12), start + timedelta(hours=13), app="excel.exe")
    add_event(world.karim, end - timedelta(minutes=10), end + timedelta(hours=2), domain="facebook.com")
    events = ActivityEvent.objects.all()

    domains = durations_by("domain", events, start, end)
    assert [(r.label, r.seconds) for r in domains] == [
        ("daraz.com.bd", 3600), ("youtube.com", 3000), ("facebook.com", 600),
    ]
    assert [r.label for r in durations_by("domain", events, start, end, limit=1)] == ["daraz.com.bd"]
    apps = durations_by("app", events, start, end)
    assert [(r.label, r.seconds) for r in apps] == [("chrome.exe", 7200), ("excel.exe", 3600)]
    with pytest.raises(ValueError):
        durations_by("title", events, start, end)


def test_recent_alerts_newest_first_and_limited(world, company):
    now = timezone.now()
    for i in range(12):
        Alert.objects.create(
            company=company, type="tamper", severity="high", dedupe_key=f"k{i}",
            employee=world.rahim, created_at=now - timedelta(minutes=i),
        )
    alerts = recent_alerts(Alert.objects.all())
    assert len(alerts) == 10
    assert alerts[0].dedupe_key == "k0" and alerts[-1].dedupe_key == "k9"


def test_with_shares_drops_zero_and_scales_to_the_largest():
    assert with_shares([("a", 50), ("b", 0), ("c", 200)]) == [Row("a", 50, 25.0), Row("c", 200, 100.0)]
    assert with_shares([]) == []


def test_local_today_and_parse_day(company):
    now = datetime(2026, 11, 24, 19, 0, tzinfo=dt_tz.utc)  # 01:00 on the 25th in Dhaka
    assert local_today(company, now) == date(2026, 11, 25)
    assert parse_day("2026-11-20", company, now) == date(2026, 11, 20)
    assert parse_day("", company, now) == date(2026, 11, 25)
    assert parse_day(None, company, now) == date(2026, 11, 25)
    assert parse_day("nonsense", company, now) == date(2026, 11, 25)
    assert parse_day("2027-01-01", company, now) == date(2026, 11, 25)
```

- [ ] **Step 3: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_presence.py dashboard/tests/test_overview_numbers.py`
Expected: FAIL (`ModuleNotFoundError: No module named 'dashboard.services.presence'`).

- [ ] **Step 4: Implement**

`dashboard/services/days.py`:

```python
from datetime import date
from zoneinfo import ZoneInfo

from django.utils import timezone


def local_today(company, now=None):
    """Today's date in the company's time zone."""
    return (now or timezone.now()).astimezone(ZoneInfo(company.timezone)).date()


def parse_day(value, company, now=None):
    """`?date=YYYY-MM-DD`. Missing, malformed or future values give company-local today."""
    today = local_today(company, now)
    if not value:
        return today
    try:
        day = date.fromisoformat(value)
    except ValueError:
        return today
    return min(day, today)
```

`dashboard/services/presence.py`:

```python
from dataclasses import dataclass
from datetime import timedelta

from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from devices.models import Device
from monitoring.models import ActivityEvent, Session

RECENT = timedelta(minutes=5)
ONLINE, IDLE, OFFLINE = "online", "idle", "offline"
STATUS_LABELS = {ONLINE: _("Online"), IDLE: _("Idle"), OFFLINE: _("Offline")}


@dataclass(frozen=True)
class Presence:
    employee: object
    status: str
    app: str = ""
    title: str = ""

    @property
    def status_label(self):
        return STATUS_LABELS[self.status]


def presence_for(employees, now=None):
    """Presence for each employee, in the order given. `employees` must already be scoped.

    Online needs an open Windows session on a device the server currently sees as online
    (devices.auth marks it online on every request, alerts.engine marks it offline after
    ARGUS_DEVICE_OFFLINE_SECONDS). Idle comes from the latest activity event in the last 5 minutes,
    which also gives the current app and window title.
    """
    now = now or timezone.now()
    employees = list(employees)
    ids = [e.pk for e in employees]
    connected = set(
        Session.objects.filter(
            windows_account__employee_id__in=ids,
            ended_at__isnull=True,
            device__status=Device.Status.ONLINE,
            device__revoked=False,
        ).values_list("windows_account__employee_id", flat=True)
    )
    latest = {
        e.employee_id: e
        for e in ActivityEvent.objects.filter(employee_id__in=ids, end__gte=now - RECENT, start__lte=now)
        .order_by("employee_id", "-end")
        .distinct("employee_id")
        .only("employee", "app", "title", "idle", "end")
    }
    result = []
    for employee in employees:
        event = latest.get(employee.pk)
        if employee.pk not in connected:
            result.append(Presence(employee, OFFLINE))
            continue
        status = IDLE if event is not None and event.idle else ONLINE
        result.append(Presence(employee, status, event.app if event else "", event.title if event else ""))
    return result
```

`dashboard/services/durations.py`:

```python
from dataclasses import dataclass

from django.db.models import DurationField, ExpressionWrapper, F, Sum, Value
from django.db.models.functions import Greatest, Least

FIELDS = ("app", "domain")


@dataclass(frozen=True)
class Row:
    """One ranked line: a label, its seconds, and its bar length as a percentage of the largest row."""

    label: str
    seconds: int
    share: float


def with_shares(pairs):
    pairs = [(label, seconds) for label, seconds in pairs if seconds > 0]
    top = max((seconds for _, seconds in pairs), default=0)
    return [Row(label, seconds, round(seconds * 100 / top, 1)) for label, seconds in pairs]


def durations_by(field, events, start, end, limit=None):
    """Seconds of non-idle activity per app or domain, with each event clipped to [start, end). Largest first.

    `events` must already be scoped. Blank values (no domain) are skipped.
    """
    if field not in FIELDS:
        raise ValueError(f"durations_by field must be one of {FIELDS}, not {field!r}")
    clipped = ExpressionWrapper(
        Least(F("end"), Value(end)) - Greatest(F("start"), Value(start)), output_field=DurationField()
    )
    rows = (
        events.filter(idle=False, start__lt=end, end__gt=start)
        .exclude(**{field: ""})
        .values(field)
        .annotate(total=Sum(clipped))
        .order_by("-total", field)
    )
    if limit is not None:
        rows = rows[:limit]
    return with_shares([(r[field], int(r["total"].total_seconds())) for r in rows])
```

`dashboard/services/overview.py`:

```python
from collections import Counter

from django.db.models import Sum

from dashboard.services.durations import with_shares

TOTAL_FIELDS = ("productive_s", "unproductive_s", "neutral_s", "idle_s")


def day_totals(summaries):
    """Summed DailySummary seconds for an already-scoped, single-day queryset."""
    sums = summaries.aggregate(**{f: Sum(f) for f in TOTAL_FIELDS})
    return {f: sums[f] or 0 for f in TOTAL_FIELDS}


def merged_top_apps(summaries, limit=5):
    """Merge each summary's top_apps list ({"app", "seconds"}) into one ranking."""
    totals = Counter()
    for top in summaries.values_list("top_apps", flat=True):
        for item in top or []:
            totals[item["app"]] += int(item.get("seconds") or 0)
    ranked = sorted(totals.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    return with_shares(ranked)


def recent_alerts(alerts, limit=10):
    return list(alerts.select_related("employee").order_by("-created_at")[:limit])
```

- [ ] **Step 5: Run the tests and check they pass**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_presence.py dashboard/tests/test_overview_numbers.py`
Expected: 8 passed.

- [ ] **Step 6: Run the full suite.** Expected: all pass.

- [ ] **Step 7: Commit**

```bash
git add server/dashboard
git commit -m "feat(dashboard): presence, day totals, top apps and domain/app duration services

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: Services: day timeline and employee rows

**Files:**
- Create: `server/dashboard/services/timeline.py`, `employees.py`
- Create: `server/dashboard/tests/test_timeline.py`, `test_employee_rows.py`

- [ ] **Step 1: Write the failing tests**

`dashboard/tests/test_timeline.py`:

```python
from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from analytics.models import ProductivityRule
from analytics.rollup import day_bounds
from dashboard.services.timeline import build_timeline, day_timeline
from dashboard.tests.helpers import add_event
from monitoring.models import ActivityEvent

DHAKA = ZoneInfo("Asia/Dhaka")
DAY = date(2026, 11, 24)
START, END = day_bounds(DAY, "Asia/Dhaka")


def at(hour, minute=0, day=24):
    return datetime(2026, 11, day, hour, minute, tzinfo=DHAKA)


def ev(start, end, app="excel.exe", domain="", idle=False, title=""):
    return SimpleNamespace(start=start, end=end, app=app, domain=domain, idle=idle, title=title)


def neutral(app, domain):
    return "neutral"


def test_segment_is_positioned_as_percent_of_the_local_day():
    seg = build_timeline([ev(at(6), at(12))], START, END, neutral).segments[0]
    assert (seg.left, seg.width, seg.category, seg.seconds) == (25.0, 25.0, "neutral", 21600)


def test_event_from_before_midnight_is_clipped_to_the_day_start():
    seg = build_timeline([ev(at(23, 30, day=23), at(0, 30))], START, END, neutral).segments[0]
    assert (seg.left, seg.width, seg.seconds) == (0.0, 2.083, 1800)
    assert seg.start == START


def test_event_past_midnight_is_clipped_to_the_day_end():
    seg = build_timeline([ev(at(23), at(1, day=25))], START, END, neutral).segments[0]
    assert (seg.left, seg.width, seg.seconds) == (95.833, 4.167, 3600)
    assert seg.end == END


def test_events_outside_the_day_or_empty_are_dropped():
    events = [ev(at(22, day=23), at(23, day=23)), ev(at(9), at(9)), ev(at(1, day=25), at(2, day=25))]
    assert build_timeline(events, START, END, neutral).segments == []


def test_idle_is_its_own_lane_and_categories_come_from_the_classifier():
    def classify(app, domain):
        return "unproductive" if domain == "youtube.com" else "productive"

    events = [
        ev(at(11), at(11, 15), app="chrome.exe", domain="youtube.com"),
        ev(at(9), at(10)),
        ev(at(10), at(10, 30), idle=True),
    ]
    timeline = build_timeline(events, START, END, classify)
    assert [s.start for s in timeline.segments] == [at(9), at(10), at(11)]
    assert [s.category for s in timeline.active] == ["productive", "unproductive"]
    assert [s.category for s in timeline.idle] == ["idle"]
    assert (timeline.active_s, timeline.idle_s) == (4500, 1800)
    assert str(timeline.idle[0].label) == "Idle"


@pytest.mark.django_db
def test_day_timeline_uses_the_employees_department_rules(world, company):
    ProductivityRule.objects.create(
        company=company, department=world.pharmacy, match_type="app", pattern="excel.exe", category="productive"
    )
    ProductivityRule.objects.create(company=company, match_type="app", pattern="excel.exe", category="unproductive")
    add_event(world.rahim, at(9), at(10), app="excel.exe")
    add_event(world.karim, at(9), at(10), app="excel.exe")
    add_event(world.rahim, at(9, day=23), at(10, day=23), app="excel.exe")
    events = ActivityEvent.objects.all()
    assert [s.category for s in day_timeline(world.rahim, events, DAY).segments] == ["productive"]
    assert [s.category for s in day_timeline(world.karim, events, DAY).segments] == ["unproductive"]
```

`dashboard/tests/test_employee_rows.py`:

```python
from datetime import timedelta

import pytest
from django.utils import timezone

from analytics.models import DailySummary
from dashboard.services.days import local_today
from dashboard.services.employees import employee_rows, productivity
from dashboard.tests.helpers import add_event, add_summary


def test_productivity_percent():
    assert productivity(0, 0, 0) is None
    assert productivity(1800, 900, 900) == 50.0
    assert productivity(0, 600, 0) == 0.0


@pytest.mark.django_db
def test_employee_rows_combine_presence_and_todays_summary(world):
    now = timezone.now()
    today = local_today(world.company, now)
    add_summary(world.rahim, today, productive_s=1800, unproductive_s=900, neutral_s=900, idle_s=600)
    add_event(world.rahim, now - timedelta(minutes=1), now)
    rows = employee_rows([world.karim, world.rahim], DailySummary.objects.filter(date=today), now)
    assert [(r.employee.name, r.presence.status, r.active_s, r.productivity) for r in rows] == [
        ("Karim", "online", 0, None),
        ("Rahim", "online", 3600, 50.0),
    ]
```

- [ ] **Step 2: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_timeline.py dashboard/tests/test_employee_rows.py`
Expected: FAIL (`ModuleNotFoundError: No module named 'dashboard.services.timeline'`).

- [ ] **Step 3: Implement**

`dashboard/services/timeline.py`:

```python
from dataclasses import dataclass
from datetime import datetime

from django.utils.translation import gettext_lazy as _

from analytics.classify import Classifier
from analytics.rollup import day_bounds

IDLE = "idle"
CATEGORY_LABELS = {
    "productive": _("Productive"),
    "unproductive": _("Unproductive"),
    "neutral": _("Neutral"),
    IDLE: _("Idle"),
}


@dataclass(frozen=True)
class Segment:
    """One activity event on the day bar. left and width are percentages of the local day."""

    left: float
    width: float
    category: str
    seconds: int
    start: datetime
    end: datetime
    app: str
    title: str
    domain: str

    @property
    def label(self):
        return CATEGORY_LABELS[self.category]


@dataclass(frozen=True)
class Timeline:
    segments: list

    @property
    def active(self):
        return [s for s in self.segments if s.category != IDLE]

    @property
    def idle(self):
        return [s for s in self.segments if s.category == IDLE]

    @property
    def active_s(self):
        return sum(s.seconds for s in self.active)

    @property
    def idle_s(self):
        return sum(s.seconds for s in self.idle)


def build_timeline(events, start, end, classify):
    """Lay events out on the day [start, end). Each event is clipped to the day; `classify(app, domain)`
    gives the category of non-idle events. Positions use the real day length, so DST days still add up to 100%."""
    span = (end - start).total_seconds()
    segments = []
    for e in events:
        s, f = max(e.start, start), min(e.end, end)
        if f <= s:
            continue
        segments.append(
            Segment(
                left=round((s - start).total_seconds() * 100 / span, 3),
                width=round((f - s).total_seconds() * 100 / span, 3),
                category=IDLE if e.idle else classify(e.app, e.domain),
                seconds=int((f - s).total_seconds()),
                start=s,
                end=f,
                app=e.app,
                title=e.title,
                domain=e.domain,
            )
        )
    segments.sort(key=lambda seg: seg.start)
    return Timeline(segments)


def day_timeline(employee, events, day):
    """The employee's timeline for one company-local day. `events` must already be scoped."""
    start, end = day_bounds(day, employee.company.timezone)
    rows = (
        events.filter(employee=employee, start__lt=end, end__gt=start)
        .order_by("start")
        .only("start", "end", "app", "title", "domain", "idle")
    )
    classifier = Classifier(employee.company_id, employee.department_id)
    return build_timeline(rows, start, end, classifier.classify)
```

`dashboard/services/employees.py`:

```python
from dataclasses import dataclass

from dashboard.services.presence import Presence, presence_for


@dataclass(frozen=True)
class EmployeeRow:
    employee: object
    presence: Presence
    active_s: int
    productivity: float | None


def productivity(productive_s, unproductive_s, neutral_s):
    """productive / (productive + unproductive + neutral) as a percentage, or None when there is no active time."""
    total = productive_s + unproductive_s + neutral_s
    return productive_s * 100 / total if total else None


def employee_rows(employees, summaries, now=None):
    """One row per employee, in order. `employees` and `summaries` (one day) must already be scoped."""
    presences = presence_for(employees, now)
    by_employee = {s.employee_id: s for s in summaries.filter(employee_id__in=[p.employee.pk for p in presences])}
    rows = []
    for p in presences:
        s = by_employee.get(p.employee.pk)
        prod, unprod, neutral = (s.productive_s, s.unproductive_s, s.neutral_s) if s else (0, 0, 0)
        rows.append(EmployeeRow(p.employee, p, prod + unprod + neutral, productivity(prod, unprod, neutral)))
    return rows
```

- [ ] **Step 4: Run the tests and check they pass**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_timeline.py dashboard/tests/test_employee_rows.py`
Expected: 8 passed.

- [ ] **Step 5: Run the full suite.** Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add server/dashboard
git commit -m "feat(dashboard): day timeline layout and employee list row services

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 8: Employee detail: Timeline and Activity tabs

**Files:**
- Create: `server/dashboard/views/employees.py`
- Create: `server/dashboard/templates/dashboard/employees/detail_base.html`, `timeline.html`, `activity.html`
- Create: `server/dashboard/templates/dashboard/partials/duration_table.html`
- Create: `server/dashboard/tests/test_employee_detail.py`
- Modify: `server/dashboard/urls.py`

- [ ] **Step 1: Write the failing tests** (`dashboard/tests/test_employee_detail.py`)

```python
from datetime import date

import pytest

from analytics.models import ProductivityRule
from dashboard.services.days import local_today
from dashboard.tests.helpers import add_event, local

pytestmark = pytest.mark.django_db
PAST = date(2026, 11, 20)


def test_timeline_tab_positions_segments_in_local_time(admin_client, world, company):
    ProductivityRule.objects.create(company=company, match_type="app", pattern="excel.exe", category="productive")
    add_event(world.rahim, local(PAST, 6), local(PAST, 12), app="excel.exe", title="Stock.xlsx")
    add_event(world.rahim, local(PAST, 12), local(PAST, 13), idle=True)
    r = admin_client.get(f"/app/employees/{world.rahim.pk}/?date=2026-11-20")
    assert r.status_code == 200
    html = r.content.decode()
    assert 'class="seg cat-productive" style="left: 25.0%; width: 25.0%"' in html
    assert 'class="seg cat-idle" style="left: 50.0%; width: 4.167%"' in html
    assert "06:00–12:00" in html and "Stock.xlsx" in html
    for label in ("Productive", "Unproductive", "Neutral", "Idle"):
        assert label in html
    assert r.context["prev_day"] == date(2026, 11, 19)
    assert r.context["next_day"] == date(2026, 11, 21)
    assert 'href="?date=2026-11-19"' in html and 'href="?date=2026-11-21"' in html


def test_date_defaults_to_local_today_and_ignores_bad_or_future_dates(admin_client, world, company):
    today = local_today(company)
    for query in ("", "?date=garbage", "?date=2999-01-01"):
        r = admin_client.get(f"/app/employees/{world.rahim.pk}/{query}")
        assert r.context["day"] == today and r.context["next_day"] is None
        assert b'aria-disabled="true"' in r.content


def test_activity_tab_lists_apps_and_domains_for_the_day(admin_client, world):
    add_event(world.rahim, local(PAST, 9), local(PAST, 10), app="chrome.exe", domain="daraz.com.bd")
    add_event(world.rahim, local(PAST, 10), local(PAST, 10, 30), app="excel.exe")
    add_event(world.karim, local(PAST, 9), local(PAST, 12), app="word.exe")
    r = admin_client.get(f"/app/employees/{world.rahim.pk}/activity?date=2026-11-20")
    assert [(row.label, row.seconds) for row in r.context["apps"]] == [("chrome.exe", 3600), ("excel.exe", 1800)]
    assert [(row.label, row.seconds) for row in r.context["domains"]] == [("daraz.com.bd", 3600)]
    html = r.content.decode()
    assert 'data-label="Time"' in html and "1h 00m" in html and "30m" in html
    assert f'href="/app/employees/{world.rahim.pk}/activity?date=2026-11-20" aria-current="page"' in html


def test_other_company_employee_is_404(admin_client, world):
    assert admin_client.get(f"/app/employees/{world.outsider.pk}/").status_code == 404
    assert admin_client.get(f"/app/employees/{world.outsider.pk}/activity").status_code == 404
```

- [ ] **Step 2: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_employee_detail.py`
Expected: FAIL (404 for every URL: the routes do not exist yet).

- [ ] **Step 3: Write the views** (`dashboard/views/employees.py`)

```python
from datetime import timedelta

from django.shortcuts import render
from django.utils import timezone

from analytics.rollup import day_bounds
from dashboard.scoping import get_scoped_or_404, scoped
from dashboard.services.days import local_today, parse_day
from dashboard.services.durations import durations_by
from dashboard.services.presence import presence_for
from dashboard.services.timeline import day_timeline
from monitoring.models import ActivityEvent, Employee


def _detail(request, pk, tab):
    """The employee (404 outside the viewer's scope), the chosen local day, and the shared tab context."""
    employee = get_scoped_or_404(Employee.objects.select_related("department", "company"), request, pk=pk)
    now = timezone.now()
    today = local_today(request.company, now)
    day = parse_day(request.GET.get("date"), request.company, now)
    context = {
        "nav": "employees",
        "tab": tab,
        "employee": employee,
        "presence": presence_for([employee], now)[0],
        "day": day,
        "today": today,
        "prev_day": day - timedelta(days=1),
        "next_day": day + timedelta(days=1) if day < today else None,
    }
    return employee, day, context


def employee_timeline(request, pk):
    employee, day, context = _detail(request, pk, "timeline")
    context["timeline"] = day_timeline(employee, scoped(ActivityEvent.objects.all(), request), day)
    return render(request, "dashboard/employees/timeline.html", context)


def employee_activity(request, pk):
    employee, day, context = _detail(request, pk, "activity")
    start, end = day_bounds(day, request.company.timezone)
    events = scoped(ActivityEvent.objects.filter(employee=employee), request)
    context["apps"] = durations_by("app", events, start, end)
    context["domains"] = durations_by("domain", events, start, end)
    return render(request, "dashboard/employees/activity.html", context)
```

- [ ] **Step 4: Add the URLs**

Replace `dashboard/urls.py` with:

```python
from django.urls import path

from dashboard.views import auth, company, employees, overview, twofactor

app_name = "dashboard"

urlpatterns = [
    path("login", auth.login_view, name="login"),
    path("logout", auth.logout_view, name="logout"),
    path("2fa/setup", twofactor.otp_setup, name="otp_setup"),
    path("2fa/verify", twofactor.otp_verify, name="otp_verify"),
    path("switch-company", company.switch_company, name="switch_company"),
    path("", overview.overview, name="overview"),
    path("employees/<int:pk>/", employees.employee_timeline, name="employee_timeline"),
    path("employees/<int:pk>/activity", employees.employee_activity, name="employee_activity"),
]
```

- [ ] **Step 5: Write the templates**

`dashboard/templates/dashboard/employees/detail_base.html` (Task 9 adds the Screenshots tab):

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{{ employee.name }} · Argus{% endblock %}
{% block content %}
<div class="page-head">
  <div>
    <h1>{{ employee.name }}</h1>
    <span class="muted">{{ employee.department.name|default:_("No department") }}</span>
  </div>
  <span class="badge"><span class="dot dot-{{ presence.status }}" aria-hidden="true"></span>{{ presence.status_label }}</span>
</div>
<nav class="tabs" aria-label="{% translate 'Employee views' %}">
  <a href="{% url 'dashboard:employee_timeline' employee.pk %}?date={{ day|date:'Y-m-d' }}"{% if tab == "timeline" %} aria-current="page"{% endif %}>{% translate "Timeline" %}</a>
  <a href="{% url 'dashboard:employee_activity' employee.pk %}?date={{ day|date:'Y-m-d' }}"{% if tab == "activity" %} aria-current="page"{% endif %}>{% translate "Activity" %}</a>
</nav>
<div class="datebar">
  <a class="btn" href="?date={{ prev_day|date:'Y-m-d' }}" aria-label="{% translate 'Previous day' %}">‹</a>
  <form method="get">
    <label class="visually-hidden" for="date">{% translate "Date" %}</label>
    <input type="date" id="date" name="date" value="{{ day|date:'Y-m-d' }}" max="{{ today|date:'Y-m-d' }}" data-autosubmit>
    <noscript><button class="btn" type="submit">{% translate "Go" %}</button></noscript>
  </form>
  {% if next_day %}
  <a class="btn" href="?date={{ next_day|date:'Y-m-d' }}" aria-label="{% translate 'Next day' %}">›</a>
  {% else %}
  <span class="btn" aria-disabled="true" aria-label="{% translate 'Next day' %}">›</span>
  {% endif %}
</div>
{% block tab %}{% endblock %}
{% endblock %}
```

`dashboard/templates/dashboard/employees/timeline.html`:

```django
{% extends "dashboard/employees/detail_base.html" %}
{% load i18n l10n argus_tags %}
{% block tab %}
<section class="card section" aria-labelledby="h-day">
  <div class="page-head">
    <h2 id="h-day">{% translate "Day timeline" %}</h2>
    <span class="muted">{% blocktranslate trimmed with active=timeline.active_s|hm idle=timeline.idle_s|hm %}Active {{ active }} · Idle {{ idle }}{% endblocktranslate %}</span>
  </div>
  <div class="lane">
    <span class="lane-label">{% translate "Activity" %}</span>
    <div class="timeline" role="img" aria-label="{% translate 'Activity across the day, coloured by category' %}">
      {% for s in timeline.active %}<span class="seg cat-{{ s.category }}" style="left: {{ s.left|unlocalize }}%; width: {{ s.width|unlocalize }}%" title="{{ s.start|time:'H:i' }}–{{ s.end|time:'H:i' }} · {{ s.app }}{% if s.title %} — {{ s.title }}{% endif %}"></span>{% endfor %}
    </div>
  </div>
  <div class="lane">
    <span class="lane-label">{% translate "Idle" %}</span>
    <div class="timeline timeline-idle" role="img" aria-label="{% translate 'Idle time across the day' %}">
      {% for s in timeline.idle %}<span class="seg cat-idle" style="left: {{ s.left|unlocalize }}%; width: {{ s.width|unlocalize }}%" title="{{ s.start|time:'H:i' }}–{{ s.end|time:'H:i' }}"></span>{% endfor %}
    </div>
  </div>
  <div class="ticks" aria-hidden="true"><span>00</span><span>06</span><span>12</span><span>18</span><span>24</span></div>
  <ul class="legend">
    <li><span class="swatch cat-productive" aria-hidden="true"></span>{% translate "Productive" %}</li>
    <li><span class="swatch cat-unproductive" aria-hidden="true"></span>{% translate "Unproductive" %}</li>
    <li><span class="swatch cat-neutral" aria-hidden="true"></span>{% translate "Neutral" %}</li>
    <li><span class="swatch cat-idle" aria-hidden="true"></span>{% translate "Idle" %}</li>
  </ul>
</section>
{% if timeline.segments %}
<details class="card section">
  <summary>{% blocktranslate count n=timeline.segments|length %}{{ n }} event{% plural %}{{ n }} events{% endblocktranslate %}</summary>
  <table class="table stack">
    <thead>
      <tr>
        <th scope="col">{% translate "Time" %}</th>
        <th scope="col">{% translate "App" %}</th>
        <th scope="col">{% translate "Window or site" %}</th>
        <th scope="col">{% translate "Category" %}</th>
      </tr>
    </thead>
    <tbody>
      {% for s in timeline.segments %}
      <tr>
        <td data-label="{% translate 'Time' %}">{{ s.start|time:"H:i" }}–{{ s.end|time:"H:i" }}</td>
        <td data-label="{% translate 'App' %}">{{ s.app|default:"—" }}</td>
        <td data-label="{% translate 'Window or site' %}">{{ s.domain|default:s.title|default:"—" }}</td>
        <td data-label="{% translate 'Category' %}"><span class="badge"><span class="swatch cat-{{ s.category }}" aria-hidden="true"></span>{{ s.label }}</span></td>
      </tr>
      {% endfor %}
    </tbody>
  </table>
</details>
{% else %}
<p class="empty">{% translate "No activity recorded on this day." %}</p>
{% endif %}
{% endblock %}
```

`dashboard/templates/dashboard/employees/activity.html`:

```django
{% extends "dashboard/employees/detail_base.html" %}
{% load i18n %}
{% block tab %}
<div class="grid grid-2">
  <section class="card" aria-labelledby="h-apps">
    <h2 id="h-apps">{% translate "Applications" %}</h2>
    {% include "dashboard/partials/duration_table.html" with rows=apps heading=_("Application") %}
  </section>
  <section class="card" aria-labelledby="h-sites">
    <h2 id="h-sites">{% translate "Websites" %}</h2>
    {% include "dashboard/partials/duration_table.html" with rows=domains heading=_("Website") %}
  </section>
</div>
{% endblock %}
```

`dashboard/templates/dashboard/partials/duration_table.html`:

```django
{% load i18n l10n argus_tags %}
{% if rows %}
<table class="table stack">
  <thead>
    <tr><th scope="col">{{ heading }}</th><th scope="col" class="num">{% translate "Time" %}</th></tr>
  </thead>
  <tbody>
    {% for row in rows %}
    <tr>
      <td data-label="{{ heading }}">
        <div class="cell-main">
          <span>{{ row.label }}</span>
          <span class="meter" aria-hidden="true"><span style="width: {{ row.share|unlocalize }}%"></span></span>
        </div>
      </td>
      <td class="num" data-label="{% translate 'Time' %}">{{ row.seconds|hm }}</td>
    </tr>
    {% endfor %}
  </tbody>
</table>
{% else %}
<p class="empty">{% translate "Nothing recorded on this day." %}</p>
{% endif %}
```

- [ ] **Step 6: Run the tests and check they pass**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_employee_detail.py`
Expected: 4 passed.

- [ ] **Step 7: Run the full suite.** Expected: all pass.

- [ ] **Step 8: Commit**

```bash
git add server/dashboard
git commit -m "feat(dashboard): employee timeline and activity tabs with local-day picker

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 9: Screenshots tab and the audited media redirect

Images never leave the private bucket directly. Each one loads through `/app/media/screenshot/<pk>`: a scoped lookup, then a 302 to a 5-minute presigned URL.

Audit policy (one gallery view must not write hundreds of rows): the Screenshots tab writes **one** `SCREENSHOTS_VIEW_DAY` row per view (target `employee:<id>`, extra `date` and `count`). The media endpoint writes a `SCREENSHOT_VIEW` row **only** when called with `?open=1`, which the full-size lightbox sends. Gallery thumbnails use the plain URL and write nothing. Out-of-scope requests are 404 with no audit row either way.

**Files:**
- Create: `server/dashboard/views/media.py`
- Create: `server/dashboard/templates/dashboard/employees/screenshots.html`
- Create: `server/dashboard/tests/test_screenshots.py`
- Modify: `server/dashboard/views/employees.py`, `urls.py`, `templates/dashboard/employees/detail_base.html`, `server/audit/models.py`
- Create: `server/audit/migrations/0002_alter_auditlog_action.py` (generated by `makemigrations audit`)

- [ ] **Step 1: Write the failing tests** (`dashboard/tests/test_screenshots.py`)

```python
from datetime import date

import pytest

from accounts.models import Role
from audit.models import AuditLog
from dashboard.tests.helpers import add_shot, local, login_as

pytestmark = pytest.mark.django_db
PAST = date(2026, 11, 20)


@pytest.fixture
def presign(monkeypatch):
    calls = []

    def fake(key, ttl=300):
        calls.append((key, ttl))
        return "https://s3.test/signed?x=1"

    monkeypatch.setattr("capture.storage.presign_get", fake)
    return calls


def test_screenshots_tab_shows_the_days_gallery_and_audits_the_day_once(admin_client, company_admin, world):
    first = add_shot(world.rahim, local(PAST, 9))
    second = add_shot(world.rahim, local(PAST, 9, 5), monitor=1)
    add_shot(world.rahim, local(date(2026, 11, 19), 9))
    r = admin_client.get(f"/app/employees/{world.rahim.pk}/screenshots?date=2026-11-20")
    assert r.status_code == 200
    assert [s.pk for s in r.context["shots"]] == [first.pk, second.pk]
    html = r.content.decode()
    assert f'src="/app/media/screenshot/{first.pk}" loading="lazy"' in html
    assert f'href="/app/media/screenshot/{first.pk}?open=1" data-lightbox' in html
    assert '<dialog class="lightbox" id="lightbox"' in html
    assert "09:05" in html
    assert not AuditLog.objects.filter(action=AuditLog.Action.SCREENSHOT_VIEW).exists()
    row = AuditLog.objects.get(action=AuditLog.Action.SCREENSHOTS_VIEW_DAY)
    assert row.user == company_admin and row.company == world.company
    assert row.target == f"employee:{world.rahim.pk}" and row.extra == {"date": "2026-11-20", "count": 2}


def test_gallery_with_no_shots_still_audits_the_day_with_count_zero(admin_client, world):
    admin_client.get(f"/app/employees/{world.rahim.pk}/screenshots?date=2026-11-20")
    row = AuditLog.objects.get(action=AuditLog.Action.SCREENSHOTS_VIEW_DAY)
    assert row.extra == {"date": "2026-11-20", "count": 0}


def test_foreign_employee_gallery_is_404_and_not_audited(admin_client, world):
    assert admin_client.get(f"/app/employees/{world.outsider.pk}/screenshots").status_code == 404
    assert not AuditLog.objects.filter(action=AuditLog.Action.SCREENSHOTS_VIEW_DAY).exists()


def test_plain_media_redirects_without_an_audit_row(admin_client, world, presign):
    shot = add_shot(world.rahim, local(PAST, 9))
    r = admin_client.get(f"/app/media/screenshot/{shot.pk}")
    assert r.status_code == 302 and r["Location"] == "https://s3.test/signed?x=1"
    assert presign == [(shot.object_key, 300)]
    assert r["Cache-Control"] == "private, max-age=240"
    assert not AuditLog.objects.exists()


def test_media_with_open_audits_the_lightbox_view(admin_client, company_admin, world, presign):
    shot = add_shot(world.rahim, local(PAST, 9))
    r = admin_client.get(f"/app/media/screenshot/{shot.pk}?open=1")
    assert r.status_code == 302 and r["Location"] == "https://s3.test/signed?x=1"
    assert r["Cache-Control"] == "private, max-age=240"
    row = AuditLog.objects.get(action=AuditLog.Action.SCREENSHOT_VIEW)
    assert row.user == company_admin and row.company == world.company
    assert row.target == f"screenshot:{shot.pk}" and row.extra == {"employee": world.rahim.pk}


def test_other_open_values_do_not_audit(admin_client, world, presign):
    shot = add_shot(world.rahim, local(PAST, 9))
    for query in ("?open=0", "?open=", "?open=yes"):
        assert admin_client.get(f"/app/media/screenshot/{shot.pk}{query}").status_code == 302
    assert not AuditLog.objects.exists()


@pytest.mark.parametrize("query", ["", "?open=1"])
def test_foreign_screenshot_is_404_and_not_audited(admin_client, world, presign, query):
    shot = add_shot(world.outsider, local(PAST, 9))
    assert admin_client.get(f"/app/media/screenshot/{shot.pk}{query}").status_code == 404
    assert presign == []
    assert not AuditLog.objects.exists()


@pytest.mark.parametrize("query", ["", "?open=1"])
def test_manager_cannot_open_other_departments_screenshots(client, make_user, world, company, presign, query):
    manager = make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy])
    login_as(client, manager)
    other = add_shot(world.karim, local(PAST, 9))
    assert client.get(f"/app/media/screenshot/{other.pk}{query}").status_code == 404
    assert not AuditLog.objects.filter(action=AuditLog.Action.SCREENSHOT_VIEW).exists()
    assert client.get(f"/app/media/screenshot/{add_shot(world.rahim, local(PAST, 9)).pk}{query}").status_code == 302
    assert AuditLog.objects.filter(action=AuditLog.Action.SCREENSHOT_VIEW).count() == (1 if query else 0)
```

- [ ] **Step 2: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_screenshots.py`
Expected: FAIL (404: no such routes yet; `AttributeError` for `SCREENSHOTS_VIEW_DAY`).

- [ ] **Step 3: Implement**

`dashboard/views/media.py`:

```python
from django.http import HttpResponseRedirect
from django.views.decorators.http import require_GET

from audit.log import audit
from audit.models import AuditLog
from capture import storage
from capture.models import Screenshot
from dashboard.scoping import get_scoped_or_404

PRESIGN_TTL = 300
# Shorter than the URL's lifetime, so a cached redirect never points at an expired signature.
BROWSER_CACHE_SECONDS = 240


@require_GET
def screenshot(request, pk):
    """Scoped lookup, then a 302 to a 5-minute presigned URL. The bucket itself stays private.

    Gallery thumbnails load this plain URL and write no audit row (the Screenshots tab audits the whole day
    once). Only `?open=1`, sent by the full-size lightbox, writes a SCREENSHOT_VIEW row."""
    shot = get_scoped_or_404(Screenshot.objects.all(), request, pk=pk)
    if request.GET.get("open") == "1":
        audit(request, AuditLog.Action.SCREENSHOT_VIEW, target=f"screenshot:{shot.pk}", employee=shot.employee_id)
    response = HttpResponseRedirect(storage.presign_get(shot.object_key, ttl=PRESIGN_TTL))
    response["Cache-Control"] = f"private, max-age={BROWSER_CACHE_SECONDS}"
    return response
```

In `audit/models.py`, add to `AuditLog.Action` after `SCREENSHOT_VIEW`:

```python
        SCREENSHOTS_VIEW_DAY = "screenshots_view_day", _("Viewed a day of screenshots")
```

Then generate the migration: `docker compose -f docker-compose.dev.yml run --rm web python manage.py makemigrations audit` (creates `0002_alter_auditlog_action.py`).

In `dashboard/views/employees.py`, add `from audit.log import audit`, `from audit.models import AuditLog` and `from capture.models import Screenshot` to the imports and append:

```python
def employee_screenshots(request, pk):
    employee, day, context = _detail(request, pk, "screenshots")
    start, end = day_bounds(day, request.company.timezone)
    shots = scoped(Screenshot.objects.filter(employee=employee, taken_at__gte=start, taken_at__lt=end), request)
    context["shots"] = list(shots.order_by("taken_at", "monitor"))
    audit(
        request,
        AuditLog.Action.SCREENSHOTS_VIEW_DAY,
        target=f"employee:{employee.pk}",
        date=day.isoformat(),
        count=len(context["shots"]),
    )
    return render(request, "dashboard/employees/screenshots.html", context)
```

Replace `dashboard/urls.py` with:

```python
from django.urls import path

from dashboard.views import auth, company, employees, media, overview, twofactor

app_name = "dashboard"

urlpatterns = [
    path("login", auth.login_view, name="login"),
    path("logout", auth.logout_view, name="logout"),
    path("2fa/setup", twofactor.otp_setup, name="otp_setup"),
    path("2fa/verify", twofactor.otp_verify, name="otp_verify"),
    path("switch-company", company.switch_company, name="switch_company"),
    path("", overview.overview, name="overview"),
    path("employees/<int:pk>/", employees.employee_timeline, name="employee_timeline"),
    path("employees/<int:pk>/activity", employees.employee_activity, name="employee_activity"),
    path("employees/<int:pk>/screenshots", employees.employee_screenshots, name="employee_screenshots"),
    path("media/screenshot/<int:pk>", media.screenshot, name="screenshot_media"),
]
```

In `dashboard/templates/dashboard/employees/detail_base.html`, add the third tab right after the Activity tab link (the gallery `<img>` uses the plain media URL; the anchor, which feeds the lightbox's full-size image through `argus.js`, carries `?open=1`):

```django
  <a href="{% url 'dashboard:employee_screenshots' employee.pk %}?date={{ day|date:'Y-m-d' }}"{% if tab == "screenshots" %} aria-current="page"{% endif %}>{% translate "Screenshots" %}</a>
```

`dashboard/templates/dashboard/employees/screenshots.html`:

```django
{% extends "dashboard/employees/detail_base.html" %}
{% load i18n %}
{% block tab %}
{% if shots %}
<ul class="gallery">
  {% for shot in shots %}
  <li>
    <a href="{% url 'dashboard:screenshot_media' shot.pk %}?open=1" data-lightbox
       data-caption="{{ shot.taken_at|time:'H:i' }}{% if shot.monitor %} · {% translate 'Monitor' %} {{ shot.monitor|add:1 }}{% endif %}">
      <img src="{% url 'dashboard:screenshot_media' shot.pk %}" loading="lazy" decoding="async" width="320" height="200"
           alt="{% blocktranslate trimmed with time=shot.taken_at|time:'H:i' %}Screenshot at {{ time }}{% endblocktranslate %}">
      <span class="cap">{{ shot.taken_at|time:"H:i" }}{% if shot.monitor %} · {% translate "Monitor" %} {{ shot.monitor|add:1 }}{% endif %}</span>
    </a>
  </li>
  {% endfor %}
</ul>
<dialog class="lightbox" id="lightbox" aria-label="{% translate 'Screenshot' %}">
  <div class="bar">
    <span data-lightbox-caption></span>
    <button class="btn" type="button" data-lightbox-close>{% translate "Close" %}</button>
  </div>
  <img alt="">
</dialog>
{% else %}
<p class="empty">{% translate "No screenshots on this day." %}</p>
{% endif %}
{% endblock %}
```

- [ ] **Step 4: Run the tests and check they pass**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_screenshots.py`
Expected: 10 passed.

- [ ] **Step 5: Run the full suite.** Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add server/dashboard
git commit -m "feat(dashboard): screenshot gallery with lightbox; audited presigned media redirect

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 10: Overview page with a live partial

**Files:**
- Modify (replace): `server/dashboard/views/overview.py`, `server/dashboard/templates/dashboard/overview.html`
- Create: `server/dashboard/templates/dashboard/partials/overview_body.html`, `partials/bar_list.html`
- Create: `server/dashboard/tests/test_overview_page.py`
- Modify: `server/dashboard/urls.py`

- [ ] **Step 1: Write the failing tests** (`dashboard/tests/test_overview_page.py`)

```python
from datetime import timedelta

import pytest
from django.utils import timezone

from accounts.models import Role
from alerts.models import Alert
from dashboard.services.days import local_today
from dashboard.tests.helpers import add_event, add_summary, login_as

pytestmark = pytest.mark.django_db


def test_overview_shows_todays_numbers_for_the_company(admin_client, world, company, other_company):
    now = timezone.now()
    today = local_today(company, now)
    add_summary(
        world.rahim, today, productive_s=7200, unproductive_s=1800, neutral_s=600, idle_s=300,
        top_apps=[{"app": "excel.exe", "seconds": 7200}],
    )
    add_summary(world.outsider, today, productive_s=99999)
    add_event(world.rahim, now - timedelta(minutes=2), now, app="chrome.exe", domain="daraz.com.bd", title="Daraz")
    Alert.objects.create(company=company, type="tamper", severity="high", dedupe_key="a1", employee=world.rahim)
    Alert.objects.create(company=other_company, type="tamper", severity="high", dedupe_key="a2")

    r = admin_client.get("/app/")

    assert r.status_code == 200
    assert r.context["totals"] == {"productive_s": 7200, "unproductive_s": 1800, "neutral_s": 600, "idle_s": 300}
    assert [t.employee.name for t in r.context["tiles"]] == ["Karim", "Rahim"]
    assert (r.context["tiles"][1].status, r.context["tiles"][1].app) == ("online", "chrome.exe")
    assert [row.label for row in r.context["top_apps"]] == ["excel.exe"]
    assert [row.label for row in r.context["top_domains"]] == ["daraz.com.bd"]
    assert [a.dedupe_key for a in r.context["alerts"]] == ["a1"]
    html = r.content.decode()
    assert "2h 00m" in html and "Outsider" not in html
    assert 'hx-get="/app/partials/overview"' in html and 'hx-trigger="every 30s"' in html
    assert f'href="/app/employees/{world.rahim.pk}/"' in html


def test_partial_is_a_fragment(admin_client, world):
    r = admin_client.get("/app/partials/overview", HTTP_HX_REQUEST="true")
    assert r.status_code == 200
    assert b"<html" not in r.content and b"Rahim" in r.content


def test_manager_overview_is_department_scoped(client, make_user, world, company):
    manager = make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy])
    login_as(client, manager)
    today = local_today(company)
    add_summary(world.rahim, today, productive_s=100)
    add_summary(world.karim, today, productive_s=500)
    Alert.objects.create(company=company, type="tamper", severity="high", dedupe_key="k", employee=world.karim)
    r = client.get("/app/")
    assert [t.employee.name for t in r.context["tiles"]] == ["Rahim"]
    assert r.context["totals"]["productive_s"] == 100
    assert r.context["alerts"] == []
```

- [ ] **Step 2: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_overview_page.py`
Expected: FAIL (`KeyError: 'totals'` and a 404 for the partial).

- [ ] **Step 3: Implement**

Replace `dashboard/views/overview.py` with:

```python
from django.shortcuts import render
from django.utils import timezone

from alerts.models import Alert
from analytics.models import DailySummary
from analytics.rollup import day_bounds
from dashboard.scoping import scoped
from dashboard.services.days import local_today
from dashboard.services.durations import durations_by
from dashboard.services.overview import day_totals, merged_top_apps, recent_alerts
from dashboard.services.presence import presence_for
from monitoring.models import ActivityEvent, Employee

TOP = 5


def _context(request):
    company = request.company
    now = timezone.now()
    today = local_today(company, now)
    start, end = day_bounds(today, company.timezone)
    employees = scoped(Employee.objects.filter(active=True), request).select_related("department").order_by("name")
    summaries = scoped(DailySummary.objects.filter(date=today), request)
    return {
        "nav": "overview",
        "today": today,
        "tiles": presence_for(employees, now),
        "totals": day_totals(summaries),
        "top_apps": merged_top_apps(summaries, limit=TOP),
        "top_domains": durations_by("domain", scoped(ActivityEvent.objects.all(), request), start, end, limit=TOP),
        "alerts": recent_alerts(scoped(Alert.objects.all(), request)),
    }


def overview(request):
    return render(request, "dashboard/overview.html", _context(request))


def overview_partial(request):
    """The live part of the overview. htmx swaps it in every 30 s."""
    return render(request, "dashboard/partials/overview_body.html", _context(request))
```

In `dashboard/urls.py`, add this line right after the `path("", overview.overview, name="overview"),` line:

```python
    path("partials/overview", overview.overview_partial, name="overview_partial"),
```

Replace `dashboard/templates/dashboard/overview.html` with:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "Overview" %} · Argus{% endblock %}
{% block content %}
<div class="page-head">
  <h1>{% translate "Overview" %}</h1>
  <span class="muted">{{ today|date:"l, j F" }}</span>
</div>
<div id="overview-live" hx-get="{% url 'dashboard:overview_partial' %}" hx-trigger="every 30s" hx-swap="innerHTML">
  {% include "dashboard/partials/overview_body.html" %}
</div>
{% endblock %}
```

`dashboard/templates/dashboard/partials/overview_body.html`:

```django
{% load i18n argus_tags %}
<section class="section" aria-labelledby="h-today">
  <h2 id="h-today">{% translate "Today" %}</h2>
  <div class="stats">
    <div class="card stat"><span class="label"><span class="swatch cat-productive" aria-hidden="true"></span>{% translate "Productive" %}</span><span class="value">{{ totals.productive_s|hm }}</span></div>
    <div class="card stat"><span class="label"><span class="swatch cat-unproductive" aria-hidden="true"></span>{% translate "Unproductive" %}</span><span class="value">{{ totals.unproductive_s|hm }}</span></div>
    <div class="card stat"><span class="label"><span class="swatch cat-neutral" aria-hidden="true"></span>{% translate "Neutral" %}</span><span class="value">{{ totals.neutral_s|hm }}</span></div>
    <div class="card stat"><span class="label"><span class="swatch cat-idle" aria-hidden="true"></span>{% translate "Idle" %}</span><span class="value">{{ totals.idle_s|hm }}</span></div>
  </div>
</section>

<section class="section" aria-labelledby="h-now">
  <h2 id="h-now">{% translate "Right now" %}</h2>
  {% if tiles %}
  <ul class="tiles">
    {% for p in tiles %}
    <li>
      <a class="card tile" href="{% url 'dashboard:employee_timeline' p.employee.pk %}">
        <span class="name"><span class="dot dot-{{ p.status }}" aria-hidden="true"></span>{{ p.employee.name }}</span>
        <span class="muted">{{ p.status_label }}</span>
        <span class="now" title="{{ p.app }}{% if p.title %} — {{ p.title }}{% endif %}">
          {% if p.app %}{{ p.app }}{% if p.title %} — {{ p.title }}{% endif %}{% else %}{% translate "No recent activity" %}{% endif %}
        </span>
      </a>
    </li>
    {% endfor %}
  </ul>
  {% else %}
  <p class="empty">{% translate "No employees to show." %}</p>
  {% endif %}
</section>

<div class="grid grid-2 section">
  <section class="card" aria-labelledby="h-apps">
    <h2 id="h-apps">{% translate "Top apps" %}</h2>
    {% include "dashboard/partials/bar_list.html" with rows=top_apps %}
  </section>
  <section class="card" aria-labelledby="h-domains">
    <h2 id="h-domains">{% translate "Top websites" %}</h2>
    {% include "dashboard/partials/bar_list.html" with rows=top_domains %}
  </section>
</div>

<section class="card section" aria-labelledby="h-alerts">
  <h2 id="h-alerts">{% translate "Recent alerts" %}</h2>
  {% if alerts %}
  <table class="table stack">
    <thead>
      <tr>
        <th scope="col">{% translate "When" %}</th>
        <th scope="col">{% translate "Alert" %}</th>
        <th scope="col">{% translate "Employee" %}</th>
        <th scope="col">{% translate "Severity" %}</th>
      </tr>
    </thead>
    <tbody>
      {% for alert in alerts %}
      <tr>
        <td data-label="{% translate 'When' %}">{{ alert.created_at|date:"j M, H:i" }}</td>
        <td data-label="{% translate 'Alert' %}">{{ alert.get_type_display }}</td>
        <td data-label="{% translate 'Employee' %}">{{ alert.employee.name|default:"—" }}</td>
        <td data-label="{% translate 'Severity' %}"><span class="badge sev sev-{{ alert.severity }}"><span class="swatch" aria-hidden="true"></span>{{ alert.get_severity_display }}</span></td>
      </tr>
      {% endfor %}
    </tbody>
  </table>
  {% else %}
  <p class="empty">{% translate "No alerts." %}</p>
  {% endif %}
</section>
```

`dashboard/templates/dashboard/partials/bar_list.html`:

```django
{% load i18n l10n argus_tags %}
{% if rows %}
<ul class="bar-list">
  {% for row in rows %}
  <li>
    <span class="label" title="{{ row.label }}">{{ row.label }}</span>
    <span class="num">{{ row.seconds|hm }}</span>
    <span class="meter" aria-hidden="true"><span style="width: {{ row.share|unlocalize }}%"></span></span>
  </li>
  {% endfor %}
</ul>
{% else %}
<p class="empty">{% translate "Nothing recorded yet today." %}</p>
{% endif %}
```

- [ ] **Step 4: Run the tests and check they pass**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_overview_page.py`
Expected: 3 passed.

- [ ] **Step 5: Run the full suite.** Expected: all pass (the Task 4 overview test still finds "Overview").

- [ ] **Step 6: Commit**

```bash
git add server/dashboard
git commit -m "feat(dashboard): overview with presence tiles, today's totals, top apps/sites, alerts, 30 s refresh

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 11: Employee list with an HTMX department filter

**Files:**
- Modify: `server/dashboard/views/employees.py`, `urls.py`, `templates/dashboard/app.html`
- Create: `server/dashboard/templates/dashboard/employees/list.html`, `employees/_rows.html`
- Create: `server/dashboard/tests/test_employee_list.py`

- [ ] **Step 1: Write the failing tests** (`dashboard/tests/test_employee_list.py`)

```python
import pytest

from accounts.models import Role
from companies.models import Department
from dashboard.services.days import local_today
from dashboard.tests.helpers import add_summary, login_as

pytestmark = pytest.mark.django_db


def names(response):
    return [row.employee.name for row in response.context["rows"]]


def test_list_shows_status_hours_and_productivity(admin_client, world, company):
    add_summary(world.rahim, local_today(company), productive_s=1800, unproductive_s=900, neutral_s=900)
    r = admin_client.get("/app/employees")
    assert r.status_code == 200
    assert names(r) == ["Karim", "Rahim"]
    html = r.content.decode()
    assert "1h 00m" in html and "50%" in html and "—" in html
    assert 'data-label="Productivity"' in html and "Outsider" not in html
    assert f'href="/app/employees/{world.rahim.pk}/"' in html


def test_department_filter(admin_client, world):
    r = admin_client.get(f"/app/employees?department={world.pharmacy.pk}")
    assert names(r) == ["Rahim"]
    assert r.context["selected_department"] == world.pharmacy.pk


def test_unknown_or_foreign_department_shows_everyone(admin_client, world, other_company):
    foreign = Department.objects.create(company=other_company, name="Ops")
    for value in ("abc", str(foreign.pk), "999999"):
        assert names(admin_client.get(f"/app/employees?department={value}")) == ["Karim", "Rahim"]


def test_htmx_filter_returns_only_the_rows(admin_client, world):
    r = admin_client.get(f"/app/employees?department={world.sales.pk}", HTTP_HX_REQUEST="true")
    assert b"<html" not in r.content and b"Karim" in r.content and b"Rahim" not in r.content
    assert "HX-Request" in r["Vary"]
    restore = admin_client.get("/app/employees", HTTP_HX_REQUEST="true", HTTP_HX_HISTORY_RESTORE_REQUEST="true")
    assert b"<html" in restore.content


def test_manager_sees_only_managed_departments(client, make_user, world, company):
    manager = make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy])
    login_as(client, manager)
    r = client.get("/app/employees")
    assert names(r) == ["Rahim"]
    assert [d.name for d in r.context["departments"]] == ["Pharmacy"]
    assert names(client.get(f"/app/employees?department={world.sales.pk}")) == ["Rahim"]


def test_sidebar_links_to_employees(admin_client):
    assert b'href="/app/employees"' in admin_client.get("/app/").content
```

- [ ] **Step 2: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_employee_list.py`
Expected: FAIL (404 for `/app/employees`).

- [ ] **Step 3: Implement the view**

In `dashboard/views/employees.py`, extend the imports so they read:

```python
from datetime import timedelta

from django.shortcuts import render
from django.utils import timezone
from django.utils.cache import patch_vary_headers

from analytics.models import DailySummary
from analytics.rollup import day_bounds
from capture.models import Screenshot
from dashboard.scoping import departments_for, get_scoped_or_404, scoped
from dashboard.services.days import local_today, parse_day
from dashboard.services.durations import durations_by
from dashboard.services.employees import employee_rows
from dashboard.services.presence import presence_for
from dashboard.services.timeline import day_timeline
from monitoring.models import ActivityEvent, Employee
```

Append:

```python
def _department_id(value, departments):
    """The chosen department id if the viewer may see it, else None (all departments)."""
    try:
        wanted = int(value)
    except (TypeError, ValueError):
        return None
    return wanted if any(d.pk == wanted for d in departments) else None


def employee_list(request):
    now = timezone.now()
    today = local_today(request.company, now)
    departments = list(departments_for(request))
    selected = _department_id(request.GET.get("department"), departments)
    employees = scoped(Employee.objects.filter(active=True), request).select_related("department").order_by("name")
    if selected is not None:
        employees = employees.filter(department_id=selected)
    context = {
        "nav": "employees",
        "departments": departments,
        "selected_department": selected,
        "rows": employee_rows(employees, scoped(DailySummary.objects.filter(date=today), request), now),
    }
    # htmx filter requests get only the rows; a history restore needs the whole page.
    fragment = request.headers.get("HX-Request") and not request.headers.get("HX-History-Restore-Request")
    template = "dashboard/employees/_rows.html" if fragment else "dashboard/employees/list.html"
    response = render(request, template, context)
    patch_vary_headers(response, ["HX-Request"])
    return response
```

- [ ] **Step 4: URLs and the sidebar link**

Replace `dashboard/urls.py` with the final version:

```python
from django.urls import path

from dashboard.views import auth, company, employees, media, overview, twofactor

app_name = "dashboard"

urlpatterns = [
    path("login", auth.login_view, name="login"),
    path("logout", auth.logout_view, name="logout"),
    path("2fa/setup", twofactor.otp_setup, name="otp_setup"),
    path("2fa/verify", twofactor.otp_verify, name="otp_verify"),
    path("switch-company", company.switch_company, name="switch_company"),
    path("", overview.overview, name="overview"),
    path("partials/overview", overview.overview_partial, name="overview_partial"),
    path("employees", employees.employee_list, name="employees"),
    path("employees/<int:pk>/", employees.employee_timeline, name="employee_timeline"),
    path("employees/<int:pk>/activity", employees.employee_activity, name="employee_activity"),
    path("employees/<int:pk>/screenshots", employees.employee_screenshots, name="employee_screenshots"),
    path("media/screenshot/<int:pk>", media.screenshot, name="screenshot_media"),
]
```

In `dashboard/templates/dashboard/app.html`, add this right after the Overview link inside `<nav class="nav">`:

```django
      <a href="{% url 'dashboard:employees' %}"{% if nav == "employees" %} aria-current="page"{% endif %}>{% translate "Employees" %}</a>
```

- [ ] **Step 5: Write the templates**

`dashboard/templates/dashboard/employees/list.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "Employees" %} · Argus{% endblock %}
{% block content %}
<div class="page-head">
  <h1>{% translate "Employees" %}</h1>
  <form method="get" action="{% url 'dashboard:employees' %}"
        hx-get="{% url 'dashboard:employees' %}" hx-trigger="change" hx-target="#employee-rows" hx-swap="innerHTML" hx-push-url="true">
    <label class="visually-hidden" for="department">{% translate "Department" %}</label>
    <select id="department" name="department">
      <option value="">{% translate "All departments" %}</option>
      {% for department in departments %}
      <option value="{{ department.pk }}"{% if department.pk == selected_department %} selected{% endif %}>{{ department.name }}</option>
      {% endfor %}
    </select>
    <noscript><button class="btn" type="submit">{% translate "Filter" %}</button></noscript>
  </form>
</div>
<div id="employee-rows">
  {% include "dashboard/employees/_rows.html" %}
</div>
{% endblock %}
```

`dashboard/templates/dashboard/employees/_rows.html`:

```django
{% load i18n argus_tags %}
{% if rows %}
<table class="table stack">
  <thead>
    <tr>
      <th scope="col">{% translate "Employee" %}</th>
      <th scope="col">{% translate "Department" %}</th>
      <th scope="col">{% translate "Status" %}</th>
      <th scope="col" class="num">{% translate "Hours today" %}</th>
      <th scope="col" class="num">{% translate "Productivity" %}</th>
    </tr>
  </thead>
  <tbody>
    {% for row in rows %}
    <tr>
      <td data-label="{% translate 'Employee' %}"><a href="{% url 'dashboard:employee_timeline' row.employee.pk %}">{{ row.employee.name }}</a></td>
      <td data-label="{% translate 'Department' %}">{{ row.employee.department.name|default:"—" }}</td>
      <td data-label="{% translate 'Status' %}"><span class="badge"><span class="dot dot-{{ row.presence.status }}" aria-hidden="true"></span>{{ row.presence.status_label }}</span></td>
      <td class="num" data-label="{% translate 'Hours today' %}">{{ row.active_s|hm }}</td>
      <td class="num" data-label="{% translate 'Productivity' %}">{{ row.productivity|pct }}</td>
    </tr>
    {% endfor %}
  </tbody>
</table>
{% else %}
<p class="empty">{% translate "No employees match." %}</p>
{% endif %}
```

- [ ] **Step 6: Run the tests and check they pass**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_employee_list.py`
Expected: 6 passed.

- [ ] **Step 7: Run the full suite.** Expected: all pass.

- [ ] **Step 8: Commit**

```bash
git add server/dashboard
git commit -m "feat(dashboard): employee list with status, hours today, productivity and HTMX department filter

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 12: Tenant isolation suite, mobile checks, spec notes

One parametrized suite hits every dashboard URL. It covers foreign-company objects, managers outside their departments, a super admin's chosen company, and anonymous access. A guard test fails as soon as a URL is added to `dashboard/urls.py` without being added here.

**Files:**
- Create: `server/dashboard/tests/test_isolation.py`, `test_mobile.py`
- Modify: `docs/superpowers/specs/2026-11-24-argus-phase1-design.md`

- [ ] **Step 1: Write the suite** (`dashboard/tests/test_isolation.py`)

```python
import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts.models import Role
from dashboard.scoping import SESSION_COMPANY_KEY
from dashboard.tests.helpers import add_shot, login_as

pytestmark = pytest.mark.django_db

# URLs about one object (an employee, or a screenshot of that employee).
OBJECT_URLS = [
    "dashboard:employee_timeline",
    "dashboard:employee_activity",
    "dashboard:employee_screenshots",
    "dashboard:screenshot_media",
]
# Pages listing many employees.
LIST_URLS = ["dashboard:overview", "dashboard:overview_partial", "dashboard:employees"]
# Sign-in, 2FA and company switching are covered by test_auth, test_twofactor and test_tenant.
ACCOUNT_URLS = {
    "dashboard:login", "dashboard:logout", "dashboard:otp_setup", "dashboard:otp_verify", "dashboard:switch_company",
}


@pytest.fixture(autouse=True)
def fake_presign(monkeypatch):
    monkeypatch.setattr("capture.storage.presign_get", lambda key, ttl=300: "https://s3.test/signed")


def url_for(name, employee):
    if name == "dashboard:screenshot_media":
        return reverse(name, args=[add_shot(employee, timezone.now()).pk])
    return reverse(name, args=[employee.pk])


def ok_status(name):
    return 302 if name == "dashboard:screenshot_media" else 200


def test_every_dashboard_url_is_in_this_suite():
    from dashboard.urls import urlpatterns

    assert {f"dashboard:{p.name}" for p in urlpatterns} == set(OBJECT_URLS) | set(LIST_URLS) | ACCOUNT_URLS


@pytest.mark.parametrize("name", OBJECT_URLS)
def test_other_company_object_is_404(admin_client, world, name):
    assert admin_client.get(url_for(name, world.rahim)).status_code == ok_status(name)
    assert admin_client.get(url_for(name, world.outsider)).status_code == 404


@pytest.mark.parametrize("name", OBJECT_URLS)
def test_manager_outside_their_departments_gets_404(client, make_user, world, company, name):
    manager = make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy])
    login_as(client, manager)
    assert client.get(url_for(name, world.rahim)).status_code == ok_status(name)
    assert client.get(url_for(name, world.karim)).status_code == 404


@pytest.mark.parametrize("name", OBJECT_URLS)
def test_super_admin_sees_only_the_chosen_company(super_client, world, other_company, name):
    session = super_client.session
    session[SESSION_COMPANY_KEY] = world.company.pk
    session.save()
    assert super_client.get(url_for(name, world.outsider)).status_code == 404
    session[SESSION_COMPANY_KEY] = other_company.pk
    session.save()
    assert super_client.get(url_for(name, world.outsider)).status_code == ok_status(name)


@pytest.mark.parametrize("name", LIST_URLS)
def test_list_pages_show_only_scoped_employees(admin_client, make_user, world, company, name):
    admin_html = admin_client.get(reverse(name)).content.decode()
    assert "Rahim" in admin_html and "Karim" in admin_html and "Outsider" not in admin_html
    manager_client = Client()
    login_as(manager_client, make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy]))
    manager_html = manager_client.get(reverse(name)).content.decode()
    assert "Rahim" in manager_html and "Karim" not in manager_html and "Outsider" not in manager_html


@pytest.mark.parametrize("name", OBJECT_URLS + LIST_URLS + ["dashboard:switch_company"])
def test_anonymous_is_sent_to_sign_in(client, world, name):
    url = url_for(name, world.rahim) if name in OBJECT_URLS else reverse(name)
    r = client.get(url)
    assert r.status_code == 302 and r.url.startswith("/app/login?next=")
```

- [ ] **Step 2: Write the mobile checks** (`dashboard/tests/test_mobile.py`)

```python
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
```

- [ ] **Step 3: Run them**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_isolation.py dashboard/tests/test_mobile.py`
Expected: 32 passed (24 isolation + 8 mobile). Tasks 4 to 11 already built the behaviour, so these are regression guards. If any case fails, fix the view so it goes through `dashboard.scoping`. Do not change the test.

- [ ] **Step 4: Update the spec**

In `docs/superpowers/specs/2026-11-24-argus-phase1-design.md`:

Replace the row
`| Dashboard | Django templates + HTMX + Alpine.js + Tailwind. Mobile-responsive on every screen |`
with
`| Dashboard | Django templates + HTMX 2 (vendored, no CDN) + hand-written CSS and a little vanilla JS, no Node build. Mobile-responsive on every screen |`

Replace
``- **AuditLog:** `company`, `user`, `action`, `target`, `ip`, `at` ``
with
``- **AuditLog:** `company`, `user`, `action`, `target`, `ip`, `at`, `extra` (JSON). Append-only (read-only admin); `company` and `user` are SET_NULL so the trail survives deletions``

Replace
`- Every view of recordings, live view, keystrokes and search is written to the audit log.`
with these three bullets:
```markdown
- Every view of recordings, live view, keystrokes, search and screenshots is written to the audit log, as are sign-in, sign-out, 2FA setup, rejected 2FA codes and super-admin company switches.
- Client IPs (audit and login throttling) come from REMOTE_ADDR; X-Forwarded-For is trusted only from `ARGUS_TRUSTED_PROXIES` (Caddy).
- The Django admin requires the same verified second factor as the dashboard (`OTPAdminSite`).
```

- [ ] **Step 5: Run the full suite.** Expected: all pass, no missing migrations, `System check identified no issues`.

- [ ] **Step 6: Commit**

```bash
git add server/dashboard docs/superpowers/specs/2026-11-24-argus-phase1-design.md
git commit -m "test(dashboard): cross-tenant and manager scoping suite over every URL; mobile checks; spec notes

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

## Deploy notes (for the user, never run by the agent)

Production needs three things that dev does not:
- `DJANGO_DEBUG=0`, so cookies are Secure and static files use the hashed manifest.
- `ARGUS_TRUSTED_PROXIES` set to Caddy's container address or network (for example `172.18.0.0/16`).
- `ARGUS_PUBLIC_BASE_URL` set to `https://argus.nexityservices.com`, which is also the CSRF trusted origin.

Once the production stack exists (a later plan), the user runs this one line on the VPS after pulling:
`docker compose build web worker beat && docker compose run --rm web sh -c "python manage.py migrate && python manage.py collectstatic --noinput" && docker compose up -d`

Files that change on the server in this plan: `server/requirements.txt`, `server/argus/settings.py`, `server/argus/urls.py`, `server/conftest.py`, the whole `server/audit/` and `server/dashboard/` directories, and the spec.

---

## Self-review notes (for the controller)

- **Scope coverage (brief → task):**
  1. Dependencies, versions checked in the container, image rebuild → Task 1.
  2. `audit` app (model, helper, trusted-proxy XFF, append-only admin). Audited actions: login / logout (Task 4), OTP setup and verify failure (Task 5), screenshot view (Task 9), company switch (Task 4) → Task 2.
  3. Auth:
     - login and POST logout, axes 5 failures / username+IP / 30 min with a lockout page → Task 4.
     - TOTP plus 10 static backup codes shown once; forced for company_admin and super_admin, optional for managers; middleware enforcement; `otp_enabled` sync → Task 5.
     - cookies, 12 h session, CSRF → Task 1, with the CSRF rejection tested in Task 4.
  4. Tenant context, super-admin switch, 404 not 403, company time zone → Task 4. `dashboard/scoping.py` → Task 4. Parametrized suite → Task 12.
  5. Layout: HTMX 2.0.11 vendored with a checksum, tokens, dark mode, off-canvas menu with aria-expanded and Escape, `data-label` cards, viewport, 16 px gutters, 44 px targets, i18n, whitenoise → Tasks 1 and 3 (CSS and JS), templates throughout.
  6. Overview (tiles, today's totals, top 5 apps and domains, 10 alerts, 30 s partial) → Tasks 6 and 10.
  7. Employees list (department filter, status, hours, productivity with an em dash) → Tasks 7 and 11.
  8. Employee detail:
     - date picker with prev/next → Task 8.
     - Timeline (positioned segments, idle lane, legend, department classifier) → Tasks 7 and 8.
     - Activity → Task 8.
     - Screenshots (lazy images, `<dialog>` lightbox, audited presign redirect) → Task 9.
  9. Tests are listed in each task. The verified-admin fixture is `admin_client`, built on `login_as()` in `dashboard/tests/helpers.py`.
- **Decisions not dictated by the brief:**
  - Each detail tab is its own URL (`/employees/<id>/`, `/activity`, `/screenshots`) rather than `?tab=`, so tabs can be linked and each is covered by the isolation suite.
  - The test fixture marks a session verified by writing `DEVICE_ID_SESSION_KEY = device.persistent_id`, which is exactly what `django_otp.login()` stores. That does not depend on the current TOTP window.
  - `/admin/` is switched to django-otp's `OTPAdminSite`, so super admins cannot skip 2FA through the admin.
  - 2FA verification checks specific devices (6 digits → TOTP, anything else → backup codes). It does not use `match_token`, which django-otp no longer recommends. The session key is rotated after the second factor.
  - The gallery loads the full screenshot through the audited redirect with `loading="lazy"`, because no thumbnails exist for screenshots. Each image load writes one audit row. The 302 is browser-cacheable for 240 s (less than the 300 s presign TTL), so reopening the same image within 4 minutes is not re-audited. *(Superseded by Review fixes I5: the gallery now uses thumbnails and `?open=1` is `no-store`.)*
  - `AuditLog.company` and `.user` are SET_NULL rather than CASCADE.
  - Presence is "online" when the employee has an open Session on a device with `status=online`, `revoked=False`. The current app comes from the newest ActivityEvent whose `end` is within the last 5 minutes. A recent idle event makes the status "idle". *(Review fixes I4 add "away" for connected with no recent event.)*
  - "Hours today" is productive + unproductive + neutral seconds (idle excluded) from DailySummary. DailySummary is refreshed every 10 min by `rollup_recent`, so overview totals and list hours can lag by up to 10 minutes. Timeline and Activity read ActivityEvent directly and are live.
  - Unauthenticated or unverified HTMX requests get `HX-Redirect` instead of a 302, so a sign-in page never lands inside the overview fragment.
  - Only active employees appear on the overview and in the list. A detail page still opens for an inactive employee.
  - CSS uses `color-mix()` (all evergreen browsers since 2023).
- **Known limits:**
  - Presigned URLs use `S3_PUBLIC_ENDPOINT_URL`, so dashboard browsers must reach the same S3 host as agents. The dev value `http://s3:8333` works only inside Docker. Browsing screenshots from the host needs that variable pointed at a host-reachable address.
  - `SECURE_PROXY_SSL_HEADER` and HSTS belong to the Caddy/deploy plan.
  - Overview totals and "Hours today" come from DailySummary and can lag live activity by up to 10 minutes (one `rollup_recent` run); this is intended, not a bug.
- **Out of scope (Plan 4b):** recordings, keystrokes, search page, alerts UI, reports, settings, super-admin console, video. No links to them exist anywhere in 4a.

---

## Review fixes (after Task 12)

Applied on `feat/dashboard-foundation` after the code review. Each fix has a test that failed first.

- **2FA setup (I1):** an unverified session for a user with any confirmed device (backup codes included) is sent to verify; a password alone never enrols a new authenticator.
- **Pending TOTP secret (I2):** the unconfirmed device's pk lives in the session (`argus_pending_totp`). A session without one deletes the user's other unconfirmed devices and creates a fresh one; only the session's device can be confirmed.
- **Caching (I3):** `DashboardAccessMiddleware` adds never-cache headers to every `/app/` response that has no Cache-Control of its own (sign-in included; the media redirect keeps its own). `base.html` sets htmx `historyCacheSize: 0`.
- **Activity bounds (I4):** ingest rejects activity events longer than `ARGUS_MAX_ACTIVITY_SECONDS = 900`. Every overlap query goes through `monitoring.activity.overlapping()`, which adds `start >= A - 900 s`; presence adds the same bound. New index `activity_company_start`. Presence has a fourth status, **away** (connected, no event ended in the last 5 min). The overview poll runs only while the tab is visible.
- **Screenshot thumbnails (I5):** `Screenshot.thumb_key`; `capture.tasks.make_screenshot_thumb` (local temp file, `-protocol_whitelist file -f webp_pipe`, `-frames:v 1 -vf scale=320:-2 -c:v libwebp`, retries only on transient errors) is queued from upload-done on commit and by `sweep_missing_thumbs`. Thumbs are deleted with the row and known to the orphan sweep. `?size=thumb` serves the thumb (or the full image), unaudited, `private, max-age=240`; `?open=1` is audited and `no-store`.
- **DST (M1):** `day_bounds()` returns UTC datetimes, and the timeline and rollup clip in UTC, so 23 h and 25 h days measure correctly.
- **Dates (M2):** `parse_day()` accepts only `[2020-01-01, today]`; anything else is today.
- **Audit (M3):** `login` only when sign-in is complete; new action `password_ok` for the password step when a second factor is still owed.
- **Trusted proxies (M4):** parsed once at settings import by `argus.proxies.parse_trusted_proxies()` (bad entry → `ImproperlyConfigured`); one warning per process for X-Forwarded-For from an untrusted private peer.
- **Emails (M5):** stored lower case, unique on `Lower(email)` (`uniq_user_email_ci`, with a data migration that lower-cases existing rows), `get_by_natural_key` uses `iexact`, the login form lower-cases, and `AXES_USERNAME_CALLABLE` keys lockouts on the lower-cased email.
- **M7:** not changed; documented under Known limits.
- **Mobile (M8):** the open menu makes `#main` and the top bar (except the menu button) `inert`; employee-name links in tables are 44 px tap targets; headings wrap with `overflow-wrap: anywhere`.

