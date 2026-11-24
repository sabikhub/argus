# Argus Plan 1: Server Foundation — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the Django backend foundation.
- Companies, users, roles, and tenant scoping.
- Device enrolment and HMAC-signed agent authentication.
- An idempotent event-ingest API for activity, keystrokes, and screen text.

**Architecture:**
- One shared PostgreSQL database. Every tenant table inherits `TenantModel`, which adds a `company` foreign key.
- `scope_for_user()` is the single function that limits querysets by role.
- Agents enrol once with an enrolment token and get a `device_id` plus a `device_key`. The key is derived as `HMAC(server_secret, device_id)`, so it is never stored.
- Agents sign every request: `HMAC(device_key, METHOD\nPATH\nTIMESTAMP\nSHA256(body))`.
- Ingest is idempotent through a unique `event_id` per event.

**Tech Stack:** Python 3.12 (Docker image), Django 5.2 LTS, Django REST Framework, PostgreSQL 16, pytest + pytest-django, Docker Compose.

**Spec:** `docs/superpowers/specs/2026-11-24-argus-phase1-design.md`

---

## Phase 1 plan series

| # | Plan | Delivers |
|---|---|---|
| **1** | **Server foundation** (this file) | Project, tenancy, users, device enrolment and auth, event ingest |
| 2 | Server media and data jobs | Redis/Celery/MinIO, presigned uploads, Screenshot/VideoSegment, thumbnails, monthly partitions, retention purge, DailySummary rollups, productivity rules, storage watch |
| 3 | Search and alerts | tsvector search over ScreenText/KeystrokeBlock, AlertRule/Alert, keyword/offline/tamper/unproductive rules, email notifications |
| 4 | Dashboard UI | Login + TOTP 2FA, django-axes, all screens (mobile-responsive), audit log, super-admin console |
| 5 | Agent core (Rust) | Workspace, Windows service + session-helper launcher, named pipe, encrypted queue, enrol, signed uploader, config |
| 6 | Agent capture (Rust) | Window/URL/idle/input, keystrokes, DXGI screenshots + H.264 video, Windows OCR, privacy blanking |
| 7 | Realtime | Channels WS for agent + dashboard, heartbeat/presence, lock/log-off commands, WebRTC live view + coturn, agent self-update |
| 8 | Ship | Production compose + Caddy, backups, tamper protection, MSI installer + signing, 24 h end-to-end test, Este Medical go-live |

## Conventions for this plan

- All commands run from `/Users/sttrinity/Desktop/Matteit/Nexity/hrm/server`.
- Test command (referred to as **RUN-TESTS** below): `cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm/server && docker compose -f docker-compose.dev.yml run --rm web pytest`
- Run one test file by adding its path, e.g. `... run --rm web pytest companies/tests/test_models.py -v`
- Makemigrations command: `cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm/server && docker compose -f docker-compose.dev.yml run --rm web python manage.py makemigrations <app>`
- Each app keeps its tests in `<app>/tests/` with an `__init__.py`.

## File structure

```
server/
  Dockerfile                    # python:3.12-slim dev image
  docker-compose.dev.yml        # db (postgres 16) + web
  requirements.txt              # runtime deps
  requirements-dev.txt          # + pytest
  pytest.ini
  conftest.py                   # shared fixtures: companies, devices, signed agent client
  manage.py
  argus/                        # project package: settings, urls, asgi, wsgi
    tests/test_smoke.py
  companies/                    # Company, Department, TenantModel, scope_for_user
    models.py  tenancy.py  admin.py  apps.py
  accounts/                     # custom User (email login) + Role
    models.py  admin.py  apps.py
  devices/                      # EnrollmentToken, Device, crypto, HMAC auth, enrol/config views
    models.py  crypto.py  auth.py  config.py  views.py  urls.py  admin.py  apps.py
  monitoring/                   # Employee, WindowsAccount, Session, ActivityEvent, KeystrokeBlock, ScreenText
    models.py  services.py  serializers.py  views.py  admin.py  apps.py
```

---

### Task 1: Project scaffold and smoke test

**Files:**
- Create: `server/requirements.txt`, `server/requirements-dev.txt`, `server/Dockerfile`, `server/docker-compose.dev.yml`, `server/pytest.ini`, `server/manage.py`
- Create: `server/argus/__init__.py`, `server/argus/settings.py`, `server/argus/urls.py`, `server/argus/asgi.py`, `server/argus/wsgi.py`
- Test: `server/argus/tests/__init__.py`, `server/argus/tests/test_smoke.py`

- [ ] **Step 1: Write the dependency files**

`server/requirements.txt`:
```
Django>=5.2,<5.3
djangorestframework>=3.15,<4
psycopg[binary]>=3.2,<4
```

`server/requirements-dev.txt`:
```
-r requirements.txt
pytest>=8.3,<10
pytest-django>=4.9,<5
```

- [ ] **Step 2: Write Dockerfile and compose file**

`server/Dockerfile`:
```dockerfile
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt requirements-dev.txt ./
RUN pip install --no-cache-dir -r requirements-dev.txt
COPY . .
CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]
```

`server/docker-compose.dev.yml`:
```yaml
services:
  db:
    image: postgres:16-alpine
    environment:
      POSTGRES_DB: argus
      POSTGRES_USER: argus
      POSTGRES_PASSWORD: argus
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U argus -d argus"]
      interval: 2s
      timeout: 3s
      retries: 30
  web:
    build: .
    volumes:
      - .:/app
    environment:
      DJANGO_DEBUG: "1"
      DJANGO_SECRET_KEY: dev-insecure-secret-key
      ARGUS_DEVICE_KEY_SECRET: dev-device-key-secret
      POSTGRES_HOST: db
      POSTGRES_DB: argus
      POSTGRES_USER: argus
      POSTGRES_PASSWORD: argus
    ports:
      - "8000:8000"
    depends_on:
      db:
        condition: service_healthy
```

- [ ] **Step 3: Write the Django project files**

`server/manage.py`:
```python
#!/usr/bin/env python
import os
import sys


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "argus.settings")
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
```

`server/argus/__init__.py`: empty file.

`server/argus/settings.py`:
```python
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
DEBUG = os.environ.get("DJANGO_DEBUG", "0") == "1"
ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "argus.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "argus.wsgi.application"
ASGI_APPLICATION = "argus.asgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("POSTGRES_DB", "argus"),
        "USER": os.environ.get("POSTGRES_USER", "argus"),
        "PASSWORD": os.environ.get("POSTGRES_PASSWORD", ""),
        "HOST": os.environ.get("POSTGRES_HOST", "db"),
        "PORT": os.environ.get("POSTGRES_PORT", "5432"),
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
}

# Argus agent protocol
ARGUS_DEVICE_KEY_SECRET = os.environ["ARGUS_DEVICE_KEY_SECRET"]
ARGUS_AGENT_CLOCK_SKEW_SECONDS = 300
ARGUS_MAX_EVENTS_PER_BATCH = 5000
```

`server/argus/urls.py`:
```python
urlpatterns = []
```

`server/argus/asgi.py`:
```python
import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "argus.settings")
application = get_asgi_application()
```

`server/argus/wsgi.py`:
```python
import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "argus.settings")
application = get_wsgi_application()
```

`server/pytest.ini`:
```ini
[pytest]
DJANGO_SETTINGS_MODULE = argus.settings
python_files = tests.py test_*.py
addopts = -q
```

- [ ] **Step 4: Write the smoke test**

`server/argus/tests/__init__.py`: empty file.

`server/argus/tests/test_smoke.py`:
```python
from django.conf import settings
from django.db import connection


def test_settings_loaded():
    assert settings.TIME_ZONE == "UTC"
    assert settings.USE_TZ is True


def test_database_reachable(db):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
        assert cursor.fetchone() == (1,)
```

- [ ] **Step 5: Build and run the tests**

Run: `cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm/server && docker compose -f docker-compose.dev.yml build web`
Then: RUN-TESTS
Expected: `2 passed`

- [ ] **Step 6: Commit**

```bash
cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm && git add server && git commit -m "feat(server): scaffold Django project with Docker dev env"
```

---

### Task 2: Company, Department and TenantModel

**Files:**
- Create: `server/companies/__init__.py`, `server/companies/apps.py`, `server/companies/tenancy.py`, `server/companies/models.py`, `server/companies/admin.py`, `server/companies/migrations/__init__.py`
- Create: `server/conftest.py`
- Modify: `server/argus/settings.py` (INSTALLED_APPS)
- Test: `server/companies/tests/__init__.py`, `server/companies/tests/test_models.py`

- [ ] **Step 1: Write shared fixtures**

`server/conftest.py`:
```python
import pytest

from companies.models import Company


@pytest.fixture
def company(db):
    return Company.objects.create(name="Este Medical")


@pytest.fixture
def other_company(db):
    return Company.objects.create(name="Other Co")
```

- [ ] **Step 2: Write the failing tests**

`server/companies/tests/__init__.py`: empty file.

`server/companies/tests/test_models.py`:
```python
import pytest
from django.db import IntegrityError

from companies.models import Company, Department

pytestmark = pytest.mark.django_db


def test_company_defaults():
    c = Company.objects.create(name="Este Medical")
    assert c.timezone == "Asia/Dhaka"
    assert c.stealth is True
    assert c.video_retention_days == 30
    assert c.data_retention_days == 365
    assert c.seat_limit == 10
    assert c.capture_config == {}
    assert str(c) == "Este Medical"


def test_department_belongs_to_company(company):
    d = Department.objects.create(company=company, name="Pharmacy")
    assert d.company == company
    assert str(d) == "Pharmacy"


def test_department_name_unique_per_company(company, other_company):
    Department.objects.create(company=company, name="Sales")
    Department.objects.create(company=other_company, name="Sales")  # allowed: different company
    with pytest.raises(IntegrityError):
        Department.objects.create(company=company, name="Sales")
```

- [ ] **Step 3: Run tests to verify they fail**

Run: RUN-TESTS `companies/tests/test_models.py`
Expected: collection error `ModuleNotFoundError: No module named 'companies'`

- [ ] **Step 4: Implement the app**

`server/companies/__init__.py`: empty file. `server/companies/migrations/__init__.py`: empty file.

`server/companies/apps.py`:
```python
from django.apps import AppConfig


class CompaniesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "companies"
```

`server/companies/tenancy.py`:
```python
from django.db import models


class TenantModel(models.Model):
    """Base for every row that belongs to one client company.

    Subclasses may set EMPLOYEE_PATH to let managers be scoped to their
    departments: "" means the model *is* the employee, "employee" means the
    model has an `employee` FK, None means no employee scoping.
    """

    EMPLOYEE_PATH = None

    company = models.ForeignKey("companies.Company", on_delete=models.CASCADE, related_name="+")

    class Meta:
        abstract = True
```

`server/companies/models.py`:
```python
from django.db import models

from companies.tenancy import TenantModel


class Company(models.Model):
    name = models.CharField(max_length=200)
    timezone = models.CharField(max_length=64, default="Asia/Dhaka")
    plan = models.CharField(max_length=32, default="pro")
    seat_limit = models.PositiveIntegerField(default=10)
    stealth = models.BooleanField(default=True)
    video_retention_days = models.PositiveIntegerField(default=30)
    data_retention_days = models.PositiveIntegerField(default=365)
    capture_config = models.JSONField(default=dict, blank=True)
    uninstall_password_hash = models.CharField(max_length=256, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "companies"

    def __str__(self):
        return self.name


class Department(TenantModel):
    name = models.CharField(max_length=120)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "name"], name="uniq_department_per_company")]

    def __str__(self):
        return self.name
```

`server/companies/admin.py`:
```python
from django.contrib import admin

from companies.models import Company, Department

admin.site.register(Company)
admin.site.register(Department)
```

Modify `server/argus/settings.py`: append `"companies",` to `INSTALLED_APPS` after `"rest_framework",`.

- [ ] **Step 5: Make migrations**

Run: `cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm/server && docker compose -f docker-compose.dev.yml run --rm web python manage.py makemigrations companies`
Expected: `companies/migrations/0001_initial.py` created with `Company` and `Department`.

- [ ] **Step 6: Run tests to verify they pass**

Run: RUN-TESTS
Expected: `5 passed`

- [ ] **Step 7: Commit**

```bash
cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm && git add server && git commit -m "feat(server): add Company, Department and TenantModel base"
```

---

### Task 3: Custom User with roles

**Files:**
- Create: `server/accounts/__init__.py`, `server/accounts/apps.py`, `server/accounts/models.py`, `server/accounts/admin.py`, `server/accounts/migrations/__init__.py`
- Modify: `server/argus/settings.py` (INSTALLED_APPS, AUTH_USER_MODEL), `server/argus/urls.py`
- Test: `server/accounts/tests/__init__.py`, `server/accounts/tests/test_models.py`

- [ ] **Step 1: Write the failing tests**

`server/accounts/tests/__init__.py`: empty file.

`server/accounts/tests/test_models.py`:
```python
import pytest
from django.core.exceptions import ValidationError

from accounts.models import Role, User

pytestmark = pytest.mark.django_db


def test_create_company_admin(company):
    u = User.objects.create_user("admin@este.test", "pw-1234567!", role=Role.COMPANY_ADMIN, company=company)
    assert u.check_password("pw-1234567!")
    assert u.company == company
    assert u.role == Role.COMPANY_ADMIN
    assert u.is_staff is False


def test_company_user_requires_company():
    with pytest.raises(ValidationError):
        User.objects.create_user("m@este.test", "pw-1234567!", role=Role.MANAGER)


def test_super_admin_cannot_belong_to_company(company):
    with pytest.raises(ValidationError):
        User.objects.create_user("root@nexity.test", "pw-1234567!", role=Role.SUPER_ADMIN, company=company)


def test_create_superuser():
    u = User.objects.create_superuser("root@nexity.test", "pw-1234567!")
    assert u.role == Role.SUPER_ADMIN
    assert u.is_staff and u.is_superuser
    assert u.company is None


def test_email_domain_is_normalized(company):
    u = User.objects.create_user("Admin@ESTE.TEST", "pw-1234567!", role=Role.COMPANY_ADMIN, company=company)
    assert u.email == "Admin@este.test"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: RUN-TESTS `accounts/tests/test_models.py`
Expected: collection error `ModuleNotFoundError: No module named 'accounts'`

- [ ] **Step 3: Implement the app**

`server/accounts/__init__.py`: empty file. `server/accounts/migrations/__init__.py`: empty file.

`server/accounts/apps.py`:
```python
from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "accounts"
```

`server/accounts/models.py`:
```python
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.core.exceptions import ValidationError
from django.db import models


class Role(models.TextChoices):
    SUPER_ADMIN = "super_admin", "Super admin"
    COMPANY_ADMIN = "company_admin", "Company admin"
    MANAGER = "manager", "Manager"


class UserManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, email, password=None, **extra):
        if not email:
            raise ValueError("Email is required")
        user = self.model(email=self.normalize_email(email), **extra)
        user.set_password(password)
        user.clean()
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra):
        extra.setdefault("role", Role.SUPER_ADMIN)
        extra.setdefault("is_staff", True)
        extra.setdefault("is_superuser", True)
        return self.create_user(email, password, **extra)


class User(AbstractBaseUser, PermissionsMixin):
    email = models.EmailField(unique=True)
    name = models.CharField(max_length=200, blank=True)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.MANAGER)
    company = models.ForeignKey(
        "companies.Company", null=True, blank=True, on_delete=models.CASCADE, related_name="users"
    )
    managed_departments = models.ManyToManyField("companies.Department", blank=True, related_name="managers")
    otp_enabled = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    date_joined = models.DateTimeField(auto_now_add=True)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []

    objects = UserManager()

    def clean(self):
        super().clean()
        if self.role == Role.SUPER_ADMIN and self.company_id is not None:
            raise ValidationError({"company": "Super admins must not belong to a company."})
        if self.role != Role.SUPER_ADMIN and self.company_id is None:
            raise ValidationError({"company": "Company users must belong to a company."})

    def __str__(self):
        return self.email
```

Note: `AbstractBaseUser.clean()` normalizes the username field. The manager has already normalized the email domain, so the result is the same.

`server/accounts/admin.py`:
```python
from django.contrib import admin

from accounts.models import User


@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    list_display = ("email", "role", "company", "is_active")
    list_filter = ("role", "company")
    search_fields = ("email", "name")
```

Modify `server/argus/settings.py`:
- Insert `"django.contrib.admin",` as the **first** entry of `INSTALLED_APPS`.
- Append `"accounts",` after `"companies",`.
- Add the line `AUTH_USER_MODEL = "accounts.User"` below `DEFAULT_AUTO_FIELD`.

Replace `server/argus/urls.py`:
```python
from django.contrib import admin
from django.urls import path

urlpatterns = [
    path("admin/", admin.site.urls),
]
```

- [ ] **Step 4: Make migrations**

Run: `cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm/server && docker compose -f docker-compose.dev.yml run --rm web python manage.py makemigrations accounts`
Expected: `accounts/migrations/0001_initial.py` created.

- [ ] **Step 5: Run tests to verify they pass**

Run: RUN-TESTS
Expected: `10 passed`

- [ ] **Step 6: Commit**

```bash
cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm && git add server && git commit -m "feat(server): add custom email User with super_admin/company_admin/manager roles"
```

---

### Task 4: Employee model and role-based scoping

**Files:**
- Create: `server/monitoring/__init__.py`, `server/monitoring/apps.py`, `server/monitoring/models.py`, `server/monitoring/admin.py`, `server/monitoring/migrations/__init__.py`
- Modify: `server/companies/tenancy.py` (add `scope_for_user`), `server/argus/settings.py`
- Test: `server/companies/tests/test_scoping.py`

- [ ] **Step 1: Write the failing tests**

`server/companies/tests/test_scoping.py`:
```python
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import AnonymousUser

from accounts.models import Role, User
from companies.models import Department
from companies.tenancy import scope_for_user
from monitoring.models import Employee

pytestmark = pytest.mark.django_db


@pytest.fixture
def world(company, other_company):
    pharmacy = Department.objects.create(company=company, name="Pharmacy")
    sales = Department.objects.create(company=company, name="Sales")
    return SimpleNamespace(
        pharmacy=pharmacy,
        sales=sales,
        rahim=Employee.objects.create(company=company, name="Rahim", department=pharmacy),
        karim=Employee.objects.create(company=company, name="Karim", department=sales),
        outsider=Employee.objects.create(company=other_company, name="Outsider"),
    )


def names(qs):
    return sorted(e.name for e in qs)


def test_super_admin_sees_everything(world):
    root = User.objects.create_superuser("root@nexity.test", "pw-1234567!")
    assert names(scope_for_user(Employee.objects.all(), root)) == ["Karim", "Outsider", "Rahim"]


def test_company_admin_sees_only_own_company(world, company):
    admin = User.objects.create_user("a@este.test", "pw-1234567!", role=Role.COMPANY_ADMIN, company=company)
    assert names(scope_for_user(Employee.objects.all(), admin)) == ["Karim", "Rahim"]


def test_manager_sees_only_managed_departments(world, company):
    mgr = User.objects.create_user("m@este.test", "pw-1234567!", role=Role.MANAGER, company=company)
    mgr.managed_departments.add(world.pharmacy)
    assert names(scope_for_user(Employee.objects.all(), mgr)) == ["Rahim"]


def test_manager_without_departments_sees_no_employees(world, company):
    mgr = User.objects.create_user("m@este.test", "pw-1234567!", role=Role.MANAGER, company=company)
    assert names(scope_for_user(Employee.objects.all(), mgr)) == []


def test_manager_department_list_is_company_scoped_only(world, company):
    mgr = User.objects.create_user("m@este.test", "pw-1234567!", role=Role.MANAGER, company=company)
    assert sorted(d.name for d in scope_for_user(Department.objects.all(), mgr)) == ["Pharmacy", "Sales"]


def test_anonymous_sees_nothing(world):
    assert names(scope_for_user(Employee.objects.all(), AnonymousUser())) == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: RUN-TESTS `companies/tests/test_scoping.py`
Expected: collection error `ImportError: cannot import name 'scope_for_user'`

- [ ] **Step 3: Implement scoping and the Employee model**

Append to `server/companies/tenancy.py`:
```python


def scope_for_user(queryset, user):
    """Limit a tenant queryset to what `user` may see. The single source of truth for tenant isolation."""
    if user is None or not getattr(user, "is_authenticated", False):
        return queryset.none()
    role = getattr(user, "role", None)
    if role == "super_admin":
        return queryset
    if role not in ("company_admin", "manager") or getattr(user, "company_id", None) is None:
        return queryset.none()
    queryset = queryset.filter(company_id=user.company_id)
    if role == "manager":
        path = getattr(queryset.model, "EMPLOYEE_PATH", None)
        if path is not None:
            lookup = f"{path}__department__in" if path else "department__in"
            queryset = queryset.filter(**{lookup: user.managed_departments.all()})
    return queryset
```

`server/monitoring/__init__.py`: empty file. `server/monitoring/migrations/__init__.py`: empty file.

`server/monitoring/apps.py`:
```python
from django.apps import AppConfig


class MonitoringConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "monitoring"
```

`server/monitoring/models.py`:
```python
from django.conf import settings
from django.db import models

from companies.tenancy import TenantModel


class Employee(TenantModel):
    EMPLOYEE_PATH = ""

    name = models.CharField(max_length=200)
    department = models.ForeignKey(
        "companies.Department", null=True, blank=True, on_delete=models.SET_NULL, related_name="employees"
    )
    manager = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="direct_reports"
    )
    active = models.BooleanField(default=True)

    def __str__(self):
        return self.name
```

`server/monitoring/admin.py`:
```python
from django.contrib import admin

from monitoring.models import Employee

admin.site.register(Employee)
```

Modify `server/argus/settings.py`: append `"monitoring",` after `"accounts",` in `INSTALLED_APPS`.

- [ ] **Step 4: Make migrations**

Run: `cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm/server && docker compose -f docker-compose.dev.yml run --rm web python manage.py makemigrations monitoring`
Expected: `monitoring/migrations/0001_initial.py` created with `Employee`.

- [ ] **Step 5: Run tests to verify they pass**

Run: RUN-TESTS
Expected: `16 passed`

- [ ] **Step 6: Commit**

```bash
cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm && git add server && git commit -m "feat(server): add Employee and scope_for_user tenant/role scoping"
```

---

### Task 5: Device, EnrollmentToken and protocol crypto

**Files:**
- Create: `server/devices/__init__.py`, `server/devices/apps.py`, `server/devices/crypto.py`, `server/devices/models.py`, `server/devices/admin.py`, `server/devices/migrations/__init__.py`
- Modify: `server/argus/settings.py`
- Test: `server/devices/tests/__init__.py`, `server/devices/tests/test_crypto.py`, `server/devices/tests/test_models.py`

- [ ] **Step 1: Write the failing tests**

`server/devices/tests/__init__.py`: empty file.

`server/devices/tests/test_crypto.py`:
```python
from devices.crypto import derive_device_key, sha256_hex, sign


def test_sha256_hex():
    assert sha256_hex("abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def test_derive_device_key_is_deterministic_and_depends_on_secret(settings):
    settings.ARGUS_DEVICE_KEY_SECRET = "s1"
    k1 = derive_device_key("device-1")
    assert k1 == derive_device_key("device-1")
    assert len(k1) == 64
    assert derive_device_key("device-2") != k1
    settings.ARGUS_DEVICE_KEY_SECRET = "s2"
    assert derive_device_key("device-1") != k1


def test_sign_covers_every_part():
    args = ("key", "POST", "/api/agent/events", "1700000000", b"{}")
    base = sign(*args)
    assert base == sign("key", "post", "/api/agent/events", "1700000000", b"{}")  # method case-insensitive
    variants = [
        sign("key2", "POST", "/api/agent/events", "1700000000", b"{}"),
        sign("key", "GET", "/api/agent/events", "1700000000", b"{}"),
        sign("key", "POST", "/api/agent/config", "1700000000", b"{}"),
        sign("key", "POST", "/api/agent/events", "1700000001", b"{}"),
        sign("key", "POST", "/api/agent/events", "1700000000", b"{ }"),
    ]
    assert all(v != base for v in variants)
```

`server/devices/tests/test_models.py`:
```python
from datetime import timedelta

import pytest
from django.utils import timezone

from devices.crypto import sha256_hex
from devices.models import Device, EnrollmentToken

pytestmark = pytest.mark.django_db


def test_issue_returns_raw_token_and_stores_only_hash(company):
    token, raw = EnrollmentToken.issue(company)
    assert token.token_hash == sha256_hex(raw)
    assert len(raw) >= 40
    assert token.is_usable()
    assert token.expires_at > timezone.now() + timedelta(days=6)


def test_expired_token_unusable(company):
    token, _ = EnrollmentToken.issue(company)
    token.expires_at = timezone.now() - timedelta(seconds=1)
    assert not token.is_usable()


def test_revoked_token_unusable(company):
    token, _ = EnrollmentToken.issue(company)
    token.revoked = True
    assert not token.is_usable()


def test_used_up_token_unusable(company):
    token, _ = EnrollmentToken.issue(company, max_uses=2)
    token.uses = 2
    assert not token.is_usable()


def test_device_has_uuid_primary_key(company):
    d = Device.objects.create(company=company, hostname="PC-01", os_version="Windows 11", agent_version="0.1.0")
    assert len(str(d.pk)) == 36
    assert d.revoked is False
    assert d.last_seen is None
    assert d.health == {}
```

- [ ] **Step 2: Run tests to verify they fail**

Run: RUN-TESTS `devices`
Expected: collection error `ModuleNotFoundError: No module named 'devices'`

- [ ] **Step 3: Implement crypto and models**

`server/devices/__init__.py`: empty file. `server/devices/migrations/__init__.py`: empty file.

`server/devices/apps.py`:
```python
from django.apps import AppConfig


class DevicesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "devices"
```

`server/devices/crypto.py`:
```python
"""Agent protocol crypto.

device_key = hex(HMAC-SHA256(ARGUS_DEVICE_KEY_SECRET, device_id))  -- derived, never stored
signature  = hex(HMAC-SHA256(device_key, METHOD + "\n" + PATH + "\n" + TIMESTAMP + "\n" + hex(SHA256(body))))
PATH is the URL path without query string; TIMESTAMP is unix seconds as a decimal string.
"""
import hashlib
import hmac

from django.conf import settings


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def derive_device_key(device_id: str) -> str:
    return hmac.new(settings.ARGUS_DEVICE_KEY_SECRET.encode(), device_id.encode(), hashlib.sha256).hexdigest()


def sign(key: str, method: str, path: str, timestamp: str, body: bytes) -> str:
    message = "\n".join([method.upper(), path, timestamp, hashlib.sha256(body).hexdigest()]).encode()
    return hmac.new(key.encode(), message, hashlib.sha256).hexdigest()
```

`server/devices/models.py`:
```python
import secrets
import uuid
from datetime import timedelta

from django.db import models
from django.utils import timezone

from companies.tenancy import TenantModel
from devices.crypto import sha256_hex


class EnrollmentToken(TenantModel):
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    max_uses = models.PositiveIntegerField(default=50)
    uses = models.PositiveIntegerField(default=0)
    revoked = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    @classmethod
    def issue(cls, company, days=7, max_uses=50):
        """Create a token. Returns (token, raw_value); the raw value is shown once and never stored."""
        raw = secrets.token_urlsafe(32)
        token = cls.objects.create(
            company=company,
            token_hash=sha256_hex(raw),
            expires_at=timezone.now() + timedelta(days=days),
            max_uses=max_uses,
        )
        return token, raw

    def is_usable(self):
        return not self.revoked and self.uses < self.max_uses and self.expires_at > timezone.now()


class Device(TenantModel):
    class Status(models.TextChoices):
        ONLINE = "online", "Online"
        OFFLINE = "offline", "Offline"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    hostname = models.CharField(max_length=255)
    os_version = models.CharField(max_length=100)
    agent_version = models.CharField(max_length=32)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OFFLINE)
    last_seen = models.DateTimeField(null=True, blank=True)
    health = models.JSONField(default=dict, blank=True)
    revoked = models.BooleanField(default=False)
    enrolled_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.hostname
```

`server/devices/admin.py`:
```python
from django.contrib import admin

from devices.models import Device, EnrollmentToken


@admin.register(Device)
class DeviceAdmin(admin.ModelAdmin):
    list_display = ("hostname", "company", "agent_version", "status", "last_seen", "revoked")
    list_filter = ("company", "status", "revoked")


@admin.register(EnrollmentToken)
class EnrollmentTokenAdmin(admin.ModelAdmin):
    list_display = ("company", "expires_at", "uses", "max_uses", "revoked")
    readonly_fields = ("token_hash",)
```

Modify `server/argus/settings.py`: append `"devices",` after `"monitoring",` in `INSTALLED_APPS`.

- [ ] **Step 4: Make migrations**

Run: `cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm/server && docker compose -f docker-compose.dev.yml run --rm web python manage.py makemigrations devices`
Expected: `devices/migrations/0001_initial.py` created.

- [ ] **Step 5: Run tests to verify they pass**

Run: RUN-TESTS
Expected: `24 passed`

- [ ] **Step 6: Commit**

```bash
cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm && git add server && git commit -m "feat(server): add Device, EnrollmentToken and agent protocol crypto"
```

---

### Task 6: Agent config builder and enrolment endpoint

**Files:**
- Create: `server/devices/config.py`, `server/devices/views.py`, `server/devices/urls.py`
- Modify: `server/argus/urls.py`
- Test: `server/devices/tests/test_config.py`, `server/devices/tests/test_enroll.py`

- [ ] **Step 1: Write the failing tests**

`server/devices/tests/test_config.py`:
```python
import pytest

from devices.config import build_agent_config

pytestmark = pytest.mark.django_db


def test_defaults(company):
    cfg = build_agent_config(company)
    assert cfg["screenshot_interval_s"] == 300
    assert cfg["idle_threshold_s"] == 180
    assert cfg["video"] == {"enabled": True, "fps": 1, "width": 1280, "segment_s": 300}
    assert cfg["ocr"]["video_frame_interval_s"] == 30
    assert cfg["keystrokes"]["enabled"] is True
    assert cfg["stealth"] is True
    assert cfg["timezone"] == "Asia/Dhaka"


def test_company_override_merges_nested_keys(company):
    company.capture_config = {"video": {"fps": 2}, "privacy": {"apps": ["bkash.exe"]}}
    company.stealth = False
    cfg = build_agent_config(company)
    assert cfg["video"] == {"enabled": True, "fps": 2, "width": 1280, "segment_s": 300}
    assert cfg["privacy"]["apps"] == ["bkash.exe"]
    assert cfg["privacy"]["url_patterns"] == []
    assert cfg["stealth"] is False


def test_override_does_not_mutate_defaults(company):
    company.capture_config = {"video": {"fps": 5}}
    build_agent_config(company)
    company.capture_config = {}
    assert build_agent_config(company)["video"]["fps"] == 1
```

`server/devices/tests/test_enroll.py`:
```python
from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from devices.crypto import derive_device_key
from devices.models import Device, EnrollmentToken

pytestmark = pytest.mark.django_db
URL = "/api/agent/enroll"


def payload(raw, **over):
    data = {"token": raw, "hostname": "PC-01", "os_version": "Windows 11 23H2", "agent_version": "0.1.0"}
    data.update(over)
    return data


def test_enroll_success(company):
    token, raw = EnrollmentToken.issue(company)
    r = APIClient().post(URL, payload(raw), format="json")
    assert r.status_code == 201, r.data
    device = Device.objects.get(pk=r.data["device_id"])
    assert device.company == company
    assert device.hostname == "PC-01"
    assert r.data["device_key"] == derive_device_key(str(device.pk))
    assert r.data["config"]["video"]["fps"] == 1
    token.refresh_from_db()
    assert token.uses == 1


def test_enroll_rejects_unknown_token(db):
    r = APIClient().post(URL, payload("not-a-real-token"), format="json")
    assert r.status_code == 403
    assert Device.objects.count() == 0


def test_enroll_rejects_expired_token(company):
    token, raw = EnrollmentToken.issue(company)
    EnrollmentToken.objects.filter(pk=token.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
    r = APIClient().post(URL, payload(raw), format="json")
    assert r.status_code == 403


def test_enroll_rejects_when_seat_limit_reached(company):
    company.seat_limit = 1
    company.save()
    Device.objects.create(company=company, hostname="PC-00", os_version="Windows 10", agent_version="0.1.0")
    _, raw = EnrollmentToken.issue(company)
    r = APIClient().post(URL, payload(raw), format="json")
    assert r.status_code == 403
    assert "Seat limit" in r.data["detail"]


def test_revoked_devices_do_not_count_against_seats(company):
    company.seat_limit = 1
    company.save()
    Device.objects.create(company=company, hostname="OLD", os_version="Windows 10", agent_version="0.1.0", revoked=True)
    _, raw = EnrollmentToken.issue(company)
    assert APIClient().post(URL, payload(raw), format="json").status_code == 201


def test_enroll_validates_payload(company):
    _, raw = EnrollmentToken.issue(company)
    data = payload(raw)
    del data["hostname"]
    r = APIClient().post(URL, data, format="json")
    assert r.status_code == 400
    assert "hostname" in r.data
```

- [ ] **Step 2: Run tests to verify they fail**

Run: RUN-TESTS `devices`
Expected: collection error `ModuleNotFoundError: No module named 'devices.config'`

- [ ] **Step 3: Implement config, view and URLs**

`server/devices/config.py`:
```python
import copy

DEFAULT_CAPTURE_CONFIG = {
    "poll_interval_s": 1,
    "idle_threshold_s": 180,
    "screenshot_interval_s": 300,
    "heartbeat_s": 30,
    "video": {"enabled": True, "fps": 1, "width": 1280, "segment_s": 300},
    "ocr": {"enabled": True, "video_frame_interval_s": 30},
    "keystrokes": {"enabled": True},
    "privacy": {"apps": [], "url_patterns": []},
    "upload": {"batch_interval_s": 30},
}


def _deep_merge(base: dict, override: dict) -> dict:
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def build_agent_config(company) -> dict:
    config = _deep_merge(DEFAULT_CAPTURE_CONFIG, company.capture_config or {})
    config["stealth"] = company.stealth
    config["timezone"] = company.timezone
    return config
```

`server/devices/views.py`:
```python
from django.db import transaction
from django.db.models import F
from rest_framework import serializers, status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from devices.config import build_agent_config
from devices.crypto import derive_device_key, sha256_hex
from devices.models import Device, EnrollmentToken


class EnrollSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=256)
    hostname = serializers.CharField(max_length=255)
    os_version = serializers.CharField(max_length=100)
    agent_version = serializers.CharField(max_length=32)


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def enroll(request):
    s = EnrollSerializer(data=request.data)
    s.is_valid(raise_exception=True)
    data = s.validated_data
    with transaction.atomic():
        token = (
            EnrollmentToken.objects.select_for_update()
            .select_related("company")
            .filter(token_hash=sha256_hex(data["token"]))
            .first()
        )
        if token is None or not token.is_usable():
            return Response({"detail": "Invalid or expired enrollment token."}, status=status.HTTP_403_FORBIDDEN)
        company = token.company
        active_devices = Device.objects.filter(company=company, revoked=False).count()
        if active_devices >= company.seat_limit:
            return Response({"detail": "Seat limit reached for this company."}, status=status.HTTP_403_FORBIDDEN)
        EnrollmentToken.objects.filter(pk=token.pk).update(uses=F("uses") + 1)
        device = Device.objects.create(
            company=company,
            hostname=data["hostname"],
            os_version=data["os_version"],
            agent_version=data["agent_version"],
        )
    return Response(
        {
            "device_id": str(device.pk),
            "device_key": derive_device_key(str(device.pk)),
            "config": build_agent_config(company),
        },
        status=status.HTTP_201_CREATED,
    )
```

`server/devices/urls.py`:
```python
from django.urls import path

from devices import views

urlpatterns = [
    path("enroll", views.enroll, name="agent-enroll"),
]
```

Replace `server/argus/urls.py`:
```python
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/agent/", include("devices.urls")),
]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: RUN-TESTS
Expected: `33 passed`

- [ ] **Step 5: Commit**

```bash
cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm && git add server && git commit -m "feat(server): agent enrolment endpoint with seat limit and config builder"
```

---

### Task 7: HMAC device authentication and config endpoint

**Files:**
- Create: `server/devices/auth.py`
- Modify: `server/devices/views.py`, `server/devices/urls.py`, `server/conftest.py`
- Test: `server/devices/tests/test_auth.py`

- [ ] **Step 1: Add the signed agent client fixture**

Append to `server/conftest.py`:
```python


import json
import time

from rest_framework.test import APIClient

from devices.crypto import derive_device_key, sign
from devices.models import Device


@pytest.fixture
def device(company):
    return Device.objects.create(company=company, hostname="PC-01", os_version="Windows 11", agent_version="0.1.0")


class SignedAgentClient:
    """Test client that signs requests exactly like the Rust agent."""

    def __init__(self, device, key=None):
        self.device = device
        self.key = key or derive_device_key(str(device.pk))
        self.client = APIClient()

    def request(self, method, path, payload=None, timestamp=None):
        body = b"" if payload is None else json.dumps(payload).encode()
        ts = str(int(time.time()) if timestamp is None else timestamp)
        signature = sign(self.key, method, path, ts, body)
        return self.client.generic(
            method,
            path,
            data=body,
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Device {self.device.pk}:{signature}",
            HTTP_X_TIMESTAMP=ts,
        )

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, payload, **kw):
        return self.request("POST", path, payload, **kw)


@pytest.fixture
def agent(device):
    return SignedAgentClient(device)
```

- [ ] **Step 2: Write the failing tests**

`server/devices/tests/test_auth.py`:
```python
import time
import uuid

import pytest
from rest_framework.test import APIClient

from conftest import SignedAgentClient
from devices.crypto import derive_device_key, sign
from devices.models import Device

pytestmark = pytest.mark.django_db
URL = "/api/agent/config"


def test_valid_signature_returns_config_and_touches_last_seen(agent, device):
    r = agent.get(URL)
    assert r.status_code == 200, r.data
    assert r.data["video"]["fps"] == 1
    device.refresh_from_db()
    assert device.last_seen is not None


def test_missing_credentials_rejected(device):
    assert APIClient().get(URL).status_code == 401


def test_wrong_key_rejected(device):
    assert SignedAgentClient(device, key="0" * 64).get(URL).status_code == 401


def test_stale_timestamp_rejected(agent):
    assert agent.get(URL, timestamp=int(time.time()) - 301).status_code == 401


def test_future_timestamp_rejected(agent):
    assert agent.get(URL, timestamp=int(time.time()) + 301).status_code == 401


def test_revoked_device_rejected(agent, device):
    device.revoked = True
    device.save()
    assert agent.get(URL).status_code == 401


def test_unknown_device_rejected(company):
    ghost = Device(id=uuid.uuid4(), company=company, hostname="ghost", os_version="x", agent_version="x")
    assert SignedAgentClient(ghost).get(URL).status_code == 401


def test_malformed_header_rejected(device):
    r = APIClient().get(URL, HTTP_AUTHORIZATION="Device no-colon-here", HTTP_X_TIMESTAMP=str(int(time.time())))
    assert r.status_code == 401


def test_non_uuid_device_id_rejected(device):
    r = APIClient().get(URL, HTTP_AUTHORIZATION="Device abc:def", HTTP_X_TIMESTAMP=str(int(time.time())))
    assert r.status_code == 401


def test_tampered_body_rejected(device):
    ts = str(int(time.time()))
    key = derive_device_key(str(device.pk))
    signature = sign(key, "POST", "/api/agent/events", ts, b'{"a":1}')
    r = APIClient().generic(
        "POST",
        "/api/agent/events",
        data=b'{"a":2}',
        content_type="application/json",
        HTTP_AUTHORIZATION=f"Device {device.pk}:{signature}",
        HTTP_X_TIMESTAMP=ts,
    )
    assert r.status_code == 401
```

Note: `test_tampered_body_rejected` targets `/api/agent/events`, which is added in Task 9. Until then it returns 404. It is expected to fail in this task and pass after Task 9.

- [ ] **Step 3: Run tests to verify they fail**

Run: RUN-TESTS `devices/tests/test_auth.py`
Expected: FAIL. Most tests get `404` because `/api/agent/config` does not exist yet.

- [ ] **Step 4: Implement authentication and the config view**

`server/devices/auth.py`:
```python
import hmac
import time

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import BasePermission

from devices.crypto import derive_device_key, sign
from devices.models import Device


class DeviceUser:
    """Stand-in for request.user on agent requests. Has no role, so scope_for_user() gives it nothing."""

    is_authenticated = True
    is_anonymous = False

    def __init__(self, device):
        self.device = device


class DeviceAuthentication(BaseAuthentication):
    keyword = "Device"

    def authenticate(self, request):
        header = request.headers.get("Authorization", "")
        if not header.startswith(self.keyword + " "):
            return None
        device_id, sep, signature = header[len(self.keyword) + 1 :].partition(":")
        if not sep or not device_id or not signature:
            raise AuthenticationFailed("Malformed device credentials.")
        timestamp = request.headers.get("X-Timestamp", "")
        try:
            ts = int(timestamp)
        except ValueError:
            raise AuthenticationFailed("Missing or invalid timestamp.")
        if abs(time.time() - ts) > settings.ARGUS_AGENT_CLOCK_SKEW_SECONDS:
            raise AuthenticationFailed("Timestamp outside allowed window.")
        try:
            device = Device.objects.select_related("company").get(pk=device_id)
        except (Device.DoesNotExist, ValidationError, ValueError):
            raise AuthenticationFailed("Unknown device.")
        if device.revoked:
            raise AuthenticationFailed("Device revoked.")
        expected = sign(derive_device_key(str(device.pk)), request.method, request.path, timestamp, request.body)
        if not hmac.compare_digest(expected, signature):
            raise AuthenticationFailed("Bad signature.")
        Device.objects.filter(pk=device.pk).update(last_seen=timezone.now())
        return DeviceUser(device), device

    def authenticate_header(self, request):
        return self.keyword


class IsDevice(BasePermission):
    def has_permission(self, request, view):
        return isinstance(request.auth, Device)
```

Append to `server/devices/views.py`:
```python


from devices.auth import DeviceAuthentication, IsDevice


@api_view(["GET"])
@authentication_classes([DeviceAuthentication])
@permission_classes([IsDevice])
def agent_config(request):
    return Response(build_agent_config(request.auth.company))
```

Replace `server/devices/urls.py`:
```python
from django.urls import path

from devices import views

urlpatterns = [
    path("enroll", views.enroll, name="agent-enroll"),
    path("config", views.agent_config, name="agent-config"),
]
```

- [ ] **Step 5: Run tests to verify they pass (except the events-dependent one)**

Run: RUN-TESTS `devices/tests/test_auth.py`
Expected: `9 passed, 1 failed`. The failure is `test_tampered_body_rejected` with a 404, which is fixed in Task 9.

- [ ] **Step 6: Commit**

```bash
cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm && git add server && git commit -m "feat(server): HMAC-signed device authentication and agent config endpoint"
```

---

### Task 8: Monitoring models and Windows-account mapping

**Files:**
- Modify: `server/monitoring/models.py`, `server/monitoring/admin.py`
- Create: `server/monitoring/services.py`
- Test: `server/monitoring/tests/__init__.py`, `server/monitoring/tests/test_models.py`

- [ ] **Step 1: Write the failing tests**

`server/monitoring/tests/__init__.py`: empty file.

`server/monitoring/tests/test_models.py`:
```python
import uuid
from datetime import timedelta

import pytest
from django.db import IntegrityError
from django.utils import timezone

from monitoring.models import ActivityEvent, Employee, KeystrokeBlock, ScreenText, Session, WindowsAccount
from monitoring.services import map_windows_account

pytestmark = pytest.mark.django_db
SID = "S-1-5-21-1111111111-2222222222-3333333333-1001"


@pytest.fixture
def session(company, device):
    wa = WindowsAccount.objects.create(company=company, sid=SID, username="rahim", domain="ESTE")
    return Session.objects.create(
        company=company, device=device, windows_account=wa, client_session_id=uuid.uuid4(), started_at=timezone.now()
    )


def make_rows(session):
    now = timezone.now()
    common = dict(company=session.company, session=session)
    ActivityEvent.objects.create(
        **common, event_id=uuid.uuid4(), start=now, end=now + timedelta(seconds=5), app="EXCEL.EXE", title="Book1"
    )
    KeystrokeBlock.objects.create(
        **common, event_id=uuid.uuid4(), start=now, end=now, app="EXCEL.EXE", title="Book1", text="hello"
    )
    ScreenText.objects.create(**common, event_id=uuid.uuid4(), captured_at=now, source="screenshot", text="Invoice")


def test_windows_account_sid_unique_per_company(company, other_company):
    WindowsAccount.objects.create(company=company, sid=SID, username="rahim")
    WindowsAccount.objects.create(company=other_company, sid=SID, username="rahim")
    with pytest.raises(IntegrityError):
        WindowsAccount.objects.create(company=company, sid=SID, username="rahim2")


def test_event_id_is_unique(session):
    eid = uuid.uuid4()
    now = timezone.now()
    ActivityEvent.objects.create(company=session.company, session=session, event_id=eid, start=now, end=now, app="a")
    with pytest.raises(IntegrityError):
        ActivityEvent.objects.create(company=session.company, session=session, event_id=eid, start=now, end=now, app="a")


def test_map_windows_account_backfills_existing_rows(session, company):
    make_rows(session)
    rahim = Employee.objects.create(company=company, name="Rahim")
    map_windows_account(session.windows_account, rahim)
    assert session.windows_account.employee == rahim
    assert ActivityEvent.objects.get().employee == rahim
    assert KeystrokeBlock.objects.get().employee == rahim
    assert ScreenText.objects.get().employee == rahim


def test_unmapping_clears_employee(session, company):
    make_rows(session)
    rahim = Employee.objects.create(company=company, name="Rahim")
    map_windows_account(session.windows_account, rahim)
    map_windows_account(session.windows_account, None)
    assert ActivityEvent.objects.get().employee is None


def test_map_rejects_employee_from_other_company(session, other_company):
    outsider = Employee.objects.create(company=other_company, name="Outsider")
    with pytest.raises(ValueError):
        map_windows_account(session.windows_account, outsider)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: RUN-TESTS `monitoring`
Expected: collection error `ImportError: cannot import name 'ActivityEvent'`

- [ ] **Step 3: Implement the models and service**

Append to `server/monitoring/models.py`:
```python


class WindowsAccount(TenantModel):
    EMPLOYEE_PATH = "employee"

    sid = models.CharField(max_length=184)
    username = models.CharField(max_length=256)
    domain = models.CharField(max_length=256, blank=True)
    employee = models.ForeignKey(
        Employee, null=True, blank=True, on_delete=models.SET_NULL, related_name="windows_accounts"
    )

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "sid"], name="uniq_windows_sid_per_company")]

    def __str__(self):
        return f"{self.domain}\\{self.username}" if self.domain else self.username


class Session(TenantModel):
    EMPLOYEE_PATH = "windows_account__employee"

    device = models.ForeignKey("devices.Device", on_delete=models.CASCADE, related_name="sessions")
    windows_account = models.ForeignKey(WindowsAccount, on_delete=models.CASCADE, related_name="sessions")
    client_session_id = models.UUIDField()
    started_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["device", "client_session_id"], name="uniq_client_session_per_device")
        ]


class CapturedRow(TenantModel):
    """Common fields for every row uploaded by the agent. event_id makes ingest idempotent."""

    EMPLOYEE_PATH = "employee"

    event_id = models.UUIDField(unique=True)
    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name="+")
    employee = models.ForeignKey(Employee, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        abstract = True


class ActivityEvent(CapturedRow):
    start = models.DateTimeField()
    end = models.DateTimeField()
    app = models.CharField(max_length=256)
    title = models.CharField(max_length=1024, blank=True)
    url = models.CharField(max_length=2048, blank=True)
    domain = models.CharField(max_length=255, blank=True)
    idle = models.BooleanField(default=False)

    class Meta:
        indexes = [models.Index(fields=["employee", "start"], name="activity_employee_start")]


class KeystrokeBlock(CapturedRow):
    start = models.DateTimeField()
    end = models.DateTimeField()
    app = models.CharField(max_length=256)
    title = models.CharField(max_length=1024, blank=True)
    url = models.CharField(max_length=2048, blank=True)
    text = models.TextField()

    class Meta:
        indexes = [models.Index(fields=["employee", "start"], name="keys_employee_start")]


class ScreenText(CapturedRow):
    class Source(models.TextChoices):
        SCREENSHOT = "screenshot", "Screenshot"
        VIDEO_FRAME = "video_frame", "Video frame"

    captured_at = models.DateTimeField()
    source = models.CharField(max_length=16, choices=Source.choices)
    ref_id = models.CharField(max_length=128, blank=True)
    text = models.TextField()

    class Meta:
        indexes = [models.Index(fields=["employee", "captured_at"], name="screentext_employee_time")]
```

`server/monitoring/services.py`:
```python
from django.db import transaction

from monitoring.models import ActivityEvent, KeystrokeBlock, ScreenText

CAPTURED_MODELS = (ActivityEvent, KeystrokeBlock, ScreenText)


def map_windows_account(windows_account, employee):
    """Link a Windows account to an employee (or unlink with None) and re-attribute all its captured rows."""
    if employee is not None and employee.company_id != windows_account.company_id:
        raise ValueError("Employee belongs to a different company.")
    with transaction.atomic():
        windows_account.employee = employee
        windows_account.save(update_fields=["employee"])
        for model in CAPTURED_MODELS:
            model.objects.filter(session__windows_account=windows_account).update(employee=employee)
```

Replace `server/monitoring/admin.py`:
```python
from django.contrib import admin

from monitoring.models import ActivityEvent, Employee, KeystrokeBlock, ScreenText, Session, WindowsAccount

admin.site.register(Employee)
admin.site.register(WindowsAccount)
admin.site.register(Session)
admin.site.register(ActivityEvent)
admin.site.register(KeystrokeBlock)
admin.site.register(ScreenText)
```

- [ ] **Step 4: Make migrations**

Run: `cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm/server && docker compose -f docker-compose.dev.yml run --rm web python manage.py makemigrations monitoring`
Expected: `monitoring/migrations/0002_...py` created with WindowsAccount, Session, ActivityEvent, KeystrokeBlock, ScreenText.

- [ ] **Step 5: Run tests to verify they pass**

Run: RUN-TESTS `monitoring`
Expected: `5 passed`

- [ ] **Step 6: Commit**

```bash
cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm && git add server && git commit -m "feat(server): monitoring models and Windows-account to employee mapping"
```

---

### Task 9: Event ingest endpoint

**Files:**
- Create: `server/monitoring/serializers.py`, `server/monitoring/views.py`
- Modify: `server/monitoring/services.py`, `server/devices/urls.py`
- Test: `server/monitoring/tests/test_ingest.py`

**Wire format** for `POST /api/agent/events`: one Windows session per batch, JSON, signed.
```json
{
  "session": {"client_session_id": "uuid", "sid": "S-1-5-21-...", "username": "rahim", "domain": "ESTE",
              "started_at": "2026-11-24T03:00:00Z", "ended_at": null},
  "events": [
    {"type": "activity", "event_id": "uuid", "start": "...", "end": "...", "app": "chrome.exe",
     "title": "Sheet1 - Google Sheets", "url": "https://docs.google.com/spreadsheets/d/x", "idle": false},
    {"type": "keystrokes", "event_id": "uuid", "start": "...", "end": "...", "app": "...", "title": "...", "url": "", "text": "..."},
    {"type": "screen_text", "event_id": "uuid", "captured_at": "...", "source": "screenshot", "ref_id": "", "text": "..."}
  ]
}
```
Response is `200 {"received": {"activity": n, "keystrokes": n, "screen_text": n}}`. Re-sent events are silently ignored because `event_id` is unique.

- [ ] **Step 1: Write the failing tests**

`server/monitoring/tests/test_ingest.py`:
```python
import uuid

import pytest
from rest_framework.test import APIClient

from monitoring.models import ActivityEvent, Employee, KeystrokeBlock, ScreenText, Session, WindowsAccount
from monitoring.services import domain_of

pytestmark = pytest.mark.django_db
URL = "/api/agent/events"
SID = "S-1-5-21-1111111111-2222222222-3333333333-1001"


def make_batch(session_id=None, ended_at=None, events=None):
    return {
        "session": {
            "client_session_id": str(session_id or uuid.uuid4()),
            "sid": SID,
            "username": "rahim",
            "domain": "ESTE",
            "started_at": "2026-11-24T03:00:00Z",
            "ended_at": ended_at,
        },
        "events": events
        if events is not None
        else [
            {
                "type": "activity",
                "event_id": str(uuid.uuid4()),
                "start": "2026-11-24T03:00:00Z",
                "end": "2026-11-24T03:00:30Z",
                "app": "chrome.exe",
                "title": "Stock - Google Sheets",
                "url": "https://docs.google.com/spreadsheets/d/abc",
                "idle": False,
            },
            {
                "type": "keystrokes",
                "event_id": str(uuid.uuid4()),
                "start": "2026-11-24T03:00:00Z",
                "end": "2026-11-24T03:00:20Z",
                "app": "chrome.exe",
                "title": "Stock - Google Sheets",
                "url": "https://docs.google.com/spreadsheets/d/abc",
                "text": "paracetamol 500 ",
            },
            {
                "type": "screen_text",
                "event_id": str(uuid.uuid4()),
                "captured_at": "2026-11-24T03:00:10Z",
                "source": "screenshot",
                "ref_id": "",
                "text": "Stock list Paracetamol",
            },
        ],
    }


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://docs.google.com/spreadsheets/d/abc", "docs.google.com"),
        ("HTTPS://Mail.Google.com/", "mail.google.com"),
        ("web.whatsapp.com/", "web.whatsapp.com"),
        ("", ""),
    ],
)
def test_domain_of(url, expected):
    assert domain_of(url) == expected


def test_ingest_creates_rows(agent, company):
    r = agent.post(URL, make_batch())
    assert r.status_code == 200, r.data
    assert r.data["received"] == {"activity": 1, "keystrokes": 1, "screen_text": 1}
    wa = WindowsAccount.objects.get(company=company, sid=SID)
    assert (wa.username, wa.domain, wa.employee) == ("rahim", "ESTE", None)
    ev = ActivityEvent.objects.get()
    assert ev.company == company
    assert ev.domain == "docs.google.com"
    assert ev.session.device == agent.device
    assert KeystrokeBlock.objects.get().text == "paracetamol 500 "
    assert ScreenText.objects.get().source == "screenshot"


def test_ingest_is_idempotent(agent):
    batch = make_batch()
    assert agent.post(URL, batch).status_code == 200
    assert agent.post(URL, batch).status_code == 200
    assert ActivityEvent.objects.count() == 1
    assert KeystrokeBlock.objects.count() == 1
    assert ScreenText.objects.count() == 1
    assert Session.objects.count() == 1


def test_ingest_attaches_mapped_employee(agent, company):
    rahim = Employee.objects.create(company=company, name="Rahim")
    WindowsAccount.objects.create(company=company, sid=SID, username="rahim", employee=rahim)
    agent.post(URL, make_batch())
    assert ActivityEvent.objects.get().employee == rahim


def test_ingest_closes_session(agent):
    sid = uuid.uuid4()
    agent.post(URL, make_batch(session_id=sid))
    agent.post(URL, make_batch(session_id=sid, ended_at="2026-11-24T11:00:00Z", events=[]))
    assert Session.objects.get().ended_at is not None


def test_unknown_event_type_rejects_whole_batch(agent):
    batch = make_batch()
    batch["events"].append({"type": "teleport", "event_id": str(uuid.uuid4())})
    r = agent.post(URL, batch)
    assert r.status_code == 400
    assert ActivityEvent.objects.count() == 0


def test_end_before_start_rejected(agent):
    batch = make_batch()
    batch["events"][0]["end"] = "2026-11-24T02:59:00Z"
    assert agent.post(URL, batch).status_code == 400


def test_requires_device_auth(db):
    assert APIClient().post(URL, make_batch(), format="json").status_code == 401


def test_same_sid_in_other_company_stays_separate(agent, company, other_company):
    WindowsAccount.objects.create(company=other_company, sid=SID, username="someone")
    agent.post(URL, make_batch())
    assert WindowsAccount.objects.filter(sid=SID).count() == 2
    assert ActivityEvent.objects.get().company == company
```

- [ ] **Step 2: Run tests to verify they fail**

Run: RUN-TESTS `monitoring/tests/test_ingest.py`
Expected: collection error `ImportError: cannot import name 'domain_of'`

- [ ] **Step 3: Implement serializers, service and view**

`server/monitoring/serializers.py`:
```python
from django.conf import settings
from rest_framework import serializers


class SessionInSerializer(serializers.Serializer):
    client_session_id = serializers.UUIDField()
    sid = serializers.CharField(max_length=184)
    username = serializers.CharField(max_length=256)
    domain = serializers.CharField(max_length=256, allow_blank=True, default="")
    started_at = serializers.DateTimeField()
    ended_at = serializers.DateTimeField(required=False, allow_null=True)


class _TimeRangeMixin:
    def validate(self, attrs):
        if attrs["end"] < attrs["start"]:
            raise serializers.ValidationError({"end": "end must not be before start."})
        return attrs


class ActivityInSerializer(_TimeRangeMixin, serializers.Serializer):
    event_id = serializers.UUIDField()
    start = serializers.DateTimeField()
    end = serializers.DateTimeField()
    app = serializers.CharField(max_length=256)
    title = serializers.CharField(max_length=1024, allow_blank=True, default="")
    url = serializers.CharField(max_length=2048, allow_blank=True, default="")
    idle = serializers.BooleanField(default=False)


class KeystrokesInSerializer(_TimeRangeMixin, serializers.Serializer):
    event_id = serializers.UUIDField()
    start = serializers.DateTimeField()
    end = serializers.DateTimeField()
    app = serializers.CharField(max_length=256)
    title = serializers.CharField(max_length=1024, allow_blank=True, default="")
    url = serializers.CharField(max_length=2048, allow_blank=True, default="")
    text = serializers.CharField(max_length=20000, trim_whitespace=False)


class ScreenTextInSerializer(serializers.Serializer):
    event_id = serializers.UUIDField()
    captured_at = serializers.DateTimeField()
    source = serializers.ChoiceField(choices=["screenshot", "video_frame"])
    ref_id = serializers.CharField(max_length=128, allow_blank=True, default="")
    text = serializers.CharField(max_length=50000, trim_whitespace=False)


EVENT_SERIALIZERS = {
    "activity": ActivityInSerializer,
    "keystrokes": KeystrokesInSerializer,
    "screen_text": ScreenTextInSerializer,
}


class BatchSerializer(serializers.Serializer):
    session = SessionInSerializer()
    events = serializers.ListField(
        child=serializers.DictField(), allow_empty=True, max_length=settings.ARGUS_MAX_EVENTS_PER_BATCH
    )

    def validate_events(self, items):
        validated, errors = [], {}
        for index, item in enumerate(items):
            serializer_cls = EVENT_SERIALIZERS.get(item.get("type"))
            if serializer_cls is None:
                errors[index] = {"type": ["Unknown event type."]}
                continue
            s = serializer_cls(data=item)
            if s.is_valid():
                validated.append((item["type"], s.validated_data))
            else:
                errors[index] = s.errors
        if errors:
            raise serializers.ValidationError(errors)
        return validated
```

Append to `server/monitoring/services.py`:
```python


from urllib.parse import urlsplit

from monitoring.models import Session, WindowsAccount


def domain_of(url: str) -> str:
    if not url:
        return ""
    parsed = urlsplit(url if "://" in url else f"http://{url}")
    return (parsed.hostname or "").lower()


def ingest_batch(device, session_data, events):
    """Store one validated agent batch. Duplicate event_ids are ignored, so retries are safe."""
    company_id = device.company_id
    with transaction.atomic():
        wa, created = WindowsAccount.objects.get_or_create(
            company_id=company_id,
            sid=session_data["sid"],
            defaults={"username": session_data["username"], "domain": session_data["domain"]},
        )
        if not created and (wa.username, wa.domain) != (session_data["username"], session_data["domain"]):
            wa.username, wa.domain = session_data["username"], session_data["domain"]
            wa.save(update_fields=["username", "domain"])

        session, _ = Session.objects.get_or_create(
            device=device,
            client_session_id=session_data["client_session_id"],
            defaults={"company_id": company_id, "windows_account": wa, "started_at": session_data["started_at"]},
        )
        ended_at = session_data.get("ended_at")
        if ended_at and session.ended_at != ended_at:
            session.ended_at = ended_at
            session.save(update_fields=["ended_at"])

        common = {"company_id": company_id, "session": session, "employee_id": wa.employee_id}
        rows = {"activity": [], "keystrokes": [], "screen_text": []}
        for kind, data in events:
            if kind == "activity":
                rows[kind].append(ActivityEvent(**common, **data, domain=domain_of(data["url"])))
            elif kind == "keystrokes":
                rows[kind].append(KeystrokeBlock(**common, **data))
            else:
                rows[kind].append(ScreenText(**common, **data))

        ActivityEvent.objects.bulk_create(rows["activity"], ignore_conflicts=True)
        KeystrokeBlock.objects.bulk_create(rows["keystrokes"], ignore_conflicts=True)
        ScreenText.objects.bulk_create(rows["screen_text"], ignore_conflicts=True)

    return {kind: len(items) for kind, items in rows.items()}
```

`server/monitoring/views.py`:
```python
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.response import Response

from devices.auth import DeviceAuthentication, IsDevice
from monitoring.serializers import BatchSerializer
from monitoring.services import ingest_batch


@api_view(["POST"])
@authentication_classes([DeviceAuthentication])
@permission_classes([IsDevice])
def ingest_events(request):
    s = BatchSerializer(data=request.data)
    s.is_valid(raise_exception=True)
    received = ingest_batch(request.auth, s.validated_data["session"], s.validated_data["events"])
    return Response({"received": received})
```

Replace `server/devices/urls.py`:
```python
from django.urls import path

from devices import views
from monitoring.views import ingest_events

urlpatterns = [
    path("enroll", views.enroll, name="agent-enroll"),
    path("config", views.agent_config, name="agent-config"),
    path("events", ingest_events, name="agent-events"),
]
```

- [ ] **Step 4: Run the full suite**

Run: RUN-TESTS
Expected: all pass, including `devices/tests/test_auth.py::test_tampered_body_rejected`: `60 passed`

- [ ] **Step 5: Commit**

```bash
cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm && git add server && git commit -m "feat(server): idempotent signed event ingest for activity, keystrokes and screen text"
```

---

### Task 10: Tenant-isolation check, spec sync, and wrap-up

**Files:**
- Test: `server/monitoring/tests/test_isolation.py`
- Modify: `docs/superpowers/specs/2026-11-24-argus-phase1-design.md` (§5.3 auth line, §7 device-key line)

- [ ] **Step 1: Write the isolation tests**

`server/monitoring/tests/test_isolation.py`:
```python
import uuid

import pytest
from django.utils import timezone

from accounts.models import Role, User
from companies.models import Department
from companies.tenancy import scope_for_user
from devices.models import Device
from monitoring.models import ActivityEvent, Employee, Session, WindowsAccount

pytestmark = pytest.mark.django_db


def seed(company, dept_name, emp_name, sid):
    dept = Department.objects.create(company=company, name=dept_name)
    emp = Employee.objects.create(company=company, name=emp_name, department=dept)
    dev = Device.objects.create(company=company, hostname=f"{emp_name}-PC", os_version="Windows 11", agent_version="0.1.0")
    wa = WindowsAccount.objects.create(company=company, sid=sid, username=emp_name.lower(), employee=emp)
    sess = Session.objects.create(
        company=company, device=dev, windows_account=wa, client_session_id=uuid.uuid4(), started_at=timezone.now()
    )
    now = timezone.now()
    ActivityEvent.objects.create(
        company=company, session=sess, employee=emp, event_id=uuid.uuid4(), start=now, end=now, app=f"{emp_name}.exe"
    )
    return dept


def test_company_admin_never_sees_other_company_rows(company, other_company):
    seed(company, "Pharmacy", "Rahim", "S-1")
    seed(other_company, "Ops", "Outsider", "S-2")
    admin = User.objects.create_user("a@este.test", "pw-1234567!", role=Role.COMPANY_ADMIN, company=company)
    for model in (ActivityEvent, Session, WindowsAccount, Employee, Device):
        rows = scope_for_user(model.objects.all(), admin)
        assert rows.count() == 1, model.__name__
        assert all(r.company_id == company.id for r in rows), model.__name__


def test_manager_sees_activity_only_for_managed_department(company):
    pharmacy = seed(company, "Pharmacy", "Rahim", "S-1")
    seed(company, "Sales", "Karim", "S-2")
    mgr = User.objects.create_user("m@este.test", "pw-1234567!", role=Role.MANAGER, company=company)
    mgr.managed_departments.add(pharmacy)
    assert [e.app for e in scope_for_user(ActivityEvent.objects.all(), mgr)] == ["Rahim.exe"]
    assert scope_for_user(Session.objects.all(), mgr).count() == 1
```

- [ ] **Step 2: Run the full suite**

Run: RUN-TESTS
Expected: `62 passed`. These tests should pass straight away, because they lock in behaviour that already exists. If one fails, fix `scope_for_user` or the model's `EMPLOYEE_PATH`, not the test.

- [ ] **Step 3: Sync the spec with protocol decisions made in this plan**

In `docs/superpowers/specs/2026-11-24-argus-phase1-design.md`:
- Replace the auth sentence in §5.3:
  - Old: ``(auth header `Authorization: Device <device_id>:<HMAC-SHA256(key, method|path|timestamp|body_sha256)>` + `X-Timestamp`, ±5 min skew)``
  - New: ``(auth header `Authorization: Device <device_id>:<hex HMAC-SHA256(device_key, METHOD\nPATH\nTIMESTAMP\nhex SHA256(body))>` + `X-Timestamp` unix seconds, ±5 min skew; `device_key = HMAC-SHA256(ARGUS_DEVICE_KEY_SECRET, device_id)`, derived not stored; batches are plain JSON, gzip deferred)``
- Replace the device-key line in §7:
  - Old: `Device keys are stored hashed.`
  - New: `Device keys are derived from a server secret (never stored); revocation via Device.revoked.`
- Under §5.2 ActivityEvent, change `Partitioned by month on start` to `(monthly partitioning added in Plan 2 together with retention)`.

- [ ] **Step 4: Commit**

```bash
cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm && git add server docs && git commit -m "test(server): tenant isolation checks; sync spec with agent protocol"
```

- [ ] **Step 5: Report**

Tell the user:
- the test totals
- that nothing is deployed yet (deployment comes in Plan 8)
- which files would go to the server later: the whole `server/` folder

---

## Self-review notes

- **Covered by this plan:**
  - Spec §5.2 for Company, User, Department, Employee, WindowsAccount, Device, EnrollmentToken, Session, ActivityEvent, KeystrokeBlock, ScreenText
  - §5.3 enrol, config and events endpoints
  - Tenant isolation from §5.2
- **Moved to later plans (see the table above):**
  - Screenshot/VideoSegment, uploads, ProductivityRule, DailySummary, partitioning and retention → Plan 2
  - Search vectors and alerts → Plan 3
  - AuditLog and 2FA → Plan 4
  - WS endpoints → Plan 7
- **Type consistency:**
  - `derive_device_key`, `sign` and `sha256_hex` are defined in Task 5 and used in Tasks 6, 7 and 9.
  - `scope_for_user` is defined in Task 4 and used in Task 10.
  - `map_windows_account`, `domain_of` and `ingest_batch` live in `monitoring/services.py`.
  - The `received` response key matches the tests.
