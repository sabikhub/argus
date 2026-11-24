# Argus Plan 4b: Dashboard Data Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The data screens of the dashboard: a Recordings tab (MP4 player with an event track, 1–16× speed, multi-monitor switch, deep links and click-to-seek from the timeline), a Keystrokes tab, a Search page, and Alerts (list, detail, acknowledge, bulk acknowledge, rules editor). Every view of recordings, keystrokes and search, every acknowledgement and every rule change is audited.

**Architecture:**
- Same shape as Plan 4a. Every tenant query goes through `dashboard.scoping.scoped()` / `get_scoped_or_404()`, so anything outside the viewer's scope is a 404. Views stay thin; logic lives in `dashboard/services/*.py` with unit tests.
- Media stays private. `/app/media/video/<pk>` is an audited `no-store` 302 to a 300 s presigned URL; `/app/media/video/<pk>/thumb` is an unaudited, briefly cacheable 302.
- The player is a native `<video>` plus one small vanilla script (`player.js`) that builds the event strip from `/app/api/v1/employees/<id>/recording-events?segment=<pk>` with `textContent` only (titles are attacker-controlled).
- Search reuses `monitoring.search.search()`, which gains a `company_id` filter (a super admin's scope is every company) and a shared `web_query()` used by the Keystrokes filter too.
- Alerts reuse the existing `Alert` / `AlertRule` models. The rules editor validates through `alerts.params.normalize_params` and the model's own email check, so there is still exactly one validator.

**Tech Stack:** Django 5.2 (templates, `Paginator`, `{% querystring %}`), PostgreSQL 16 full-text search (`simple` config), HTMX 2.0.11 (vendored, already loaded), hand-written CSS and vanilla JS, pytest-django. Everything runs inside Docker; never use the host Python.

---

## Conventions (read once)

- **Run all commands from `server/`.** The full-suite command is:
  `docker compose -f docker-compose.dev.yml run --rm web sh -c "python manage.py makemigrations --check --dry-run && python manage.py check && pytest -q" 2>&1 | tee /tmp/argus-suite.log | tail -n 5`
  For a single file: `docker compose -f docker-compose.dev.yml run --rm web pytest -q path/to/test.py`
- **Counting tests.** pytest here prints only progress dots, with no summary line. Count the outcomes of the last run with:
  `grep -E '^[.FEsx]+ +\[' /tmp/argus-suite.log | sed -E 's/ +\[.*//' | tr -d '\n' | fold -w1 | sort | uniq -c`
  It prints one line per outcome character (`.` passed, `F` failed, `E` error, `s` skipped, `x` xfail). "Expected: N passed" below means that command prints exactly `N .` and nothing else. For a single-file run, pipe the same way: `docker compose -f docker-compose.dev.yml run --rm web pytest -q path/to/test.py 2>&1 | tee /tmp/argus-one.log | tail -n 20` then the same `grep` on `/tmp/argus-one.log`.
- **Baseline:** 491 tests pass on `feat/dashboard-data` before Task 1. Each task states the new total.
- **Dependencies:** this plan adds none.
- **Migrations:** create them with `docker compose -f docker-compose.dev.yml run --rm web python manage.py makemigrations <app> --name <name>`. Never hand-write schema SQL.
- **Docker:** Docker Desktop must be running. If `docker info` fails, run `open -a Docker` and wait about 20 s.
- **Tenant data:** dashboard code never calls `Model.objects` for tenant rows without going through `dashboard.scoping.scoped()` or `get_scoped_or_404()`. An object outside the viewer's scope is a **404**, never a 403.
- **Isolation guard:** `dashboard/tests/test_isolation.py::test_every_dashboard_url_is_in_this_suite` fails as soon as a URL exists in `dashboard/urls.py` without an entry in that suite. Every task that adds a URL adds its suite entry in the same task.
- **i18n:** every user-facing string goes through `{% translate %}` / `{% blocktranslate %}` in templates and `gettext` / `gettext_lazy` in Python. Numbers placed into inline `style` or `data-*` attributes use `|unlocalize`.
- **Captured text is hostile.** Window titles, URLs, typed text and OCR text come from the monitored PC. Templates rely on autoescape and never use `|safe` on them; the only HTML built from them is the `snippet` filter (escape first, then add `<mark>`). JS builds DOM with `createElement` / `textContent` / `setAttribute` only. URLs from captured data are shown as text, never as links.
- **Existing fixtures** (`server/conftest.py`): `company` (Este Medical, `Asia/Dhaka`, created with the two default alert rules), `other_company`, `device`, `agent`, `s3`, `agent_session`. Dashboard fixtures (`server/dashboard/tests/conftest.py`): `make_user`, `company_admin`, `super_admin`, `admin_client`, `super_client`, `world` (`pharmacy` / `sales` departments, `rahim` in Pharmacy, `karim` in Sales, `outsider` in `other_company`; each employee has `.device` and an open `.session`). Helpers (`server/dashboard/tests/helpers.py`): `login_as`, `local(day, hour, minute=0)`, `make_employee`, `add_event`, `add_summary`, `add_shot`; Task 1 adds `add_video`, `add_keys`, `add_text`, `add_alert`, `add_rule`.
- **Mobile first:** base CSS is for phones; desktop rules go in `@media (min-width: 768px)`. New CSS is appended at the end of `argus.css` under `/* Plan 4b. … */` comments and never sets a fixed pixel `width:` (Task 12 tests this). Tap targets are at least `var(--tap)` (44 px). Anything wide (the event strip) scrolls inside its own box, never the page.
- **Commits:** one per task. Each message ends with a blank line and then `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- **Never deploy from here.** Deployment commands go to the user to paste into SSH (see "Deploy notes" at the end).

## File map

| File | Responsibility |
|---|---|
| `audit/models.py` (modify), `audit/migrations/0004_plan4b_actions.py` (generated) | `VIDEO_VIEW`, `KEYSTROKES_VIEW`, `SEARCH`, `ALERT_ACK`, `ALERT_RULE_CHANGE` |
| `monitoring/search.py` (modify) | `web_query()`; `search(..., company_id=)` |
| `argus/settings.py` (modify) | `dashboard.context_processors.nav` |
| `dashboard/access.py` (modify) | `is_company_admin()`, `company_admin_only` |
| `dashboard/context_processors.py` | lazy open-alert count for the sidebar badge |
| `dashboard/forms.py` (modify) | `AlertRuleForm` |
| `dashboard/services/recordings.py` | `SPEEDS`, `Monitor`, `Switch`, `Player`, `group_by_monitor`, `build_player`, `event_track`, `segment_events`, `seek`, `seconds_between` |
| `dashboard/services/keystrokes.py` | `MAX_BLOCKS`, `WindowGroup`, `group_by_window`, `day_blocks` |
| `dashboard/services/search.py` | `LIMIT`, `SearchForm`, `parse_search`, `Result`, `run_search` |
| `dashboard/services/alerts.py` | `PAGE_SIZE`, `AlertFilters`, `parse_alert_filters`, `filter_alerts`, `acknowledge`, `recording_for`, `alert_facts` |
| `dashboard/services/alert_rules.py` | `PARAM_FIELDS`, `lines`, `params_from_form`, `initial_for`, `save_rule` |
| `dashboard/views/media.py` (modify) | `video`, `video_thumb` |
| `dashboard/views/employees.py` (modify) | `employee_or_404`, `tab_context`; Timeline day bounds; Keystrokes tab |
| `dashboard/views/recordings.py` | Recordings tab, recording-events JSON, timeline seek |
| `dashboard/views/search.py` | Search page |
| `dashboard/views/alerts.py` | alert list, bulk ack, detail, ack |
| `dashboard/views/alert_rules.py` | rules list, new, edit, toggle, delete |
| `dashboard/urls.py` (modify) | the new URLs |
| `dashboard/templatetags/argus_tags.py` (modify) | `snippet` filter |
| `dashboard/static/dashboard/player.js` (new), `argus.js`, `argus.css` (modify) | player; seek click, select-all, confirm; styles |
| `dashboard/templates/dashboard/…` | `base.html`, `app.html`, `employees/detail_base.html`, `employees/timeline.html`, `employees/screenshots.html`, `partials/overview_body.html` (modify); `employees/recordings.html`, `employees/keystrokes.html`, `search.html`, `alerts/list.html`, `alerts/detail.html`, `alerts/_ack.html`, `alerts/rules.html`, `alerts/rule_type.html`, `alerts/rule_form.html`, `partials/lightbox.html`, `partials/field.html` (new) |
| `dashboard/tests/…` | helpers, isolation suite, one module per area, mobile checks |
| `docs/superpowers/specs/2026-11-24-argus-phase1-design.md` (modify) | notes for the new screens |

URLs added by this plan (all under `/app/`, namespace `dashboard`):

| Name | Path | Notes |
|---|---|---|
| `employee_recordings` | `employees/<pk>/recordings` | `?date=`, or `?segment=<pk>&t=<s>` (day taken from the segment) |
| `employee_keystrokes` | `employees/<pk>/keystrokes` | `?date=&q=`; one `keystrokes_view` audit row per view |
| `employee_seek` | `employees/<pk>/seek` | `?at=<unix s>` → 302 to the recording covering it |
| `recording_events` | `api/v1/employees/<pk>/recording-events` | `?segment=<pk>` → JSON |
| `video_media` | `media/video/<pk>` | audited, `no-store`, 302 |
| `video_thumb` | `media/video/<pk>/thumb` | not audited, `private, max-age=240`, 404 without a thumb |
| `search` | `search` | `?q=&kind=&employee=&from=&to=`; `search` audit row |
| `alerts` | `alerts` | filters, 50 per page |
| `alerts_bulk_ack` | `alerts/ack` | POST |
| `alert_detail` | `alerts/<pk>` | already linked from alert emails |
| `alert_ack` | `alerts/<pk>/ack` | POST, HTMX-aware |
| `alert_rules` | `alerts/rules` | company admins only |
| `alert_rule_new` | `alerts/rules/new` | `?type=` |
| `alert_rule_edit` | `alerts/rules/<pk>` | |
| `alert_rule_toggle` | `alerts/rules/<pk>/toggle` | POST |
| `alert_rule_delete` | `alerts/rules/<pk>/delete` | POST |

---

### Task 1: Audit actions, test helpers, table-driven isolation suite

**Files:**
- Modify: `server/audit/models.py`
- Create (generated): `server/audit/migrations/0004_plan4b_actions.py`
- Modify: `server/dashboard/tests/helpers.py`
- Modify: `server/dashboard/tests/test_isolation.py`
- Test: `server/audit/tests/test_actions.py`

- [ ] **Step 1: Write the failing test** (`audit/tests/test_actions.py`)

```python
from audit.models import AuditLog

NEW_ACTIONS = {
    "video_view": "Viewed a recording",
    "keystrokes_view": "Viewed keystrokes",
    "search": "Searched captured text",
    "alert_ack": "Acknowledged an alert",
    "alert_rule_change": "Changed an alert rule",
}


def test_plan_4b_actions_exist_with_labels():
    choices = dict(AuditLog.Action.choices)
    for value, label in NEW_ACTIONS.items():
        assert choices[value] == label


def test_action_values_fit_the_column():
    limit = AuditLog._meta.get_field("action").max_length
    assert all(len(value) <= limit for value in AuditLog.Action.values)
```

- [ ] **Step 2: Run it and check it fails**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q audit/tests/test_actions.py`
Expected: FAIL with `KeyError: 'video_view'`.

- [ ] **Step 3: Add the actions**

In `server/audit/models.py`, replace the `Action` class with:

```python
    class Action(models.TextChoices):
        LOGIN = "login", _("Signed in")
        PASSWORD_OK = "password_ok", _("Password accepted; second factor pending")
        LOGOUT = "logout", _("Signed out")
        OTP_SETUP = "otp_setup", _("Set up two-factor authentication")
        OTP_VERIFY_FAILED = "otp_verify_failed", _("Two-factor code rejected")
        SCREENSHOT_VIEW = "screenshot_view", _("Viewed a screenshot")
        SCREENSHOTS_VIEW_DAY = "screenshots_view_day", _("Viewed a day of screenshots")
        COMPANY_SWITCH = "company_switch", _("Switched company")
        VIDEO_VIEW = "video_view", _("Viewed a recording")
        KEYSTROKES_VIEW = "keystrokes_view", _("Viewed keystrokes")
        SEARCH = "search", _("Searched captured text")
        ALERT_ACK = "alert_ack", _("Acknowledged an alert")
        ALERT_RULE_CHANGE = "alert_rule_change", _("Changed an alert rule")
```

- [ ] **Step 4: Generate the migration**

Run: `docker compose -f docker-compose.dev.yml run --rm web python manage.py makemigrations audit --name plan4b_actions`
Expected: `audit/migrations/0004_plan4b_actions.py` with one `AlterField` on `auditlog.action` whose choices list ends with `('alert_rule_change', 'Changed an alert rule')`. Open the file and check it depends on `('audit', '0003_password_ok_action')` and contains nothing else.

- [ ] **Step 5: Add the test helpers**

In `server/dashboard/tests/helpers.py`, replace the import block at the top with:

```python
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone
from django_otp import DEVICE_ID_SESSION_KEY
from django_otp.plugins.otp_totp.models import TOTPDevice

from alerts.models import Alert, AlertRule, Severity
from analytics.models import DailySummary
from capture.models import Screenshot, VideoSegment
from dashboard.services.twofactor import otp_required
from devices.models import Device
from monitoring.models import ActivityEvent, Employee, KeystrokeBlock, ScreenText, Session, WindowsAccount
```

and append these functions at the end of the file:

```python
def add_video(employee, start, end=None, monitor=0, thumb_key=""):
    """A 5-minute VideoSegment (unless `end` is given) in the employee's open session."""
    return VideoSegment.objects.create(
        company=employee.company, session=employee.session, employee=employee, start=start,
        end=end or start + timedelta(minutes=5), monitor=monitor,
        object_key=f"{employee.company_id}/video/{uuid.uuid4().hex}.mp4", size=1000, sha256="0" * 64,
        thumb_key=thumb_key,
    )


def add_keys(employee, start, text, end=None, app="chrome.exe", title="", url=""):
    return KeystrokeBlock.objects.create(
        company=employee.company, session=employee.session, employee=employee, event_id=uuid.uuid4(),
        start=start, end=end or start, app=app, title=title, url=url, text=text,
    )


def add_text(employee, captured_at, text):
    return ScreenText.objects.create(
        company=employee.company, session=employee.session, employee=employee, event_id=uuid.uuid4(),
        captured_at=captured_at, source=ScreenText.Source.SCREENSHOT, text=text,
    )


def add_alert(employee=None, company=None, type=AlertRule.Type.TAMPER, severity=Severity.HIGH, **fields):
    """An Alert for `employee` (in their open session), or an unmapped one for `company`."""
    fields.setdefault("session", employee.session if employee is not None else None)
    return Alert.objects.create(
        company=company or employee.company, employee=employee, type=type, severity=severity,
        dedupe_key=f"test:{uuid.uuid4().hex}", **fields,
    )


def add_rule(company, type=AlertRule.Type.KEYWORD_KEYS, name="Salary talk", **fields):
    keyword_types = (AlertRule.Type.KEYWORD_KEYS, AlertRule.Type.KEYWORD_SCREEN)
    fields.setdefault("params", {"keywords": ["salary"]} if type in keyword_types else {})
    return AlertRule.objects.create(company=company, name=name, type=type, **fields)
```

- [ ] **Step 6: Make the isolation suite table-driven**

Later tasks add URLs that need a query string, a POST, or a company-admin role. Replace the top of `server/dashboard/tests/test_isolation.py`, from the first line down to (and including) `test_anonymous_is_sent_to_sign_in`, with the block below. Keep the four media tests after it (`test_media_open_form_is_scoped_too` to the end of the file) unchanged.

```python
import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts.models import Role
from dashboard.scoping import SESSION_COMPANY_KEY
from dashboard.tests.helpers import add_shot, login_as

pytestmark = pytest.mark.django_db


def employee_url(name):
    """build(employee) for a URL whose only argument is the employee's pk."""
    return lambda employee: reverse(name, args=[employee.pk])


def screenshot_url(employee):
    return reverse("dashboard:screenshot_media", args=[add_shot(employee, timezone.now()).pk])


# URLs about one employee's data: name -> (HTTP method, build(employee) -> URL, status for a viewer in scope).
# build() creates fresh rows on every call, so a test may call it more than once.
OBJECT_URLS = {
    "dashboard:employee_timeline": ("get", employee_url("dashboard:employee_timeline"), 200),
    "dashboard:employee_activity": ("get", employee_url("dashboard:employee_activity"), 200),
    "dashboard:employee_screenshots": ("get", employee_url("dashboard:employee_screenshots"), 200),
    "dashboard:screenshot_media": ("get", screenshot_url, 302),
}
# Pages listing many employees (each shows employee names).
LIST_URLS = ["dashboard:overview", "dashboard:overview_partial", "dashboard:employees"]
# Sign-in, 2FA and company switching are covered by test_auth, test_twofactor and test_tenant.
ACCOUNT_URLS = {
    "dashboard:login", "dashboard:logout", "dashboard:otp_setup", "dashboard:otp_verify", "dashboard:switch_company",
}
# URLs with their own scoping tests at the end of this file.
SPECIAL_URLS = set()


def all_suite_urls():
    return set(OBJECT_URLS) | set(LIST_URLS) | ACCOUNT_URLS | SPECIAL_URLS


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
    session = super_client.session
    session[SESSION_COMPANY_KEY] = world.company.pk
    session.save()
    assert hit(super_client, name, world.outsider).status_code == 404
    session[SESSION_COMPANY_KEY] = other_company.pk
    session.save()
    assert hit(super_client, name, world.outsider).status_code == ok_status(name)


@pytest.mark.parametrize("name", LIST_URLS)
def test_list_pages_show_only_scoped_employees(admin_client, make_user, world, company, name):
    admin_html = admin_client.get(reverse(name)).content.decode()
    assert "Rahim" in admin_html and "Karim" in admin_html and "Outsider" not in admin_html
    manager_html = manager_client(make_user, world, company).get(reverse(name)).content.decode()
    assert "Rahim" in manager_html and "Karim" not in manager_html and "Outsider" not in manager_html


@pytest.mark.parametrize("name", list(OBJECT_URLS) + LIST_URLS + ["dashboard:switch_company"])
def test_anonymous_is_sent_to_sign_in(client, world, name):
    r = hit(client, name, world.rahim) if name in OBJECT_URLS else client.get(reverse(name))
    assert r.status_code == 302 and r.url.startswith("/app/login?next=")
```

The parametrisations and test names are the same as before, so the suite has the same 29 tests.

- [ ] **Step 7: Run the new and changed tests**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q audit/tests/test_actions.py dashboard/tests/test_isolation.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: 31 passed (2 + 29).

- [ ] **Step 8: Run the full suite.** Expected: 493 passed, no missing migrations, `System check identified no issues`.

- [ ] **Step 9: Commit**

```bash
git add server/audit server/dashboard/tests/helpers.py server/dashboard/tests/test_isolation.py
git commit -m "feat(audit): actions for recordings, keystrokes, search and alerts; table-driven isolation suite

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Search: one company at a time, shared web query

`monitoring.search.search()` scopes with `scope_for_user()`, which returns **every** company for a super admin. The dashboard always works inside `request.company`, so `search()` gains a `company_id` filter. The Keystrokes tab (Task 8) needs the same query syntax, so the `SearchQuery` construction moves into `web_query()`.

**Files:**
- Modify: `server/monitoring/search.py`
- Test: `server/monitoring/tests/test_search.py`

- [ ] **Step 1: Write the failing tests**

In `server/monitoring/tests/test_search.py`, replace the import block with:

```python
import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from accounts.models import Role, User
from capture.models import Screenshot
from companies.models import Department
from devices.models import Device
from monitoring.models import Employee, KeystrokeBlock, ScreenText, Session, WindowsAccount
from monitoring.search import search, web_query
```

and append:

```python
def test_company_filter_keeps_a_super_admin_in_one_company(agent_session, other_company):
    root = User.objects.create_user("root@nexity.test", "pw-1234567!", role=Role.SUPER_ADMIN)
    device = Device.objects.create(company=other_company, hostname="X-PC", os_version="Windows 11", agent_version="0.1.0")
    account = WindowsAccount.objects.create(company=other_company, sid="S-1-5-21-9-9-9-1001", username="x")
    other = Session.objects.create(
        company=other_company, device=device, windows_account=account, client_session_id=uuid.uuid4(),
        started_at=timezone.now(),
    )
    add_text(agent_session, "salary sheet")
    add_text(other, "salary sheet")
    assert len(search(root, "salary")) == 2
    assert [h.session_id for h in search(root, "salary", company_id=agent_session.company_id)] == [agent_session.pk]


def test_web_query_uses_websearch_syntax(agent_session):
    add_keys(agent_session, "salary sheet for march")
    add_keys(agent_session, "salary of april")
    rows = KeystrokeBlock.objects.filter(tsv=web_query("salary -april"))
    assert [row.text for row in rows] == ["salary sheet for march"]
```

- [ ] **Step 2: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q monitoring/tests/test_search.py`
Expected: FAIL with `ImportError: cannot import name 'web_query'`.

- [ ] **Step 3: Implement**

Replace `server/monitoring/search.py` from `def _headline(query):` to the end of the file with:

```python
def web_query(q):
    """`q` in web-search syntax (words ANDed, "quoted phrase", -exclude, or) on the 'simple' config,
    the same config as the stored tsv columns."""
    return SearchQuery(q, search_type="websearch", config="simple")


def _headline(query):
    return SearchHeadline(
        "text", query, config="simple", start_sel="«", stop_sel="»", max_words=25, min_words=8, max_fragments=2
    )


def _filtered(qs, time_field, company_id, employee_id, start, end):
    if company_id is not None:
        qs = qs.filter(company_id=company_id)
    if employee_id is not None:
        qs = qs.filter(employee_id=employee_id)
    if start is not None:
        qs = qs.filter(**{f"{time_field}__gte": start})
    if end is not None:
        qs = qs.filter(**{f"{time_field}__lt": end})
    return qs


def search(user, q, *, kinds=KINDS, company_id=None, employee_id=None, start=None, end=None, limit=50):
    """Full-text search over OCR screen text and keystrokes visible to `user`, newest first.

    `q` uses web-search syntax (see web_query). `start` is inclusive and `end` exclusive.
    `company_id` limits the results to one company. The dashboard always passes it, because a super
    admin's scope is every company.
    """
    q = (q or "").strip()
    if not q:
        return []
    limit = max(1, min(int(limit), MAX_RESULTS))
    query = web_query(q)
    hits = []

    if "screen" in kinds:
        qs = _filtered(
            scope_for_user(ScreenText.objects.defer("tsv"), user), "captured_at", company_id, employee_id, start, end
        )
        for row in qs.filter(tsv=query).annotate(snippet=_headline(query)).order_by("-captured_at", "-pk")[:limit]:
            hits.append(SearchHit("screen", row.pk, row.employee_id, row.session_id, row.captured_at, row.snippet))

    if "keys" in kinds:
        qs = _filtered(
            scope_for_user(KeystrokeBlock.objects.defer("tsv"), user), "start", company_id, employee_id, start, end
        )
        for row in qs.filter(tsv=query).annotate(snippet=_headline(query)).order_by("-start", "-pk")[:limit]:
            hits.append(
                SearchHit("keys", row.pk, row.employee_id, row.session_id, row.start, row.snippet, row.app, row.title)
            )

    hits.sort(key=lambda h: (h.at, h.pk), reverse=True)
    hits = hits[:limit]
    for hit in hits:
        hit.screenshot_id = nearest_screenshot(hit.session_id, hit.at)
        hit.video_segment_id, hit.video_offset_s = video_at(hit.session_id, hit.at)
    return hits
```

- [ ] **Step 4: Run the file.** Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q monitoring/tests/test_search.py`. Expected: every test passes, including the existing ones (the signature change is keyword-only and backward compatible).

- [ ] **Step 5: Run the full suite.** Expected: 495 passed.

- [ ] **Step 6: Commit**

```bash
git add server/monitoring/search.py server/monitoring/tests/test_search.py
git commit -m "feat(search): company_id filter so super admins search one company; shared web_query()

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---
### Task 3: Audited video redirect and video thumbnails

`<video src>` points at `/app/media/video/<pk>`. That view does the scoped lookup, writes a `video_view` audit row, and redirects to a 300 s presigned URL with `no-store`, so every new playback comes back and is logged. Browsers can hit a media URL two or three times while starting one playback (Safari probes with `Range: bytes=0-1` first), so a repeat by the same user for the same segment within 60 s redirects without a second row.

**Files:**
- Modify: `server/dashboard/views/media.py`
- Modify: `server/dashboard/urls.py`
- Modify: `server/dashboard/tests/test_isolation.py`
- Test: `server/dashboard/tests/test_video_media.py`

- [ ] **Step 1: Write the failing tests** (`dashboard/tests/test_video_media.py`)

```python
from datetime import date, timedelta

import pytest
from django.utils import timezone

from accounts.models import Role
from audit.models import AuditLog
from dashboard.tests.helpers import add_video, local, login_as

pytestmark = pytest.mark.django_db
PAST = date(2026, 11, 20)


@pytest.fixture
def presign(monkeypatch):
    calls = []

    def fake(key, ttl=300):
        calls.append((key, ttl))
        return "https://s3.test/signed?v=1"

    monkeypatch.setattr("capture.storage.presign_get", fake)
    return calls


def test_video_redirect_audits_and_is_never_stored(admin_client, company_admin, world, presign):
    seg = add_video(world.rahim, local(PAST, 9), monitor=1)
    r = admin_client.get(f"/app/media/video/{seg.pk}")
    assert r.status_code == 302 and r["Location"] == "https://s3.test/signed?v=1"
    assert r["Cache-Control"] == "no-store"
    assert presign == [(seg.object_key, 300)]
    row = AuditLog.objects.get(action=AuditLog.Action.VIDEO_VIEW)
    assert row.user == company_admin and row.company == world.company
    assert row.target == f"video:{seg.pk}" and row.extra == {"employee": world.rahim.pk, "monitor": 1}


def test_repeat_requests_within_a_minute_write_one_row(admin_client, world, presign):
    seg = add_video(world.rahim, local(PAST, 9))
    for _ in range(3):
        assert admin_client.get(f"/app/media/video/{seg.pk}").status_code == 302
    assert AuditLog.objects.filter(action=AuditLog.Action.VIDEO_VIEW).count() == 1
    assert len(presign) == 3


def test_a_later_playback_is_audited_again(admin_client, world, presign):
    seg = add_video(world.rahim, local(PAST, 9))
    admin_client.get(f"/app/media/video/{seg.pk}")
    AuditLog.objects.update(at=timezone.now() - timedelta(seconds=61))
    admin_client.get(f"/app/media/video/{seg.pk}")
    assert AuditLog.objects.filter(action=AuditLog.Action.VIDEO_VIEW).count() == 2


@pytest.mark.parametrize("suffix", ["", "/thumb"])
def test_foreign_video_is_404_and_not_audited(admin_client, world, presign, suffix):
    seg = add_video(world.outsider, local(PAST, 9), thumb_key="t/seg.thumb.jpg")
    assert admin_client.get(f"/app/media/video/{seg.pk}{suffix}").status_code == 404
    assert presign == []
    assert not AuditLog.objects.exists()


@pytest.mark.parametrize("suffix", ["", "/thumb"])
def test_manager_cannot_open_other_departments_video(client, make_user, world, company, presign, suffix):
    login_as(client, make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy]))
    other = add_video(world.karim, local(PAST, 9), thumb_key="t/k.thumb.jpg")
    own = add_video(world.rahim, local(PAST, 9), thumb_key="t/r.thumb.jpg")
    assert client.get(f"/app/media/video/{other.pk}{suffix}").status_code == 404
    assert client.get(f"/app/media/video/{own.pk}{suffix}").status_code == 302


def test_thumb_redirects_without_auditing_and_may_be_cached_briefly(admin_client, world, presign):
    seg = add_video(world.rahim, local(PAST, 9), thumb_key="v/seg.thumb.jpg")
    r = admin_client.get(f"/app/media/video/{seg.pk}/thumb")
    assert r.status_code == 302 and presign == [("v/seg.thumb.jpg", 300)]
    assert r["Cache-Control"] == "private, max-age=240"
    assert not AuditLog.objects.exists()


def test_missing_thumb_is_404(admin_client, world, presign):
    seg = add_video(world.rahim, local(PAST, 9))
    assert admin_client.get(f"/app/media/video/{seg.pk}/thumb").status_code == 404
    assert presign == []


def test_video_media_is_get_only(admin_client, world, presign):
    seg = add_video(world.rahim, local(PAST, 9))
    assert admin_client.post(f"/app/media/video/{seg.pk}").status_code == 405
    assert not AuditLog.objects.exists()
```

- [ ] **Step 2: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_video_media.py`
Expected: FAIL (every request 404s: the URLs do not exist yet).

- [ ] **Step 3: Implement the views**

Replace `server/dashboard/views/media.py` with:

```python
from datetime import timedelta

from django.http import Http404, HttpResponseRedirect
from django.utils import timezone
from django.views.decorators.http import require_GET

from audit.log import audit
from audit.models import AuditLog
from capture import storage
from capture.models import Screenshot, VideoSegment
from dashboard.scoping import get_scoped_or_404

PRESIGN_TTL = 300
# Shorter than the URL's lifetime, so a cached redirect never points at an expired signature.
BROWSER_CACHE_SECONDS = 240
# One playback can request the video URL more than once (a range probe, then the data). One audit row per
# viewer and segment per minute is enough to answer "who watched this, and when".
VIDEO_AUDIT_WINDOW = timedelta(seconds=60)


def _presigned(key, cache_control):
    response = HttpResponseRedirect(storage.presign_get(key, ttl=PRESIGN_TTL))
    response["Cache-Control"] = cache_control
    return response


@require_GET
def screenshot(request, pk):
    """Scoped lookup, then a 302 to a 5-minute presigned URL. The bucket itself stays private.

    - `?open=1` (the full-size lightbox): the full image, a SCREENSHOT_VIEW audit row, and `no-store`,
      so every open comes back here and is logged.
    - `?size=thumb` (the gallery grid): the 320 px thumbnail, or the full image until one exists.
    - no parameters: the full image.
    The last two write no audit row (the Screenshots tab audits the whole day once) and may be cached briefly.
    """
    shot = get_scoped_or_404(Screenshot.objects.all(), request, pk=pk)
    if request.GET.get("open") == "1":
        audit(request, AuditLog.Action.SCREENSHOT_VIEW, target=f"screenshot:{shot.pk}", employee=shot.employee_id)
        return _presigned(shot.object_key, "no-store")
    key = (shot.thumb_key or shot.object_key) if request.GET.get("size") == "thumb" else shot.object_key
    return _presigned(key, f"private, max-age={BROWSER_CACHE_SECONDS}")


@require_GET
def video(request, pk):
    """The MP4 for the player: scoped lookup, a VIDEO_VIEW audit row, then a 302 to a 5-minute presigned URL.

    `no-store`, so every new playback comes back here. A repeat within VIDEO_AUDIT_WINDOW by the same
    viewer is redirected without a second row.
    """
    seg = get_scoped_or_404(VideoSegment.objects.all(), request, pk=pk)
    target = f"video:{seg.pk}"
    recent = AuditLog.objects.filter(
        user=request.user,
        action=AuditLog.Action.VIDEO_VIEW,
        target=target,
        at__gte=timezone.now() - VIDEO_AUDIT_WINDOW,
    )
    if not recent.exists():
        audit(request, AuditLog.Action.VIDEO_VIEW, target=target, employee=seg.employee_id, monitor=seg.monitor)
    return _presigned(seg.object_key, "no-store")


@require_GET
def video_thumb(request, pk):
    """The segment's first-frame JPEG (made by capture.tasks.make_video_thumb). Not audited: it shows a
    single frame, like a gallery thumbnail. 404 until the thumbnail exists; the page shows a placeholder."""
    seg = get_scoped_or_404(VideoSegment.objects.all(), request, pk=pk)
    if not seg.thumb_key:
        raise Http404
    return _presigned(seg.thumb_key, f"private, max-age={BROWSER_CACHE_SECONDS}")
```

- [ ] **Step 4: Add the URLs**

In `server/dashboard/urls.py`, add these two lines after the `screenshot_media` line:

```python
    path("media/video/<int:pk>", media.video, name="video_media"),
    path("media/video/<int:pk>/thumb", media.video_thumb, name="video_thumb"),
```

- [ ] **Step 5: Add them to the isolation suite**

In `server/dashboard/tests/test_isolation.py`, change the helpers import to:

```python
from dashboard.tests.helpers import add_shot, add_video, login_as
```

add these builders below `screenshot_url`:

```python
def video_url(employee):
    return reverse("dashboard:video_media", args=[add_video(employee, timezone.now()).pk])


def video_thumb_url(employee):
    return reverse("dashboard:video_thumb", args=[add_video(employee, timezone.now(), thumb_key="t/seg.thumb.jpg").pk])
```

and add two entries at the end of `OBJECT_URLS`:

```python
    "dashboard:video_media": ("get", video_url, 302),
    "dashboard:video_thumb": ("get", video_thumb_url, 302),
```

- [ ] **Step 6: Run the tests**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_video_media.py dashboard/tests/test_isolation.py dashboard/tests/test_screenshots.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: 62 passed (10 video + 37 isolation + 15 screenshots, which still pass after the `_presigned` refactor).

- [ ] **Step 7: Run the full suite.** Expected: 513 passed.

- [ ] **Step 8: Commit**

```bash
git add server/dashboard
git commit -m "feat(dashboard): audited no-store video redirect and cacheable video thumbnails

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: Recordings services

Pure functions for the Recordings tab, plus two small query helpers. No views yet.

- A day's segments are those that **start** in the company-local day (5-minute segments, so at most the last few minutes of a segment spill past midnight).
- `build_player()` picks the wanted segment or the first segment of the lowest monitor; prev and next stay on the same monitor; `t` is clamped to the segment.
- The monitor switch targets the segment on each other monitor that covers the current segment's start, else the nearest one.
- `event_track()` clips each event to the segment and gives offsets in seconds. All arithmetic is in UTC (see `build_timeline` in 4a: subtracting datetimes that share a zone is wall-clock).
- `seek()` finds the recording at an instant: the Windows session of the employee's activity event at that moment, then `capture.queries.video_at()`; with no event (a gap in activity) it falls back to the employee's own segment covering the instant.

**Files:**
- Create: `server/dashboard/services/recordings.py`
- Test: `server/dashboard/tests/test_recordings_service.py`

- [ ] **Step 1: Write the failing tests** (`dashboard/tests/test_recordings_service.py`)

```python
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from analytics.models import ProductivityRule
from capture.models import VideoSegment
from dashboard.services.recordings import build_player, event_track, group_by_monitor, seek, segment_events
from dashboard.tests.helpers import add_event, add_video, local
from monitoring.models import ActivityEvent

DHAKA = ZoneInfo("Asia/Dhaka")
PAST = date(2026, 11, 20)


def at(hour, minute=0, second=0):
    return datetime(2026, 11, 20, hour, minute, second, tzinfo=DHAKA)


def seg(pk, start, monitor=0, minutes=5):
    return SimpleNamespace(pk=pk, start=start, end=start + timedelta(minutes=minutes), monitor=monitor)


def ev(start, end, app="excel.exe", title="", domain="", idle=False):
    return SimpleNamespace(start=start, end=end, app=app, title=title, domain=domain, idle=idle)


def neutral(app, domain):
    return "neutral"


def test_segments_are_grouped_by_monitor_in_time_order():
    monitors = group_by_monitor([seg(1, at(9, 5)), seg(2, at(9, 0), monitor=1), seg(3, at(9, 0))])
    assert [(m.number, m.label, [s.pk for s in m.segments]) for m in monitors] == [(0, 1, [3, 1]), (1, 2, [2])]


def test_player_defaults_to_the_first_segment_of_the_lowest_monitor():
    player = build_player([seg(1, at(9, 5)), seg(2, at(9, 0), monitor=1), seg(3, at(9, 0))])
    assert player.current.pk == 3 and player.monitor.number == 0
    assert player.prev is None and player.next.pk == 1 and player.t == 0.0
    assert player.duration_s == 300.0


def test_player_opens_the_wanted_segment_with_neighbours_on_the_same_monitor():
    segments = [seg(1, at(9, 0)), seg(2, at(9, 5)), seg(3, at(9, 10)), seg(4, at(9, 5), monitor=1)]
    player = build_player(segments, wanted_pk=2, t=42.5)
    assert (player.current.pk, player.prev.pk, player.next.pk, player.t) == (2, 1, 3, 42.5)


@pytest.mark.parametrize("t,expected", [(-5, 0.0), (999, 300.0), (None, 0.0)])
def test_start_time_is_clamped_to_the_segment(t, expected):
    assert build_player([seg(1, at(9, 0))], wanted_pk=1, t=t).t == expected


def test_start_time_is_ignored_when_the_wanted_segment_is_not_in_the_day():
    assert build_player([seg(1, at(9, 0))], wanted_pk=99, t=60).t == 0.0


def test_monitor_switch_targets_the_segment_covering_the_same_moment():
    segments = [seg(1, at(9, 0)), seg(2, at(9, 5)), seg(3, at(9, 2), monitor=1), seg(4, at(9, 7), monitor=1)]
    player = build_player(segments, wanted_pk=2)
    assert [(s.monitor.number, s.segment.pk, s.current) for s in player.switches] == [(0, 2, True), (1, 3, False)]


def test_monitor_switch_falls_back_to_the_nearest_segment():
    player = build_player([seg(1, at(9, 0)), seg(2, at(12, 0), monitor=1), seg(3, at(10, 0), monitor=1)], wanted_pk=1)
    assert player.switches[1].segment.pk == 3


def test_no_segments_means_no_player():
    assert build_player([]) is None


def test_event_track_clips_to_the_segment_and_gives_offsets():
    track = event_track(
        seg(1, at(9, 0)),
        [
            ev(at(8, 58), at(9, 1), app="chrome.exe", title="Inbox", domain="mail.google.com"),
            ev(at(9, 2), at(9, 2, 30), idle=True),
            ev(at(9, 4), at(9, 9)),
        ],
        neutral,
    )
    assert track == [
        {"offset_s": 0.0, "duration_s": 60.0, "app": "chrome.exe", "title": "Inbox", "domain": "mail.google.com",
         "idle": False, "category": "neutral"},
        {"offset_s": 120.0, "duration_s": 30.0, "app": "excel.exe", "title": "", "domain": "", "idle": True,
         "category": "idle"},
        {"offset_s": 240.0, "duration_s": 60.0, "app": "excel.exe", "title": "", "domain": "", "idle": False,
         "category": "neutral"},
    ]


def test_event_track_skips_events_that_only_touch_the_segment():
    assert event_track(seg(1, at(9, 0)), [ev(at(8, 50), at(9, 0)), ev(at(9, 5), at(9, 6))], neutral) == []


def test_event_track_mixes_time_zones_safely():
    utc_segment = SimpleNamespace(pk=1, start=at(9, 0).astimezone(UTC), end=at(9, 5).astimezone(UTC), monitor=0)
    assert event_track(utc_segment, [ev(at(9, 1), at(9, 2))], neutral)[0]["offset_s"] == 60.0


@pytest.mark.django_db
def test_segment_events_uses_the_department_rules(world, company):
    ProductivityRule.objects.create(
        company=company, department=world.pharmacy, match_type="app", pattern="excel.exe", category="productive"
    )
    video = add_video(world.rahim, local(PAST, 9))
    add_event(world.rahim, local(PAST, 9, 1), local(PAST, 9, 3), app="excel.exe")
    add_event(world.karim, local(PAST, 9, 1), local(PAST, 9, 3), app="excel.exe")
    track = segment_events(world.rahim, video, ActivityEvent.objects.all())
    assert [(e["offset_s"], e["duration_s"], e["category"]) for e in track] == [(60.0, 120.0, "productive")]


@pytest.mark.django_db
def test_seek_uses_the_session_of_the_event_at_that_moment(world):
    first = add_video(world.rahim, local(PAST, 9))
    add_video(world.rahim, local(PAST, 9), monitor=1)
    add_event(world.rahim, local(PAST, 9), local(PAST, 9, 10))
    events = ActivityEvent.objects.filter(employee=world.rahim)
    segments = VideoSegment.objects.filter(employee=world.rahim)
    assert seek(events, segments, local(PAST, 9, 2)) == (first.pk, 120.0)


@pytest.mark.django_db
def test_seek_falls_back_to_the_employees_segment_in_an_activity_gap(world):
    video = add_video(world.rahim, local(PAST, 9), monitor=1)
    events = ActivityEvent.objects.filter(employee=world.rahim)
    segments = VideoSegment.objects.filter(employee=world.rahim)
    assert seek(events, segments, local(PAST, 9) + timedelta(seconds=30)) == (video.pk, 30.0)


@pytest.mark.django_db
def test_seek_without_a_recording_is_none(world):
    add_event(world.rahim, local(PAST, 9), local(PAST, 9, 10))
    events = ActivityEvent.objects.filter(employee=world.rahim)
    segments = VideoSegment.objects.filter(employee=world.rahim)
    assert seek(events, segments, local(PAST, 9, 5)) == (None, None)
```

- [ ] **Step 2: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_recordings_service.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'dashboard.services.recordings'`.

- [ ] **Step 3: Implement** (`dashboard/services/recordings.py`)

```python
"""Recordings tab: the day's video segments per monitor, where the player is, and the event track under it."""
from dataclasses import dataclass
from datetime import UTC, timedelta

from analytics.classify import Classifier
from capture.queries import video_at
from dashboard.services.timeline import IDLE
from monitoring.activity import overlapping

SPEEDS = (1, 2, 4, 8, 16)


def seconds_between(a, b):
    """Real seconds from a to b, whatever their time zones."""
    return (b.astimezone(UTC) - a.astimezone(UTC)).total_seconds()


@dataclass(frozen=True)
class Monitor:
    number: int  # as stored: 0 is the primary screen
    segments: list

    @property
    def label(self):
        return self.number + 1


@dataclass(frozen=True)
class Switch:
    """One button of the monitor switch: the segment to open on that monitor, and whether it is playing."""

    monitor: Monitor
    segment: object
    current: bool


@dataclass(frozen=True)
class Player:
    monitors: list
    monitor: Monitor
    current: object
    prev: object
    next: object
    switches: list
    t: float  # start position, seconds from the segment start

    @property
    def duration_s(self):
        return seconds_between(self.current.start, self.current.end)


def group_by_monitor(segments):
    """[Monitor] in monitor order, each with its segments in start order."""
    by_number = {}
    for segment in sorted(segments, key=lambda s: (s.monitor, s.start, s.pk)):
        by_number.setdefault(segment.monitor, []).append(segment)
    return [Monitor(number, items) for number, items in by_number.items()]


def _switch_target(monitor, moment):
    covering = [s for s in monitor.segments if s.start <= moment < s.end]
    if covering:
        return covering[0]
    return min(monitor.segments, key=lambda s: abs(seconds_between(s.start, moment)))


def build_player(segments, wanted_pk=None, t=0.0):
    """Where the player is, or None when there is nothing to play.

    Plays the wanted segment if it is in `segments`, else the first segment of the lowest monitor. `t` applies
    only to the wanted segment and is clamped to its length. Prev and next stay on the same monitor.
    """
    monitors = group_by_monitor(segments)
    if not monitors:
        return None
    chosen = next(((m, s) for m in monitors for s in m.segments if s.pk == wanted_pk), None)
    monitor, current = chosen or (monitors[0], monitors[0].segments[0])
    index = monitor.segments.index(current)
    duration = seconds_between(current.start, current.end)
    start_at = min(max(float(t or 0), 0.0), duration) if chosen else 0.0
    switches = [
        Switch(m, current if m is monitor else _switch_target(m, current.start), m is monitor) for m in monitors
    ]
    return Player(
        monitors=monitors,
        monitor=monitor,
        current=current,
        prev=monitor.segments[index - 1] if index > 0 else None,
        next=monitor.segments[index + 1] if index + 1 < len(monitor.segments) else None,
        switches=switches,
        t=start_at,
    )


def event_track(segment, events, classify):
    """Events overlapping the segment, clipped to it, as offsets in seconds from its start. In time order.

    `classify(app, domain)` gives the category of non-idle events.
    """
    seg_start, seg_end = segment.start.astimezone(UTC), segment.end.astimezone(UTC)
    track = []
    for e in events:
        s, f = max(e.start.astimezone(UTC), seg_start), min(e.end.astimezone(UTC), seg_end)
        if f <= s:
            continue
        track.append(
            {
                "offset_s": round((s - seg_start).total_seconds(), 1),
                "duration_s": round((f - s).total_seconds(), 1),
                "app": e.app,
                "title": e.title,
                "domain": e.domain,
                "idle": e.idle,
                "category": IDLE if e.idle else classify(e.app, e.domain),
            }
        )
    track.sort(key=lambda item: item["offset_s"])
    return track


def segment_events(employee, segment, events):
    """The event track for one of the employee's segments. `events` must already be scoped."""
    rows = (
        overlapping(events.filter(employee=employee), segment.start, segment.end)
        .order_by("start")
        .only("start", "end", "app", "title", "domain", "idle")
    )
    return event_track(segment, rows, Classifier(employee.company_id, employee.department_id).classify)


def seek(events, segments, at):
    """(segment pk, offset seconds) of the recording at the instant `at`, or (None, None).

    The Windows session comes from the employee's activity event at that moment, and video_at() picks that
    session's lowest monitor. With no event at `at` (a gap in activity), the employee's own segment covering
    `at` is used. Both querysets must already be scoped and filtered to the employee.
    """
    event = overlapping(events, at, at + timedelta(seconds=1)).order_by("-start").only("session_id").first()
    if event is not None:
        pk, offset = video_at(event.session_id, at)
        if pk is not None:
            return pk, offset
    segment = segments.filter(start__lte=at, end__gte=at).order_by("monitor", "start").only("pk", "start").first()
    if segment is None:
        return None, None
    return segment.pk, seconds_between(segment.start, at)
```

- [ ] **Step 4: Run the file.** Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_recordings_service.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`. Expected: 17 passed.

- [ ] **Step 5: Run the full suite.** Expected: 530 passed.

- [ ] **Step 6: Commit**

```bash
git add server/dashboard/services/recordings.py server/dashboard/tests/test_recordings_service.py
git commit -m "feat(dashboard): recordings services: monitors, player position, event track, seek

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---
### Task 5: Recordings tab and the event-track JSON

`/app/employees/<id>/recordings?date=` lists the day's segments by monitor and plays one. `?segment=<pk>&t=<s>` (from search, the timeline and alerts) opens that segment at `t` and shows the segment's own day, so those links need no date. `/app/api/v1/employees/<id>/recording-events?segment=<pk>` returns the event track. The JavaScript that drives the player comes in Task 6; this task renders a working native `<video controls>` without it.

**Files:**
- Modify: `server/dashboard/views/employees.py`
- Create: `server/dashboard/views/recordings.py`
- Modify: `server/dashboard/urls.py`
- Create: `server/dashboard/templates/dashboard/employees/recordings.html`
- Modify: `server/dashboard/templates/dashboard/employees/detail_base.html`
- Modify: `server/dashboard/static/dashboard/argus.css`
- Modify: `server/dashboard/tests/test_isolation.py`
- Test: `server/dashboard/tests/test_recordings_tab.py`, `server/dashboard/tests/test_recording_events.py`

- [ ] **Step 1: Write the failing tab tests** (`dashboard/tests/test_recordings_tab.py`)

```python
from datetime import date

import pytest

from dashboard.tests.helpers import add_video, local

pytestmark = pytest.mark.django_db
PAST = date(2026, 11, 20)


def url(employee, query=""):
    return f"/app/employees/{employee.pk}/recordings{query}"


def test_recordings_tab_lists_the_days_segments_and_plays_the_first(admin_client, world):
    first = add_video(world.rahim, local(PAST, 9), thumb_key="v/a.thumb.jpg")
    second = add_video(world.rahim, local(PAST, 9, 5))
    add_video(world.rahim, local(date(2026, 11, 19), 9))
    r = admin_client.get(url(world.rahim, "?date=2026-11-20"))
    assert r.status_code == 200
    player = r.context["player"]
    assert player.current.pk == first.pk and player.next.pk == second.pk
    assert [s.pk for s in player.monitors[0].segments] == [first.pk, second.pk]
    html = r.content.decode()
    assert f'src="/app/media/video/{first.pk}"' in html
    assert f'poster="/app/media/video/{first.pk}/thumb"' in html
    assert f'src="/app/media/video/{first.pk}/thumb" loading="lazy"' in html
    assert 'class="thumb-placeholder"' in html  # the second segment has no thumbnail yet
    assert f'data-next-url="/app/employees/{world.rahim.pk}/recordings?segment={second.pk}"' in html
    assert f'data-events-url="/app/api/v1/employees/{world.rahim.pk}/recording-events?segment={first.pk}"' in html
    assert "09:00–09:05" in html
    assert f'href="/app/employees/{world.rahim.pk}/recordings?date=2026-11-20" aria-current="page"' in html


def test_speed_buttons_are_rendered(admin_client, world):
    add_video(world.rahim, local(PAST, 9))
    html = admin_client.get(url(world.rahim, "?date=2026-11-20")).content.decode()
    assert 'class="speed" role="group" aria-label="Playback speed"' in html
    for rate in (1, 2, 4, 8, 16):
        assert f'data-speed="{rate}"' in html and f"{rate}×" in html
    assert 'data-speed="1" aria-pressed="true"' in html
    assert 'data-speed="16" aria-pressed="false"' in html


def test_monitor_switch_appears_with_two_monitors(admin_client, world):
    primary = add_video(world.rahim, local(PAST, 9))
    second = add_video(world.rahim, local(PAST, 9, 1), monitor=1)
    html = admin_client.get(url(world.rahim, "?date=2026-11-20")).content.decode()
    assert '<nav class="monitor-switch" aria-label="Monitor">' in html
    assert f'href="?segment={second.pk}" data-switch-start="{int(second.start.timestamp())}">Monitor 2</a>' in html
    assert (
        f'href="?segment={primary.pk}" data-switch-start="{int(primary.start.timestamp())}" aria-current="true">Monitor 1</a>'
        in html
    )


def test_single_monitor_has_no_switch(admin_client, world):
    add_video(world.rahim, local(PAST, 9))
    assert b'class="monitor-switch"' not in admin_client.get(url(world.rahim, "?date=2026-11-20")).content


def test_deep_link_opens_the_segment_on_its_own_day_at_t(admin_client, world):
    add_video(world.rahim, local(PAST, 9))
    wanted = add_video(world.rahim, local(PAST, 9, 5))
    r = admin_client.get(url(world.rahim, f"?segment={wanted.pk}&t=42"))
    assert r.context["day"] == PAST
    assert r.context["player"].current.pk == wanted.pk and r.context["player"].t == 42.0
    assert 'data-t="42.0"' in r.content.decode()


@pytest.mark.parametrize("t", ["abc", "nan", "inf", ""])
def test_bad_start_times_become_zero(admin_client, world, t):
    wanted = add_video(world.rahim, local(PAST, 9))
    assert admin_client.get(url(world.rahim, f"?segment={wanted.pk}&t={t}")).context["player"].t == 0.0


def test_another_employees_or_companys_segment_is_ignored(admin_client, world):
    own = add_video(world.rahim, local(PAST, 9))
    for other in (add_video(world.karim, local(PAST, 9)), add_video(world.outsider, local(PAST, 9))):
        r = admin_client.get(url(world.rahim, f"?segment={other.pk}&date=2026-11-20"))
        assert r.status_code == 200 and r.context["player"].current.pk == own.pk


def test_missing_note_and_empty_day(admin_client, world):
    r = admin_client.get(url(world.rahim, "?date=2026-11-20&missing=1"))
    html = r.content.decode()
    assert r.context["player"] is None
    assert "No recording covers that moment." in html and "No recordings on this day." in html
```

- [ ] **Step 2: Write the failing JSON tests** (`dashboard/tests/test_recording_events.py`)

```python
from datetime import date

import pytest

from analytics.models import ProductivityRule
from dashboard.tests.helpers import add_event, add_video, local

pytestmark = pytest.mark.django_db
PAST = date(2026, 11, 20)


def events_url(employee, segment):
    return f"/app/api/v1/employees/{employee.pk}/recording-events?segment={segment.pk}"


def test_events_overlapping_the_segment_come_back_clipped_with_offsets(admin_client, world, company):
    ProductivityRule.objects.create(company=company, match_type="domain", pattern="facebook.com", category="unproductive")
    video = add_video(world.rahim, local(PAST, 9))
    add_event(world.rahim, local(PAST, 8, 58), local(PAST, 9, 1), app="chrome.exe", domain="m.facebook.com", title="Feed")
    add_event(world.rahim, local(PAST, 9, 4), local(PAST, 9, 7), idle=True)
    add_event(world.rahim, local(PAST, 9, 10), local(PAST, 9, 11))  # after the segment
    r = admin_client.get(events_url(world.rahim, video))
    assert r.status_code == 200 and r["Content-Type"] == "application/json"
    assert r.json() == {
        "segment": video.pk,
        "duration_s": 300.0,
        "events": [
            {"offset_s": 0.0, "duration_s": 60.0, "app": "chrome.exe", "title": "Feed", "domain": "m.facebook.com",
             "idle": False, "category": "unproductive"},
            {"offset_s": 240.0, "duration_s": 60.0, "app": "chrome.exe", "title": "", "domain": "", "idle": True,
             "category": "idle"},
        ],
    }


@pytest.mark.parametrize("query", ["", "?segment=", "?segment=abc"])
def test_a_missing_or_malformed_segment_is_404(admin_client, world, query):
    assert admin_client.get(f"/app/api/v1/employees/{world.rahim.pk}/recording-events{query}").status_code == 404


def test_another_employees_segment_is_404(admin_client, world):
    assert admin_client.get(events_url(world.rahim, add_video(world.karim, local(PAST, 9)))).status_code == 404


def test_titles_come_back_as_data_for_textcontent(admin_client, world):
    video = add_video(world.rahim, local(PAST, 9))
    add_event(world.rahim, local(PAST, 9), local(PAST, 9, 1), title="<img src=x onerror=alert(1)>")
    assert admin_client.get(events_url(world.rahim, video)).json()["events"][0]["title"] == "<img src=x onerror=alert(1)>"
```

- [ ] **Step 3: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_recordings_tab.py dashboard/tests/test_recording_events.py`
Expected: FAIL (404s, and `TypeError` on `r.context` being None): the URLs do not exist yet.

- [ ] **Step 4: Split the shared tab helper**

In `server/dashboard/views/employees.py`, replace the whole `_detail` function with these three functions (everything else in the file stays the same):

```python
def employee_or_404(request, pk):
    """The employee, or a 404 when they are outside the viewer's scope."""
    return get_scoped_or_404(Employee.objects.select_related("department", "company"), request, pk=pk)


def tab_context(request, employee, tab, day=None):
    """(day, context) shared by every employee tab. `day` defaults to `?date` (see parse_day)."""
    now = timezone.now()
    today = local_today(request.company, now)
    if day is None:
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
    return day, context


def _detail(request, pk, tab):
    """The employee (404 outside the viewer's scope), the chosen local day, and the shared tab context."""
    employee = employee_or_404(request, pk)
    day, context = tab_context(request, employee, tab)
    return employee, day, context
```

- [ ] **Step 5: Write the views** (`dashboard/views/recordings.py`)

```python
import math
from zoneinfo import ZoneInfo

from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from analytics.rollup import day_bounds
from capture.models import VideoSegment
from dashboard.scoping import get_scoped_or_404, scoped
from dashboard.services.recordings import SPEEDS, build_player, seconds_between, segment_events
from dashboard.views.employees import employee_or_404, tab_context
from monitoring.models import ActivityEvent


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _seconds(value):
    """`?t=` as finite seconds, else 0."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) else 0.0


def employee_recordings(request, pk):
    """The day's segments per monitor and a player.

    `?segment=<pk>&t=<s>` opens that segment at t seconds and shows the segment's own local day. A segment
    of another employee, or outside the viewer's scope, is ignored and the day's first segment plays.
    A day's segments are the ones that start in it.
    """
    employee = employee_or_404(request, pk)
    segments = scoped(VideoSegment.objects.filter(employee=employee), request)
    wanted_pk = _int(request.GET.get("segment"))
    wanted = segments.filter(pk=wanted_pk).first() if wanted_pk is not None else None
    wanted_day = wanted.start.astimezone(ZoneInfo(request.company.timezone)).date() if wanted else None
    day, context = tab_context(request, employee, "recordings", wanted_day)
    start, end = day_bounds(day, request.company.timezone)
    day_segments = segments.filter(start__gte=start, start__lt=end).only("pk", "start", "end", "monitor", "thumb_key")
    context.update(
        player=build_player(list(day_segments), wanted.pk if wanted else None, _seconds(request.GET.get("t"))),
        speeds=SPEEDS,
        missing=request.GET.get("missing") == "1",
        autoplay=request.GET.get("autoplay") == "1",
    )
    return render(request, "dashboard/employees/recordings.html", context)


@require_GET
def recording_events(request, pk):
    """JSON event track of one segment: the activity events overlapping it, as offsets from its start."""
    employee = employee_or_404(request, pk)
    segment_pk = _int(request.GET.get("segment"))
    if segment_pk is None:
        raise Http404
    segment = get_scoped_or_404(VideoSegment.objects.filter(employee=employee), request, pk=segment_pk)
    return JsonResponse(
        {
            "segment": segment.pk,
            "duration_s": seconds_between(segment.start, segment.end),
            "events": segment_events(employee, segment, scoped(ActivityEvent.objects.all(), request)),
        }
    )
```

- [ ] **Step 6: Add the URLs**

In `server/dashboard/urls.py`, change the views import to:

```python
from dashboard.views import auth, company, employees, media, overview, recordings, twofactor
```

and add after the `employee_screenshots` line:

```python
    path("employees/<int:pk>/recordings", recordings.employee_recordings, name="employee_recordings"),
    path("api/v1/employees/<int:pk>/recording-events", recordings.recording_events, name="recording_events"),
```

- [ ] **Step 7: Write the template** (`dashboard/templates/dashboard/employees/recordings.html`)

```django
{% extends "dashboard/employees/detail_base.html" %}
{% load i18n l10n %}
{% block tab %}
{% if missing %}
<p class="notice">{% translate "No recording covers that moment." %} {% translate "These are the day's recordings." %}</p>
{% endif %}
{% if player %}
<section class="card section player" aria-labelledby="h-player" data-player
         data-events-url="{% url 'dashboard:recording_events' employee.pk %}?segment={{ player.current.pk }}"
         data-segment-start="{{ player.current.start|date:'U' }}" data-duration="{{ player.duration_s|unlocalize }}" data-t="{{ player.t|unlocalize }}"{% if player.next %}
         data-next-url="{% url 'dashboard:employee_recordings' employee.pk %}?segment={{ player.next.pk }}"{% endif %}{% if autoplay %} data-autoplay{% endif %}>
  <div class="page-head">
    <h2 id="h-player">{% blocktranslate trimmed with start=player.current.start|time:"H:i" end=player.current.end|time:"H:i" %}Recording {{ start }}–{{ end }}{% endblocktranslate %}</h2>
    {% if player.monitors|length > 1 %}
    <nav class="monitor-switch" aria-label="{% translate 'Monitor' %}">
      {% for switch in player.switches %}
      <a class="btn" href="?segment={{ switch.segment.pk }}" data-switch-start="{{ switch.segment.start|date:'U' }}"{% if switch.current %} aria-current="true"{% endif %}>{% blocktranslate with n=switch.monitor.label %}Monitor {{ n }}{% endblocktranslate %}</a>
      {% endfor %}
    </nav>
    {% endif %}
  </div>
  <video class="video" controls muted playsinline preload="none" src="{% url 'dashboard:video_media' player.current.pk %}"{% if player.current.thumb_key %} poster="{% url 'dashboard:video_thumb' player.current.pk %}"{% endif %}>
    {% translate "Your browser cannot play this recording." %}
  </video>
  <div class="player-bar">
    <div class="step">
      {% if player.prev %}<a class="btn" href="?segment={{ player.prev.pk }}" rel="prev">‹ {% translate "Previous" %}</a>{% else %}<span class="btn" aria-disabled="true">‹ {% translate "Previous" %}</span>{% endif %}
      {% if player.next %}<a class="btn" href="?segment={{ player.next.pk }}" rel="next">{% translate "Next" %} ›</a>{% else %}<span class="btn" aria-disabled="true">{% translate "Next" %} ›</span>{% endif %}
    </div>
    <div class="speed" role="group" aria-label="{% translate 'Playback speed' %}">
      {% for rate in speeds %}<button class="btn" type="button" data-speed="{{ rate }}" aria-pressed="{% if rate == 1 %}true{% else %}false{% endif %}">{{ rate }}×</button>{% endfor %}
    </div>
  </div>
  <div class="event-strip" data-event-strip tabindex="0" role="group" aria-label="{% translate 'What was on screen. Choose an event to jump to it.' %}">
    <div class="event-track" data-event-track><span class="playhead" data-playhead aria-hidden="true"></span></div>
  </div>
  <p class="now-event muted" data-now-event aria-live="polite"></p>
</section>
<section class="card section" aria-labelledby="h-segments">
  <h2 id="h-segments">{% translate "Recordings on this day" %}</h2>
  {% for monitor in player.monitors %}
  {% if player.monitors|length > 1 %}<h3 class="monitor-head">{% blocktranslate with n=monitor.label %}Monitor {{ n }}{% endblocktranslate %}</h3>{% endif %}
  <ul class="gallery segments">
    {% for s in monitor.segments %}
    <li>
      <a href="?segment={{ s.pk }}"{% if s.pk == player.current.pk %} aria-current="true"{% endif %}>
        {% if s.thumb_key %}<img src="{% url 'dashboard:video_thumb' s.pk %}" loading="lazy" decoding="async" width="320" height="180" alt="">{% else %}<span class="thumb-placeholder" aria-hidden="true"></span>{% endif %}
        <span class="cap">{{ s.start|time:"H:i" }}–{{ s.end|time:"H:i" }}</span>
      </a>
    </li>
    {% endfor %}
  </ul>
  {% endfor %}
</section>
{% else %}
<p class="empty">{% translate "No recordings on this day." %}</p>
{% endif %}
{% endblock %}
```

- [ ] **Step 8: Add the tab**

In `server/dashboard/templates/dashboard/employees/detail_base.html`, replace the `<nav class="tabs" …>` block with:

```django
<nav class="tabs" aria-label="{% translate 'Employee views' %}">
  <a href="{% url 'dashboard:employee_timeline' employee.pk %}?date={{ day|date:'Y-m-d' }}"{% if tab == "timeline" %} aria-current="page"{% endif %}>{% translate "Timeline" %}</a>
  <a href="{% url 'dashboard:employee_recordings' employee.pk %}?date={{ day|date:'Y-m-d' }}"{% if tab == "recordings" %} aria-current="page"{% endif %}>{% translate "Recordings" %}</a>
  <a href="{% url 'dashboard:employee_screenshots' employee.pk %}?date={{ day|date:'Y-m-d' }}"{% if tab == "screenshots" %} aria-current="page"{% endif %}>{% translate "Screenshots" %}</a>
  <a href="{% url 'dashboard:employee_activity' employee.pk %}?date={{ day|date:'Y-m-d' }}"{% if tab == "activity" %} aria-current="page"{% endif %}>{% translate "Activity" %}</a>
</nav>
```

- [ ] **Step 9: Add the player styles**

Append to `server/dashboard/static/dashboard/argus.css`:

```css

/* Plan 4b. Recordings: a full-width player, speed and monitor buttons, and an event strip that scrolls
   sideways inside its own box (never the page). */
.notice { margin: 0 0 1rem; padding: 0.625rem 0.875rem; border-radius: var(--radius-sm); background: color-mix(in srgb, var(--accent) 10%, transparent); }
.player { display: grid; gap: 0.75rem; }
.player .page-head { margin-bottom: 0; }
.video { display: block; width: 100%; height: auto; max-height: 70vh; aspect-ratio: 16 / 9; border-radius: var(--radius-sm); background: #000; object-fit: contain; }
.player-bar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 0.5rem; }
.step, .speed, .monitor-switch { display: flex; flex-wrap: wrap; gap: 0.375rem; }
.speed .btn { padding: 0 0.625rem; font-variant-numeric: tabular-nums; }
.speed .btn[aria-pressed="true"], .monitor-switch .btn[aria-current="true"] { border-color: var(--accent); background: color-mix(in srgb, var(--accent) 14%, transparent); color: var(--accent); }
.event-strip { position: relative; max-width: 100%; overflow-x: auto; overflow-y: hidden; overscroll-behavior-x: contain; border-radius: var(--radius-sm); background: var(--surface-2); -webkit-overflow-scrolling: touch; }
.event-strip[hidden] { display: none; }
.event-track { position: relative; min-width: 100%; height: var(--tap); }
.ev { position: absolute; top: 6px; bottom: 6px; min-width: 6px; padding: 0; border: 0; border-radius: 3px; background: var(--c, var(--neutral)); opacity: 0.8; cursor: pointer; }
.ev.cat-idle { background: repeating-linear-gradient(135deg, var(--idle) 0 3px, color-mix(in srgb, var(--idle) 35%, transparent) 3px 6px); }
.ev:hover, .ev.is-current { top: 0; bottom: 0; opacity: 1; }
.ev.is-current { outline: 2px solid var(--text); outline-offset: -2px; }
.playhead { position: absolute; top: 0; bottom: 0; left: 0; z-index: 1; border-left: 2px solid var(--danger); pointer-events: none; }
.now-event { min-height: 1.5em; margin: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.monitor-head { margin: 1rem 0 0.5rem; font-size: 0.9375rem; }
.segments a[aria-current="true"] { border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent); }
.thumb-placeholder { display: block; aspect-ratio: 16 / 10; background: repeating-linear-gradient(135deg, var(--surface-2) 0 8px, var(--border) 8px 16px); }
```

- [ ] **Step 10: Add the URLs to the isolation suite**

In `server/dashboard/tests/test_isolation.py`, add below `video_thumb_url`:

```python
def recording_events_url(employee):
    segment = add_video(employee, timezone.now())
    return reverse("dashboard:recording_events", args=[employee.pk]) + f"?segment={segment.pk}"
```

and add to the end of `OBJECT_URLS`:

```python
    "dashboard:employee_recordings": ("get", employee_url("dashboard:employee_recordings"), 200),
    "dashboard:recording_events": ("get", recording_events_url, 200),
```

- [ ] **Step 11: Run the tests**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_recordings_tab.py dashboard/tests/test_recording_events.py dashboard/tests/test_isolation.py dashboard/tests/test_employee_detail.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: every test passes (11 tab + 6 JSON + 45 isolation + the existing detail tests).

- [ ] **Step 12: Run the full suite.** Expected: 555 passed.

- [ ] **Step 13: Commit**

```bash
git add server/dashboard
git commit -m "feat(dashboard): recordings tab with per-monitor segments, deep links and the event-track JSON

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: Player script

One small vanilla script, loaded only on the Recordings tab. It:
- sets `playbackRate` from the speed buttons (kept in `sessionStorage` across segments, guarded by `try`/`catch`);
- fetches the event track and draws it as buttons in a strip 4 px per second wide (a 5-minute segment is 1200 px), scrolled inside `.event-strip`;
- seeks on click (an event, or any point of the strip), highlights the event under the playhead and keeps it visible by setting the strip's own `scrollLeft` (never `scrollIntoView`, which can scroll the page);
- starts at `data-t`, auto-advances to `data-next-url` (same monitor) on `ended` with `autoplay=1` (the video is `muted`, so autoplay is allowed);
- rewrites a monitor-switch link's `t` on click so the other monitor opens at the same moment;
- on a media `error` (the 5-minute presigned URL expired mid-playback), reloads the same audited `src` up to twice and resumes where it was.

There is no JS test runner in this project; tests check the script is served, loaded where it belongs, wired to the right hooks, and never builds HTML from strings.

**Files:**
- Create: `server/dashboard/static/dashboard/player.js`
- Modify: `server/dashboard/templates/dashboard/base.html`
- Modify: `server/dashboard/templates/dashboard/employees/recordings.html`
- Test: `server/dashboard/tests/test_player_assets.py`

- [ ] **Step 1: Write the failing tests** (`dashboard/tests/test_player_assets.py`)

```python
from datetime import date

import pytest
from django.contrib.staticfiles import finders

from dashboard.tests.helpers import add_video, local

PAST = date(2026, 11, 20)
# DOM APIs that parse HTML strings. Captured titles must never reach one of them.
HTML_SINKS = ("innerHTML", "outerHTML", "insertAdjacentHTML")


def _static(name):
    with open(finders.find(name), encoding="utf-8") as fh:
        return fh.read()


@pytest.mark.django_db
def test_player_script_is_served_and_loaded_only_on_recordings(admin_client, world):
    assert finders.find("dashboard/player.js")
    add_video(world.rahim, local(PAST, 9))
    recordings = admin_client.get(f"/app/employees/{world.rahim.pk}/recordings?date=2026-11-20").content
    assert b'<script src="/static/dashboard/player.js" defer></script>' in recordings
    assert b"player.js" not in admin_client.get(f"/app/employees/{world.rahim.pk}/").content


def test_player_script_never_builds_html_from_strings():
    js = _static("dashboard/player.js")
    for sink in HTML_SINKS:
        assert sink not in js
    assert "textContent" in js and "createElement" in js


def test_player_script_handles_speed_seek_switch_and_auto_advance():
    js = _static("dashboard/player.js")
    for needle in (
        "[data-speed]", "playbackRate", "sessionStorage", "currentTime", '"timeupdate"', '"ended"', "data-next-url",
        "autoplay=1", "data-switch-start", "scrollLeft", '"error"', "data-events-url",
    ):
        assert needle in js, needle
```

- [ ] **Step 2: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_player_assets.py`
Expected: FAIL (`finders.find` returns None, so `open(None)` raises `TypeError`; the page test fails its first assert).

- [ ] **Step 3: Write the script** (`dashboard/static/dashboard/player.js`)

```javascript
/* Argus recordings player: speed buttons (1-16x), the event strip under the video (click to seek; the current
   event is highlighted and kept in view inside the strip), the ?t= start time, monitor switching at the same
   moment, auto-advance to the next segment of the same monitor, and recovery from an expired media URL.
   App names and window titles are typed on the monitored PC: the DOM is built with createElement,
   textContent and setAttribute only, never from HTML strings. */
(function () {
  "use strict";

  var RATE_KEY = "argus.playbackRate";
  var RATES = ["1", "2", "4", "8", "16"];
  var PX_PER_SECOND = 4;
  var MAX_RETRIES = 2;

  function storedRate() {
    try {
      var rate = window.sessionStorage.getItem(RATE_KEY);
      return RATES.indexOf(rate) >= 0 ? rate : "1";
    } catch (e) {
      return "1";
    }
  }

  function storeRate(rate) {
    try {
      window.sessionStorage.setItem(RATE_KEY, rate);
    } catch (e) {
      /* Storage blocked (private mode): the speed resets on the next segment. */
    }
  }

  function clock(seconds) {
    var s = Math.max(0, Math.floor(seconds));
    var m = Math.floor(s / 60);
    s = s % 60;
    return m + ":" + (s < 10 ? "0" : "") + s;
  }

  function safeCategory(value) {
    return /^[a-z]+$/.test(value || "") ? value : "neutral";
  }

  function describe(ev) {
    var text = clock(ev.offset_s) + " · " + (ev.app || "?");
    if (ev.title) text += " — " + ev.title;
    else if (ev.domain) text += " — " + ev.domain;
    return text;
  }

  function setup(root) {
    var video = root.querySelector("video");
    var strip = root.querySelector("[data-event-strip]");
    var track = root.querySelector("[data-event-track]");
    var playhead = root.querySelector("[data-playhead]");
    var caption = root.querySelector("[data-now-event]");
    if (!video || !strip || !track) return;

    var total = parseFloat(root.getAttribute("data-duration")) || 0;
    var segmentStart = parseFloat(root.getAttribute("data-segment-start")) || 0;
    var resumeAt = parseFloat(root.getAttribute("data-t")) || 0;
    var nextUrl = root.getAttribute("data-next-url");
    var events = [];
    var nodes = [];
    var current = -1;
    var retries = 0;

    function applyRate(rate) {
      video.defaultPlaybackRate = parseFloat(rate);
      video.playbackRate = parseFloat(rate);
      storeRate(rate);
      Array.prototype.forEach.call(root.querySelectorAll("[data-speed]"), function (button) {
        button.setAttribute("aria-pressed", button.getAttribute("data-speed") === rate ? "true" : "false");
      });
    }

    function render(list) {
      events = list;
      nodes = [];
      if (!total) return;
      track.style.width = Math.max(total * PX_PER_SECOND, strip.clientWidth) + "px";
      list.forEach(function (ev, i) {
        var button = document.createElement("button");
        var label = describe(ev);
        button.type = "button";
        button.className = "ev cat-" + safeCategory(ev.category);
        button.style.left = (ev.offset_s * 100) / total + "%";
        button.style.width = (ev.duration_s * 100) / total + "%";
        button.title = label;
        button.setAttribute("aria-label", label);
        button.setAttribute("data-index", String(i));
        track.appendChild(button);
        nodes.push(button);
      });
    }

    function show(index) {
      if (index === current) return;
      if (current >= 0 && nodes[current]) {
        nodes[current].classList.remove("is-current");
        nodes[current].removeAttribute("aria-current");
      }
      current = index;
      if (index < 0 || !nodes[index]) {
        if (caption) caption.textContent = "";
        return;
      }
      var node = nodes[index];
      node.classList.add("is-current");
      node.setAttribute("aria-current", "true");
      if (caption) caption.textContent = describe(events[index]);
      // Scroll the strip itself; scrollIntoView could also scroll the page.
      var left = node.offsetLeft;
      var right = left + node.offsetWidth;
      if (left < strip.scrollLeft || right > strip.scrollLeft + strip.clientWidth) {
        strip.scrollLeft = Math.max(0, left - strip.clientWidth / 3);
      }
    }

    function sync() {
      var t = video.currentTime;
      if (playhead && total) playhead.style.left = Math.min(100, (t * 100) / total) + "%";
      var found = -1;
      for (var i = 0; i < events.length; i++) {
        if (t >= events[i].offset_s && t < events[i].offset_s + events[i].duration_s) found = i;
      }
      show(found);
    }

    function seekTo(seconds) {
      var end = isFinite(video.duration) && video.duration > 0 ? video.duration : total;
      video.currentTime = Math.max(0, Math.min(seconds, end));
      sync();
    }

    function onMetadata() {
      applyRate(storedRate());
      if (resumeAt > 0 && resumeAt < video.duration) video.currentTime = resumeAt;
      resumeAt = 0;
      if (root.hasAttribute("data-autoplay") || retries > 0) {
        var played = video.play();
        if (played && played.catch) played.catch(function () {});
      }
    }

    track.addEventListener("click", function (event) {
      var button = event.target.closest("[data-index]");
      if (button) {
        seekTo(events[parseInt(button.getAttribute("data-index"), 10)].offset_s);
        return;
      }
      var rect = track.getBoundingClientRect();
      if (rect.width > 0 && total) seekTo(((event.clientX - rect.left) / rect.width) * total);
    });

    Array.prototype.forEach.call(root.querySelectorAll("[data-speed]"), function (button) {
      button.addEventListener("click", function () {
        applyRate(button.getAttribute("data-speed"));
      });
    });

    // Switching monitor keeps the moment: t there = this segment's start + position here - that segment's start.
    Array.prototype.forEach.call(root.querySelectorAll("[data-switch-start]"), function (link) {
      link.addEventListener("click", function () {
        var other = parseFloat(link.getAttribute("data-switch-start"));
        if (!isFinite(other)) return;
        var url = new URL(link.getAttribute("href"), window.location.href);
        url.searchParams.set("t", String(Math.max(0, Math.floor(segmentStart + video.currentTime - other))));
        link.setAttribute("href", url.pathname + url.search);
      });
    });

    video.addEventListener("loadedmetadata", onMetadata);
    video.addEventListener("timeupdate", sync);
    video.addEventListener("seeked", sync);
    video.addEventListener("ended", function () {
      if (!nextUrl) return;
      window.location.assign(nextUrl + (nextUrl.indexOf("?") >= 0 ? "&" : "?") + "autoplay=1");
    });
    // The presigned URL lives 5 minutes. If it expires mid-playback, ask the audited redirect for a fresh one
    // and carry on from the same moment.
    video.addEventListener("error", function () {
      if (retries >= MAX_RETRIES) return;
      retries += 1;
      resumeAt = video.currentTime;
      video.setAttribute("src", video.getAttribute("src"));
      video.load();
    });

    applyRate(storedRate());
    if (video.readyState >= 1) onMetadata();

    fetch(root.getAttribute("data-events-url"), { credentials: "same-origin", headers: { Accept: "application/json" } })
      .then(function (response) {
        if (!response.ok) throw new Error("HTTP " + response.status);
        return response.json();
      })
      .then(function (data) {
        if (data.duration_s) total = data.duration_s;
        render(Array.isArray(data.events) ? data.events : []);
        sync();
      })
      .catch(function () {
        strip.hidden = true;
      });
  }

  document.addEventListener("DOMContentLoaded", function () {
    Array.prototype.forEach.call(document.querySelectorAll("[data-player]"), setup);
  });
})();
```

- [ ] **Step 4: Give pages a scripts block**

In `server/dashboard/templates/dashboard/base.html`, add this line directly below the `argus.js` script tag:

```django
  {% block scripts %}{% endblock %}
```

In `server/dashboard/templates/dashboard/employees/recordings.html`, change the second line to `{% load i18n l10n static %}` and add after it:

```django
{% block scripts %}<script src="{% static 'dashboard/player.js' %}" defer></script>{% endblock %}
```

- [ ] **Step 5: Run the tests**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_player_assets.py dashboard/tests/test_assets.py dashboard/tests/test_recordings_tab.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: every test passes (3 new; `test_base_template_has_viewport_and_only_local_assets` still passes because the block is empty on the base page).

- [ ] **Step 6: Run the full suite.** Expected: 558 passed.

- [ ] **Step 7: Commit**

```bash
git add server/dashboard
git commit -m "feat(dashboard): recordings player script: speeds, event strip, seek, monitor switch, auto-advance

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: Click-to-seek from the Timeline

Clicking the day bar opens the recording at that moment. The bar's segments become links to `/app/employees/<id>/seek?at=<unix seconds of the segment start>` (works without JS). With JS, a pointer click on the bar uses the exact clicked position instead. The seek view finds the covering video with `services.recordings.seek()` (`video_at()` on the event's session) and redirects to `recordings?segment=&t=`, or to that day's recordings with `missing=1`.

The segment links get `tabindex="-1"` (a day can have hundreds), and the events table gains a "Watch" link per row, so keyboard and screen-reader users have one link per event.

**Files:**
- Modify: `server/dashboard/views/recordings.py`
- Modify: `server/dashboard/views/employees.py`
- Modify: `server/dashboard/urls.py`
- Modify: `server/dashboard/templates/dashboard/employees/timeline.html`
- Modify: `server/dashboard/static/dashboard/argus.js`, `argus.css`
- Modify: `server/dashboard/tests/test_isolation.py`
- Test: `server/dashboard/tests/test_seek.py`

- [ ] **Step 1: Write the failing tests** (`dashboard/tests/test_seek.py`)

```python
from datetime import date

import pytest
from django.contrib.staticfiles import finders

from dashboard.tests.helpers import add_event, add_video, local

PAST = date(2026, 11, 20)


def seek_url(employee, at):
    return f"/app/employees/{employee.pk}/seek?at={at}"


@pytest.mark.django_db
def test_seek_redirects_to_the_covering_recording(admin_client, world):
    video = add_video(world.rahim, local(PAST, 9))
    add_event(world.rahim, local(PAST, 9), local(PAST, 9, 10))
    r = admin_client.get(seek_url(world.rahim, int(local(PAST, 9, 2).timestamp())))
    assert r.status_code == 302
    assert r.url == f"/app/employees/{world.rahim.pk}/recordings?segment={video.pk}&t=120"


@pytest.mark.django_db
def test_seek_without_a_recording_opens_that_local_day_with_a_note(admin_client, world):
    r = admin_client.get(seek_url(world.rahim, int(local(PAST, 23, 30).timestamp())))
    assert r.status_code == 302
    assert r.url == f"/app/employees/{world.rahim.pk}/recordings?date=2026-11-20&missing=1"


@pytest.mark.django_db
@pytest.mark.parametrize("value", ["", "abc", "1.5", "-1", "99999999999"])
def test_bad_instants_open_the_recordings_tab(admin_client, world, value):
    r = admin_client.get(seek_url(world.rahim, value))
    assert r.status_code == 302 and r.url == f"/app/employees/{world.rahim.pk}/recordings"


@pytest.mark.django_db
def test_timeline_links_segments_to_seek_and_the_bar_carries_the_day(admin_client, world):
    add_event(world.rahim, local(PAST, 6), local(PAST, 12), app="excel.exe")
    html = admin_client.get(f"/app/employees/{world.rahim.pk}/?date=2026-11-20").content.decode()
    start = int(local(PAST, 0).timestamp())
    assert (
        f'data-seek-url="/app/employees/{world.rahim.pk}/seek" data-day-start="{start}" data-day-end="{start + 86400}"'
        in html
    )
    assert f'href="/app/employees/{world.rahim.pk}/seek?at={int(local(PAST, 6).timestamp())}" tabindex="-1"' in html
    assert 'data-label="Recording"' in html and ">Watch</a>" in html


def test_timeline_click_script_uses_the_pointer_position():
    with open(finders.find("dashboard/argus.js"), encoding="utf-8") as fh:
        js = fh.read()
    assert "data-seek-url" in js and "event.detail > 0" in js and "data-day-start" in js
```

- [ ] **Step 2: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_seek.py`
Expected: FAIL (404 from the missing URL; the timeline and script assertions fail).

- [ ] **Step 3: Add the seek view**

In `server/dashboard/views/recordings.py`, replace the import block with:

```python
import math
from datetime import UTC, datetime
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET

from analytics.rollup import day_bounds
from capture.models import VideoSegment
from dashboard.scoping import get_scoped_or_404, scoped
from dashboard.services.recordings import SPEEDS, build_player, seconds_between, seek, segment_events
from dashboard.views.employees import employee_or_404, tab_context
from monitoring.models import ActivityEvent

# 2100-01-01: anything later is not a real capture time.
LATEST_INSTANT = 4102444800
```

and append:

```python
def _instant(value):
    """`?at=` as whole unix seconds, as an aware UTC datetime; None if missing, malformed or out of range."""
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        return None
    if not 0 <= seconds <= LATEST_INSTANT:
        return None
    return datetime.fromtimestamp(seconds, UTC)


@require_GET
def employee_seek(request, pk):
    """Timeline click: a 302 to the recording covering `?at=`, or to that local day's recordings with a note."""
    employee = employee_or_404(request, pk)
    url = reverse("dashboard:employee_recordings", args=[employee.pk])
    at = _instant(request.GET.get("at"))
    if at is None:
        return redirect(url)
    segment_pk, offset = seek(
        scoped(ActivityEvent.objects.filter(employee=employee), request),
        scoped(VideoSegment.objects.filter(employee=employee), request),
        at,
    )
    if segment_pk is None:
        day = at.astimezone(ZoneInfo(request.company.timezone)).date()
        return redirect(f"{url}?{urlencode({'date': day.isoformat(), 'missing': 1})}")
    return redirect(f"{url}?{urlencode({'segment': segment_pk, 't': int(offset)})}")
```

- [ ] **Step 4: Give the Timeline its day bounds**

In `server/dashboard/views/employees.py`, replace `employee_timeline` with:

```python
def employee_timeline(request, pk):
    employee, day, context = _detail(request, pk, "timeline")
    context["timeline"] = day_timeline(employee, scoped(ActivityEvent.objects.all(), request), day)
    context["day_start"], context["day_end"] = day_bounds(day, request.company.timezone)
    return render(request, "dashboard/employees/timeline.html", context)
```

- [ ] **Step 5: Add the URL**

In `server/dashboard/urls.py`, add after the `employee_recordings` line:

```python
    path("employees/<int:pk>/seek", recordings.employee_seek, name="employee_seek"),
```

- [ ] **Step 6: Update the Timeline template**

Replace `server/dashboard/templates/dashboard/employees/timeline.html` with:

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
    <span class="lane-label">{% translate "Activity" %} · <span class="muted">{% translate "click to watch" %}</span></span>
    <div class="timeline timeline-seek" role="group" aria-label="{% translate 'Activity across the day, coloured by category. Choose a moment to watch its recording.' %}" data-seek-url="{% url 'dashboard:employee_seek' employee.pk %}" data-day-start="{{ day_start|date:'U' }}" data-day-end="{{ day_end|date:'U' }}">
      {% for s in timeline.active %}<a class="seg cat-{{ s.category }}" style="left: {{ s.left|unlocalize }}%; width: {{ s.width|unlocalize }}%" href="{% url 'dashboard:employee_seek' employee.pk %}?at={{ s.start|date:'U' }}" tabindex="-1" title="{{ s.start|time:'H:i' }}–{{ s.end|time:'H:i' }} · {{ s.app }}{% if s.title %} — {{ s.title }}{% endif %}"></a>{% endfor %}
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
        <th scope="col">{% translate "Recording" %}</th>
      </tr>
    </thead>
    <tbody>
      {% for s in timeline.segments %}
      <tr>
        <td data-label="{% translate 'Time' %}">{{ s.start|time:"H:i" }}–{{ s.end|time:"H:i" }}</td>
        <td data-label="{% translate 'App' %}">{{ s.app|default:"—" }}</td>
        <td data-label="{% translate 'Window or site' %}">{{ s.domain|default:s.title|default:"—" }}</td>
        <td data-label="{% translate 'Category' %}"><span class="badge"><span class="swatch cat-{{ s.category }}" aria-hidden="true"></span>{{ s.label }}</span></td>
        <td data-label="{% translate 'Recording' %}"><a class="cell-link" href="{% url 'dashboard:employee_seek' employee.pk %}?at={{ s.start|date:'U' }}">{% translate "Watch" %}</a></td>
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

- [ ] **Step 7: Handle the pointer click**

In `server/dashboard/static/dashboard/argus.js`, inside the `document.addEventListener("click", …)` handler, insert this block directly after the `[data-nav-close]` block (before `var shot = …`):

```javascript
    // Day timeline: a pointer click opens the recording at the exact moment clicked. Keyboard and no-JS
    // users follow the segment link (its start) or the "Watch" links in the events table.
    var seekBar = target.closest("[data-seek-url]");
    if (seekBar && event.detail > 0) {
      var rect = seekBar.getBoundingClientRect();
      var dayStart = parseFloat(seekBar.getAttribute("data-day-start"));
      var dayEnd = parseFloat(seekBar.getAttribute("data-day-end"));
      if (rect.width > 0 && dayEnd > dayStart) {
        var share = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
        event.preventDefault();
        window.location.assign(seekBar.getAttribute("data-seek-url") + "?at=" + Math.floor(dayStart + share * (dayEnd - dayStart)));
        return;
      }
    }
```

Also change the first comment line of the file to:

```javascript
/* Argus dashboard behaviour: off-canvas menu, screenshot lightbox, auto-submitting date picker, timeline seek.
```

- [ ] **Step 8: Style the clickable bar**

Append to `server/dashboard/static/dashboard/argus.css`:

```css

/* Plan 4b. Timeline: the activity bar is clickable (opens the recording at that moment). */
.timeline-seek { cursor: pointer; }
.timeline-seek .seg:hover { filter: brightness(1.15); }
```

- [ ] **Step 9: Add the URL to the isolation suite**

In `server/dashboard/tests/test_isolation.py`, add to the end of `OBJECT_URLS`:

```python
    "dashboard:employee_seek": ("get", employee_url("dashboard:employee_seek"), 302),
```

- [ ] **Step 10: Run the tests**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_seek.py dashboard/tests/test_employee_detail.py dashboard/tests/test_isolation.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: every test passes (9 seek; `test_timeline_tab_positions_segments_in_local_time` still finds `class="seg cat-productive" style="left: 25.0%; width: 25.0%"`, now on an `<a>`).

- [ ] **Step 11: Run the full suite.** Expected: 571 passed.

- [ ] **Step 12: Commit**

```bash
git add server/dashboard
git commit -m "feat(dashboard): click the day timeline to open the recording at that moment

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---
### Task 8: Keystrokes tab

`/app/employees/<id>/keystrokes?date=&q=` shows the day's KeystrokeBlocks grouped into runs of the same window (app + title + url), each run with its time range. `q` filters with the same web-search syntax as the Search page (`web_query()` on the stored `tsv`). Typed text is shown in a wrapped `<pre>` with autoescape. Every page view writes one `keystrokes_view` audit row with the employee, the date, `q` and how many blocks were shown.

Grouping is by **consecutive** runs, not one group per window for the whole day, so the page reads in time order (Outlook, then Chrome, then Outlook again are three groups). A day is capped at 2000 blocks with a note.

**Files:**
- Create: `server/dashboard/services/keystrokes.py`
- Modify: `server/dashboard/views/employees.py`
- Modify: `server/dashboard/urls.py`
- Create: `server/dashboard/templates/dashboard/employees/keystrokes.html`
- Modify: `server/dashboard/templates/dashboard/employees/detail_base.html`
- Modify: `server/dashboard/static/dashboard/argus.css`
- Modify: `server/dashboard/tests/test_isolation.py`
- Test: `server/dashboard/tests/test_keystrokes_service.py`, `server/dashboard/tests/test_keystrokes_tab.py`

- [ ] **Step 1: Write the failing service tests** (`dashboard/tests/test_keystrokes_service.py`)

```python
from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from analytics.rollup import day_bounds
from dashboard.services.keystrokes import day_blocks, group_by_window
from dashboard.tests.helpers import add_keys, local
from monitoring.models import KeystrokeBlock

DHAKA = ZoneInfo("Asia/Dhaka")
PAST = date(2026, 11, 20)


def block(app, title="", url="", minute=0):
    moment = datetime(2026, 11, 20, 9, minute, tzinfo=DHAKA)
    return SimpleNamespace(app=app, title=title, url=url, start=moment, end=moment)


def test_consecutive_blocks_in_one_window_form_a_group():
    groups = group_by_window([block("a", "x", minute=0), block("a", "x", minute=1), block("a", "y", minute=2),
                              block("a", "x", minute=3)])
    assert [(g.title, len(g.blocks)) for g in groups] == [("x", 2), ("y", 1), ("x", 1)]
    assert groups[0].start == block("a", minute=0).start and groups[0].end == block("a", minute=1).end


def test_the_url_is_part_of_the_window():
    groups = group_by_window([block("chrome.exe", "Mail", "https://a.test/"), block("chrome.exe", "Mail", "https://b.test/")])
    assert len(groups) == 2


@pytest.mark.django_db
def test_day_blocks_caps_the_day_and_says_so(world, monkeypatch):
    monkeypatch.setattr("dashboard.services.keystrokes.MAX_BLOCKS", 2)
    for minute in range(3):
        add_keys(world.rahim, local(PAST, 9, minute), f"text {minute}")
    start, end = day_bounds(PAST, "Asia/Dhaka")
    blocks, truncated = day_blocks(KeystrokeBlock.objects.filter(employee=world.rahim), start, end)
    assert [b.text for b in blocks] == ["text 0", "text 1"] and truncated is True
```

- [ ] **Step 2: Write the failing tab tests** (`dashboard/tests/test_keystrokes_tab.py`)

```python
from datetime import date

import pytest

from audit.models import AuditLog
from dashboard.tests.helpers import add_keys, local

pytestmark = pytest.mark.django_db
PAST = date(2026, 11, 20)


def url(employee, query="?date=2026-11-20"):
    return f"/app/employees/{employee.pk}/keystrokes{query}"


def test_keystrokes_are_grouped_by_window_and_the_view_is_audited(admin_client, company_admin, world):
    add_keys(world.rahim, local(PAST, 9), "Dear sir,", end=local(PAST, 9, 2), app="outlook.exe", title="New message")
    add_keys(world.rahim, local(PAST, 9, 3), "please find", end=local(PAST, 9, 4), app="outlook.exe", title="New message")
    add_keys(world.rahim, local(PAST, 9, 5), "daraz", app="chrome.exe", title="Daraz", url="https://www.daraz.com.bd/")
    add_keys(world.rahim, local(date(2026, 11, 19), 9), "yesterdaytext")
    add_keys(world.karim, local(PAST, 9), "karimtext")
    r = admin_client.get(url(world.rahim))
    assert r.status_code == 200
    groups = r.context["groups"]
    assert [(g.app, g.title, len(g.blocks)) for g in groups] == [("outlook.exe", "New message", 2), ("chrome.exe", "Daraz", 1)]
    html = r.content.decode()
    assert "09:00–09:04" in html and "https://www.daraz.com.bd/" in html and "please find" in html
    assert "yesterdaytext" not in html and "karimtext" not in html
    assert f'href="/app/employees/{world.rahim.pk}/keystrokes?date=2026-11-20" aria-current="page"' in html
    row = AuditLog.objects.get(action=AuditLog.Action.KEYSTROKES_VIEW)
    assert row.user == company_admin and row.company == world.company
    assert row.target == f"employee:{world.rahim.pk}"
    assert row.extra == {"date": "2026-11-20", "q": "", "count": 3}


def test_q_filters_with_search_syntax_and_is_audited(admin_client, world):
    add_keys(world.rahim, local(PAST, 9), "salary sheet march")
    add_keys(world.rahim, local(PAST, 10), "salary april")
    add_keys(world.rahim, local(PAST, 11), "lunch")
    r = admin_client.get(url(world.rahim, "?date=2026-11-20&q=salary+-april"))
    assert [b.text for g in r.context["groups"] for b in g.blocks] == ["salary sheet march"]
    assert 'value="salary -april"' in r.content.decode()
    row = AuditLog.objects.get(action=AuditLog.Action.KEYSTROKES_VIEW)
    assert row.extra == {"date": "2026-11-20", "q": "salary -april", "count": 1}


def test_typed_text_titles_and_urls_are_escaped(admin_client, world):
    add_keys(world.rahim, local(PAST, 9), '<script>alert("x")</script>', title="<b>t</b>", url="javascript:alert(1)")
    html = admin_client.get(url(world.rahim)).content.decode()
    assert '<script>alert("x")</script>' not in html
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in html
    assert "<b>t</b>" not in html and "&lt;b&gt;t&lt;/b&gt;" in html
    assert 'href="javascript:' not in html


def test_foreign_employee_is_404_and_not_audited(admin_client, world):
    assert admin_client.get(url(world.outsider)).status_code == 404
    assert not AuditLog.objects.filter(action=AuditLog.Action.KEYSTROKES_VIEW).exists()


def test_an_empty_day_is_still_audited(admin_client, world):
    r = admin_client.get(url(world.rahim))
    assert "No keystrokes on this day." in r.content.decode()
    assert AuditLog.objects.get(action=AuditLog.Action.KEYSTROKES_VIEW).extra["count"] == 0
```

- [ ] **Step 3: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_keystrokes_service.py dashboard/tests/test_keystrokes_tab.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'dashboard.services.keystrokes'`.

- [ ] **Step 4: Implement the service** (`dashboard/services/keystrokes.py`)

```python
"""Keystrokes tab: one employee's typed text for a day, in runs of the same window."""
from dataclasses import dataclass, field

from monitoring.search import web_query

MAX_BLOCKS = 2000


@dataclass
class WindowGroup:
    """Consecutive blocks typed into one window. Times come from the blocks."""

    app: str
    title: str
    url: str
    blocks: list = field(default_factory=list)

    @property
    def start(self):
        return self.blocks[0].start

    @property
    def end(self):
        return max(b.end for b in self.blocks)


def group_by_window(blocks):
    """Consecutive blocks with the same (app, title, url) form one group. Keeps the blocks' order."""
    groups = []
    for block in blocks:
        key = (block.app, block.title, block.url)
        if not groups or (groups[-1].app, groups[-1].title, groups[-1].url) != key:
            groups.append(WindowGroup(*key))
        groups[-1].blocks.append(block)
    return groups


def day_blocks(blocks, start, end, q=""):
    """(blocks that start in [start, end), oldest first, at most MAX_BLOCKS; whether more matched).

    `blocks` must already be scoped and filtered to the employee. `q` uses the Search page's syntax.
    """
    qs = blocks.defer("tsv").filter(start__gte=start, start__lt=end)
    q = (q or "").strip()
    if q:
        qs = qs.filter(tsv=web_query(q))
    rows = list(qs.order_by("start", "pk")[: MAX_BLOCKS + 1])
    return rows[:MAX_BLOCKS], len(rows) > MAX_BLOCKS
```

- [ ] **Step 5: Add the view**

In `server/dashboard/views/employees.py`, add to the imports:

```python
from dashboard.services.keystrokes import MAX_BLOCKS, day_blocks, group_by_window
```

change the monitoring import to:

```python
from monitoring.models import ActivityEvent, Employee, KeystrokeBlock
```

and add below `employee_screenshots`:

```python
MAX_QUERY = 200


def employee_keystrokes(request, pk):
    """The day's typed text by window, optionally filtered by `q`. Every view is audited."""
    employee, day, context = _detail(request, pk, "keystrokes")
    start, end = day_bounds(day, request.company.timezone)
    q = (request.GET.get("q") or "").strip()[:MAX_QUERY]
    blocks, truncated = day_blocks(scoped(KeystrokeBlock.objects.filter(employee=employee), request), start, end, q)
    context.update(q=q, groups=group_by_window(blocks), truncated=truncated, max_blocks=MAX_BLOCKS)
    audit(
        request,
        AuditLog.Action.KEYSTROKES_VIEW,
        target=f"employee:{employee.pk}",
        date=day.isoformat(),
        q=q,
        count=len(blocks),
    )
    return render(request, "dashboard/employees/keystrokes.html", context)
```

- [ ] **Step 6: Add the URL**

In `server/dashboard/urls.py`, add after the `employee_seek` line:

```python
    path("employees/<int:pk>/keystrokes", employees.employee_keystrokes, name="employee_keystrokes"),
```

- [ ] **Step 7: Write the template** (`dashboard/templates/dashboard/employees/keystrokes.html`)

```django
{% extends "dashboard/employees/detail_base.html" %}
{% load i18n %}
{% block tab %}
<form class="card section filter-bar" method="get" role="search">
  <input type="hidden" name="date" value="{{ day|date:'Y-m-d' }}">
  <label class="visually-hidden" for="keys-q">{% translate "Search typed text" %}</label>
  <input type="search" id="keys-q" name="q" value="{{ q }}" maxlength="200" placeholder="{% translate 'Search typed text' %}" enterkeyhint="search">
  <button class="btn" type="submit">{% translate "Search" %}</button>
  {% if q %}<a class="btn" href="?date={{ day|date:'Y-m-d' }}">{% translate "Clear" %}</a>{% endif %}
</form>
{% if truncated %}
<p class="notice">{% blocktranslate %}Showing the first {{ max_blocks }} blocks of this day.{% endblocktranslate %}</p>
{% endif %}
{% for group in groups %}
<section class="card section keys-group">
  <header class="keys-head">
    <span class="keys-time">{{ group.start|time:"H:i" }}–{{ group.end|time:"H:i" }}</span>
    <h2>{{ group.app|default:"—" }}</h2>
    {% if group.title %}<p class="keys-title">{{ group.title }}</p>{% endif %}
    {% if group.url %}<p class="keys-url muted">{{ group.url }}</p>{% endif %}
  </header>
  {% for block in group.blocks %}
  <div class="keys-block">
    <span class="keys-at muted">{{ block.start|time:"H:i:s" }}</span>
    <pre class="keys-text">{{ block.text }}</pre>
  </div>
  {% endfor %}
</section>
{% empty %}
<p class="empty">{% if q %}{% translate "No typed text matches." %}{% else %}{% translate "No keystrokes on this day." %}{% endif %}</p>
{% endfor %}
{% endblock %}
```

- [ ] **Step 8: Add the tab**

In `server/dashboard/templates/dashboard/employees/detail_base.html`, add inside `<nav class="tabs">`, after the Activity link:

```django
  <a href="{% url 'dashboard:employee_keystrokes' employee.pk %}?date={{ day|date:'Y-m-d' }}"{% if tab == "keystrokes" %} aria-current="page"{% endif %}>{% translate "Keystrokes" %}</a>
```

- [ ] **Step 9: Add the styles**

Append to `server/dashboard/static/dashboard/argus.css`:

```css

/* Plan 4b. Form controls used by the new pages (search boxes, numbers, text areas). 16px text, so iOS does not zoom. */
input[type="search"], input[type="number"], textarea {
  width: 100%; min-height: var(--tap); padding: 0 0.75rem; border: 1px solid var(--border); border-radius: var(--radius-sm);
  background: var(--surface); color: var(--text); font: inherit;
}
textarea { min-height: 6rem; padding: 0.5rem 0.75rem; resize: vertical; }

/* Plan 4b. Keystrokes: window groups with the typed text wrapped, never widening the page. */
.filter-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem; }
.filter-bar input[type="search"] { flex: 1 1 12rem; min-width: 0; }
.keys-head { display: grid; gap: 0.125rem; margin-bottom: 0.5rem; }
.keys-head h2 { margin: 0; font-size: 1rem; }
.keys-time { color: var(--muted); font-size: 0.8125rem; font-variant-numeric: tabular-nums; }
.keys-title, .keys-url { margin: 0; overflow-wrap: anywhere; }
.keys-url { font-size: 0.8125rem; }
.keys-block { display: grid; gap: 0.25rem; padding: 0.5rem 0; border-top: 1px solid var(--border); }
.keys-at { font-size: 0.75rem; font-variant-numeric: tabular-nums; }
.keys-text { margin: 0; font: 0.9375rem/1.5 var(--mono); white-space: pre-wrap; overflow-wrap: anywhere; }
```

- [ ] **Step 10: Add the URL to the isolation suite**

In `server/dashboard/tests/test_isolation.py`, add to the end of `OBJECT_URLS`:

```python
    "dashboard:employee_keystrokes": ("get", employee_url("dashboard:employee_keystrokes"), 200),
```

- [ ] **Step 11: Run the tests**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_keystrokes_service.py dashboard/tests/test_keystrokes_tab.py dashboard/tests/test_isolation.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: every test passes (3 service + 5 tab + 53 isolation).

- [ ] **Step 12: Run the full suite.** Expected: 583 passed.

- [ ] **Step 13: Commit**

```bash
git add server/dashboard
git commit -m "feat(dashboard): keystrokes tab grouped by window, with search and one audit row per view

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 9: Search page

`/app/search?q=&kind=&employee=&from=&to=` runs `monitoring.search.search()` inside `request.company` (Task 2) and shows the newest 50 hits. Each hit shows the employee, the local time, a kind badge, the snippet with `«…»` turned into `<mark>…</mark>` (escaped first), the app and title for typed text, a thumbnail through `?size=thumb` when there is a nearby screenshot, and "Jump to video" to `recordings?segment=&t=` when a video covers the moment. The employee filter lists only scoped employees; an out-of-scope id is ignored. Each search with a query writes one `search` audit row with the query, the filters and the number of results.

**Files:**
- Modify: `server/dashboard/templatetags/argus_tags.py`
- Create: `server/dashboard/services/search.py`
- Create: `server/dashboard/views/search.py`
- Modify: `server/dashboard/urls.py`
- Create: `server/dashboard/templates/dashboard/search.html`, `server/dashboard/templates/dashboard/partials/lightbox.html`
- Modify: `server/dashboard/templates/dashboard/employees/screenshots.html`, `server/dashboard/templates/dashboard/app.html`
- Modify: `server/dashboard/static/dashboard/argus.css`
- Modify: `server/dashboard/tests/test_isolation.py`
- Test: `server/dashboard/tests/test_search_page.py`

- [ ] **Step 1: Write the failing tests** (`dashboard/tests/test_search_page.py`)

```python
from datetime import date, timedelta

import pytest

from accounts.models import Role
from audit.models import AuditLog
from dashboard.scoping import SESSION_COMPANY_KEY
from dashboard.services.search import SearchForm, parse_search
from dashboard.templatetags.argus_tags import snippet
from dashboard.tests.helpers import add_keys, add_shot, add_text, add_video, local, login_as

pytestmark = pytest.mark.django_db
PAST = date(2026, 11, 20)
TODAY = date(2026, 11, 24)


def test_snippet_escapes_first_and_then_marks_matches():
    assert snippet("<img src=x onerror=alert(1)> «salary»") == "&lt;img src=x onerror=alert(1)&gt; <mark>salary</mark>"
    assert snippet("«<b>»") == "<mark>&lt;b&gt;</mark>"
    assert snippet("a « b") == "a « b"
    assert snippet(None) == ""


def test_parse_search_ignores_bad_and_out_of_scope_values():
    form = parse_search({"q": "  x  ", "kind": "nope", "employee": "7", "from": "garbage", "to": "2999-01-01"}, {1, 2}, TODAY)
    assert form == SearchForm("x", "", None, None, None)
    form = parse_search({"q": "x", "employee": "2", "from": "2026-11-20", "to": "2026-11-10"}, {1, 2}, TODAY)
    assert (form.employee_id, form.date_from, form.date_to) == (2, date(2026, 11, 10), date(2026, 11, 20))


def test_search_shows_both_kinds_with_thumbnail_video_link_and_local_time(admin_client, company_admin, world):
    shot = add_shot(world.rahim, local(PAST, 9, 1))
    video = add_video(world.rahim, local(PAST, 9))
    add_keys(world.rahim, local(PAST, 9, 2), "the salary sheet", app="excel.exe", title="Payroll.xlsx")
    add_text(world.karim, local(PAST, 10), "salary on screen")
    r = admin_client.get("/app/search?q=salary")
    assert r.status_code == 200
    assert [(x.hit.kind, x.employee_name) for x in r.context["results"]] == [("screen", "Karim"), ("keys", "Rahim")]
    html = r.content.decode()
    assert "<mark>salary</mark>" in html
    assert "excel.exe — Payroll.xlsx" in html
    assert f'src="/app/media/screenshot/{shot.pk}?size=thumb"' in html
    assert f'href="/app/media/screenshot/{shot.pk}?open=1" data-lightbox' in html
    assert f'href="/app/employees/{world.rahim.pk}/recordings?segment={video.pk}&amp;t=120"' in html
    assert "20 Nov 2026, 09:02" in html
    row = AuditLog.objects.get(action=AuditLog.Action.SEARCH)
    assert row.user == company_admin and row.company == world.company and row.target == "search"
    assert row.extra == {"q": "salary", "kind": "", "employee": None, "from": None, "to": None, "results": 2}


def test_kind_employee_and_date_filters(admin_client, world):
    wanted = add_keys(world.rahim, local(PAST, 9), "salary a")
    add_keys(world.rahim, local(date(2026, 11, 18), 9), "salary old")
    add_text(world.rahim, local(PAST, 9), "salary screen")
    add_keys(world.karim, local(PAST, 9), "salary karim")
    r = admin_client.get(f"/app/search?q=salary&kind=keys&employee={world.rahim.pk}&from=2026-11-19&to=2026-11-20")
    assert [x.hit.pk for x in r.context["results"]] == [wanted.pk]
    row = AuditLog.objects.get(action=AuditLog.Action.SEARCH)
    assert row.extra == {
        "q": "salary", "kind": "keys", "employee": world.rahim.pk, "from": "2026-11-19", "to": "2026-11-20", "results": 1,
    }


def test_manager_search_stays_in_their_departments(client, make_user, world, company):
    add_keys(world.rahim, local(PAST, 9), "salary r")
    add_keys(world.karim, local(PAST, 9), "salary k")
    login_as(client, make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy]))
    r = client.get(f"/app/search?q=salary&employee={world.karim.pk}")
    assert [x.employee_name for x in r.context["results"]] == ["Rahim"]


def test_super_admin_search_stays_in_the_chosen_company(super_client, world):
    session = super_client.session
    session[SESSION_COMPANY_KEY] = world.company.pk
    session.save()
    add_keys(world.rahim, local(PAST, 9), "salary inside")
    add_keys(world.outsider, local(PAST, 9), "salary outside")
    assert [x.employee_name for x in super_client.get("/app/search?q=salary").context["results"]] == ["Rahim"]


def test_captured_markup_is_escaped(admin_client, world):
    add_keys(world.rahim, local(PAST, 9), "<script>alert(1)</script> salary", app="<i>app</i>", title="<b>x</b>")
    add_text(world.rahim, local(PAST, 10), "<img src=x onerror=alert(1)> salary")
    html = admin_client.get("/app/search?q=salary").content.decode()
    assert "<script>alert(1)</script>" not in html
    assert "<img src=x" not in html
    assert "<i>app</i>" not in html and "&lt;i&gt;app&lt;/i&gt;" in html
    assert "<b>x</b>" not in html and "&lt;b&gt;x&lt;/b&gt;" in html
    assert "<mark>salary</mark>" in html


def test_empty_query_shows_the_form_without_auditing(admin_client, world):
    r = admin_client.get("/app/search")
    assert r.status_code == 200 and r.context["results"] == []
    assert f'<option value="{world.rahim.pk}">Rahim</option>' in r.content.decode()
    assert not AuditLog.objects.filter(action=AuditLog.Action.SEARCH).exists()


def test_results_stop_at_the_newest_fifty(admin_client, world):
    for i in range(51):
        add_keys(world.rahim, local(PAST, 9) + timedelta(seconds=i), "salary")
    r = admin_client.get("/app/search?q=salary")
    assert len(r.context["results"]) == 50
    assert "Showing the newest 50 matches." in r.content.decode()


def test_sidebar_has_search(admin_client, world):
    assert '<a href="/app/search">Search</a>' in admin_client.get("/app/").content.decode()
    assert '<a href="/app/search" aria-current="page">Search</a>' in admin_client.get("/app/search").content.decode()
```

- [ ] **Step 2: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_search_page.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'dashboard.services.search'`.

- [ ] **Step 3: Add the `snippet` filter**

In `server/dashboard/templatetags/argus_tags.py`, replace the imports with:

```python
import re

from django import template
from django.utils.html import escape
from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _
```

and append:

```python
_MARKED = re.compile("«([^«»]*)»")


@register.filter
def snippet(text):
    """A search headline as HTML: the whole text is escaped first, then each «match» pair becomes
    <mark>match</mark>. The text was typed or shown on the monitored PC, so escaping must come before any
    markup is added. A lone « or » stays as text."""
    return mark_safe(_MARKED.sub(r"<mark>\1</mark>", escape(text or "")))
```

- [ ] **Step 4: Implement the service** (`dashboard/services/search.py`)

```python
"""Search page: read the form, run monitoring.search.search() in the current company, label the hits."""
from dataclasses import dataclass
from datetime import date

from analytics.rollup import day_bounds
from dashboard.services.days import EARLIEST_DAY
from monitoring.search import KINDS, search

LIMIT = 50
MAX_QUERY = 200


@dataclass(frozen=True)
class SearchForm:
    q: str
    kind: str  # "", "screen" or "keys"
    employee_id: int | None
    date_from: date | None
    date_to: date | None

    @property
    def kinds(self):
        return (self.kind,) if self.kind else KINDS

    def audit_extra(self):
        return {
            "q": self.q,
            "kind": self.kind,
            "employee": self.employee_id,
            "from": self.date_from.isoformat() if self.date_from else None,
            "to": self.date_to.isoformat() if self.date_to else None,
        }


def _day(value, today):
    try:
        day = date.fromisoformat(value or "")
    except ValueError:
        return None
    return day if EARLIEST_DAY <= day <= today else None


def parse_search(params, employee_ids, today):
    """The form from GET params. Unknown kinds, employees outside `employee_ids` and bad or future dates
    are dropped; reversed dates are swapped."""
    q = (params.get("q") or "").strip()[:MAX_QUERY]
    kind = params.get("kind") if params.get("kind") in KINDS else ""
    try:
        employee_id = int(params.get("employee"))
    except (TypeError, ValueError):
        employee_id = None
    if employee_id not in employee_ids:
        employee_id = None
    date_from, date_to = _day(params.get("from"), today), _day(params.get("to"), today)
    if date_from and date_to and date_from > date_to:
        date_from, date_to = date_to, date_from
    return SearchForm(q, kind, employee_id, date_from, date_to)


@dataclass(frozen=True)
class Result:
    hit: object  # monitoring.search.SearchHit
    employee_name: str

    @property
    def video_t(self):
        return int(self.hit.video_offset_s or 0)


def run_search(user, company, form, names):
    """The newest LIMIT hits for the form, in `company`. `names` maps the viewer's employee ids to names."""
    if not form.q:
        return []
    start = day_bounds(form.date_from, company.timezone)[0] if form.date_from else None
    end = day_bounds(form.date_to, company.timezone)[1] if form.date_to else None
    hits = search(
        user, form.q, kinds=form.kinds, company_id=company.pk, employee_id=form.employee_id, start=start, end=end,
        limit=LIMIT,
    )
    return [Result(hit, names.get(hit.employee_id, "")) for hit in hits]
```

- [ ] **Step 5: Write the view** (`dashboard/views/search.py`)

```python
from django.shortcuts import render
from django.utils.translation import gettext_lazy as _

from audit.log import audit
from audit.models import AuditLog
from dashboard.scoping import scoped
from dashboard.services.days import local_today
from dashboard.services.search import LIMIT, parse_search, run_search
from monitoring.models import Employee

KIND_CHOICES = [("", _("Everything")), ("screen", _("On screen")), ("keys", _("Typed"))]


def search_page(request):
    """Full-text search over what was typed and what was on screen, in the current company."""
    employees = list(scoped(Employee.objects.all(), request).order_by("name"))
    names = {e.pk: e.name for e in employees}
    today = local_today(request.company)
    form = parse_search(request.GET, set(names), today)
    results = run_search(request.user, request.company, form, names)
    if form.q:
        audit(request, AuditLog.Action.SEARCH, target="search", **form.audit_extra(), results=len(results))
    context = {
        "nav": "search",
        "form": form,
        "employees": employees,
        "results": results,
        "limit": LIMIT,
        "kinds": KIND_CHOICES,
        "today": today,
    }
    return render(request, "dashboard/search.html", context)
```

- [ ] **Step 6: Add the URL**

In `server/dashboard/urls.py`, change the views import to:

```python
from dashboard.views import auth, company, employees, media, overview, recordings, search, twofactor
```

and add after the `employees` list line (`path("employees", …)`):

```python
    path("search", search.search_page, name="search"),
```

- [ ] **Step 7: Share the lightbox markup**

Create `server/dashboard/templates/dashboard/partials/lightbox.html`:

```django
{% load i18n %}
<dialog class="lightbox" id="lightbox" aria-label="{% translate 'Screenshot' %}">
  <div class="bar">
    <span data-lightbox-caption></span>
    <button class="btn" type="button" data-lightbox-close>{% translate "Close" %}</button>
  </div>
  <img alt="">
</dialog>
```

In `server/dashboard/templates/dashboard/employees/screenshots.html`, replace the whole `<dialog class="lightbox" …>…</dialog>` element with:

```django
{% include "dashboard/partials/lightbox.html" %}
```

- [ ] **Step 8: Write the page** (`dashboard/templates/dashboard/search.html`)

```django
{% extends "dashboard/app.html" %}
{% load i18n argus_tags %}
{% block title %}{% translate "Search" %} · Argus{% endblock %}
{% block content %}
<div class="page-head"><h1>{% translate "Search" %}</h1></div>
<form class="card section search-form" method="get" action="{% url 'dashboard:search' %}" role="search">
  <div class="field search-q">
    <label for="q">{% translate "Words or phrase" %}</label>
    <input type="search" id="q" name="q" value="{{ form.q }}" maxlength="200" autocomplete="off" enterkeyhint="search">
    <span class="muted help">{% translate 'All words must match. Use "quotes" for a phrase and -word to leave a word out.' %}</span>
  </div>
  <div class="field">
    <label for="kind">{% translate "Look in" %}</label>
    <select id="kind" name="kind">
      {% for value, label in kinds %}<option value="{{ value }}"{% if value == form.kind %} selected{% endif %}>{{ label }}</option>{% endfor %}
    </select>
  </div>
  <div class="field">
    <label for="employee">{% translate "Employee" %}</label>
    <select id="employee" name="employee">
      <option value="">{% translate "All employees" %}</option>
      {% for e in employees %}<option value="{{ e.pk }}"{% if e.pk == form.employee_id %} selected{% endif %}>{{ e.name }}</option>{% endfor %}
    </select>
  </div>
  <div class="field">
    <label for="from">{% translate "From" %}</label>
    <input type="date" id="from" name="from" value="{{ form.date_from|date:'Y-m-d' }}" max="{{ today|date:'Y-m-d' }}">
  </div>
  <div class="field">
    <label for="to">{% translate "To" %}</label>
    <input type="date" id="to" name="to" value="{{ form.date_to|date:'Y-m-d' }}" max="{{ today|date:'Y-m-d' }}">
  </div>
  <div class="form-actions"><button class="btn btn-primary" type="submit">{% translate "Search" %}</button></div>
</form>
{% if form.q %}
{% if results %}
<p class="muted">{% if results|length >= limit %}{% blocktranslate %}Showing the newest {{ limit }} matches.{% endblocktranslate %}{% else %}{% blocktranslate count n=results|length %}{{ n }} match{% plural %}{{ n }} matches{% endblocktranslate %}{% endif %}</p>
<ul class="hits">
  {% for r in results %}{% with hit=r.hit %}
  <li class="card hit{% if hit.screenshot_id %} has-thumb{% endif %}">
    {% if hit.screenshot_id %}
    <a class="hit-thumb" href="{% url 'dashboard:screenshot_media' hit.screenshot_id %}?open=1" data-lightbox data-caption="{{ hit.at|date:'j M Y, H:i' }}">
      <img src="{% url 'dashboard:screenshot_media' hit.screenshot_id %}?size=thumb" loading="lazy" decoding="async" width="320" height="200" alt="{% translate 'Screenshot nearest to this match' %}">
    </a>
    {% endif %}
    <div class="hit-body">
      <div class="hit-meta">
        <span class="badge">{% if hit.kind == "keys" %}{% translate "Typed" %}{% else %}{% translate "On screen" %}{% endif %}</span>
        <strong>{{ r.employee_name|default:_("Unmapped user") }}</strong>
        <time datetime="{{ hit.at|date:'c' }}">{{ hit.at|date:"j M Y, H:i" }}</time>
      </div>
      {% if hit.kind == "keys" and hit.app %}<p class="hit-window muted">{{ hit.app }}{% if hit.title %} — {{ hit.title }}{% endif %}</p>{% endif %}
      <p class="hit-snippet">{{ hit.snippet|snippet }}</p>
      {% if hit.video_segment_id and hit.employee_id %}
      <a class="btn" href="{% url 'dashboard:employee_recordings' hit.employee_id %}?segment={{ hit.video_segment_id }}&amp;t={{ r.video_t }}">{% translate "Jump to video" %}</a>
      {% endif %}
    </div>
  </li>
  {% endwith %}{% endfor %}
</ul>
{% include "dashboard/partials/lightbox.html" %}
{% else %}
<p class="empty">{% translate "No matches." %}</p>
{% endif %}
{% else %}
<p class="empty">{% translate "Search what employees typed and what was on their screens." %}</p>
{% endif %}
{% endblock %}
```

- [ ] **Step 9: Add Search to the sidebar**

In `server/dashboard/templates/dashboard/app.html`, replace the `<nav class="nav" …>…</nav>` element with:

```django
    <nav class="nav" aria-label="{% translate 'Main' %}">
      <a href="{% url 'dashboard:overview' %}"{% if nav == "overview" %} aria-current="page"{% endif %}>{% translate "Overview" %}</a>
      <a href="{% url 'dashboard:employees' %}"{% if nav == "employees" %} aria-current="page"{% endif %}>{% translate "Employees" %}</a>
      <a href="{% url 'dashboard:search' %}"{% if nav == "search" %} aria-current="page"{% endif %}>{% translate "Search" %}</a>
    </nav>
```

- [ ] **Step 10: Add the styles**

Append to `server/dashboard/static/dashboard/argus.css`:

```css

/* Plan 4b. Search: the form flows from one column on phones to a row on wide screens; hits are cards
   with an optional thumbnail beside them on desktop. */
.search-form { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 11rem), 1fr)); gap: 0 0.75rem; align-items: end; }
.search-form .search-q { grid-column: 1 / -1; }
.form-actions { display: flex; flex-wrap: wrap; gap: 0.5rem; padding-bottom: 1rem; }
.help { font-size: 0.8125rem; }
.hits { display: grid; gap: 0.75rem; margin: 0 0 1rem; padding: 0; list-style: none; }
.hit { display: grid; gap: 0.75rem; }
.hit-thumb { display: block; overflow: hidden; border: 1px solid var(--border); border-radius: var(--radius-sm); }
.hit-thumb img { display: block; width: 100%; height: auto; aspect-ratio: 16 / 10; object-fit: cover; background: var(--surface-2); }
.hit-body { display: grid; gap: 0.375rem; min-width: 0; justify-items: start; }
.hit-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 0.25rem 0.5rem; }
.hit-meta time { color: var(--muted); font-size: 0.875rem; font-variant-numeric: tabular-nums; }
.hit-window, .hit-snippet { margin: 0; overflow-wrap: anywhere; }
.hit-snippet mark { padding: 0 0.125rem; border-radius: 3px; background: color-mix(in srgb, var(--idle) 40%, transparent); color: inherit; }
@media (min-width: 768px) {
  .hit.has-thumb { grid-template-columns: minmax(0, 13rem) minmax(0, 1fr); align-items: start; }
}
```

- [ ] **Step 11: Add the page to the isolation suite**

In `server/dashboard/tests/test_isolation.py`, change `LIST_URLS` to:

```python
LIST_URLS = ["dashboard:overview", "dashboard:overview_partial", "dashboard:employees", "dashboard:search"]
```

(The search page lists the viewer's employees in its filter, so the list test checks scoping there.)

- [ ] **Step 12: Run the tests**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_search_page.py dashboard/tests/test_screenshots.py dashboard/tests/test_isolation.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: every test passes (10 search + 15 screenshots, which still find `<dialog class="lightbox" id="lightbox"`, + 55 isolation).

- [ ] **Step 13: Run the full suite.** Expected: 595 passed.

- [ ] **Step 14: Commit**

```bash
git add server/dashboard
git commit -m "feat(dashboard): search page with escaped highlights, thumbnails, jump-to-video and audit

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---
### Task 10: Alerts list, detail, acknowledge, bulk acknowledge, sidebar badge

- `/app/alerts`: filters for type, severity, acknowledged and employee; newest first; 50 per page (`Paginator`, `{% querystring %}` for page links). Rows are checkboxes in one POST form for bulk acknowledge.
- `/app/alerts/<pk>` (the URL alert emails already link to): the facts from `details`, the evidence screenshot thumbnail linking to the audited full view (`?open=1`), "Watch the recording at this moment" via `video_at(alert.session_id, alert.occurred_at)`, and an Acknowledge button.
- Acknowledge is a POST that sets `acknowledged_by` / `acknowledged_at` and writes one `alert_ack` audit row per alert actually changed. With `HX-Request` it returns just the status fragment; without, a 302 back to the detail.
- Scoping is the existing one: `Alert.EMPLOYEE_PATH = "employee"`, so a manager sees only alerts of employees in their departments, and alerts with no employee are hidden from managers. A foreign alert is a 404.
- The sidebar gets "Alerts" with a count of open (unacknowledged) alerts in the viewer's scope, from a lazy context processor (the count query runs only when the sidebar renders).

**Files:**
- Create: `server/dashboard/services/alerts.py`
- Create: `server/dashboard/views/alerts.py`
- Create: `server/dashboard/context_processors.py`
- Modify: `server/argus/settings.py`
- Modify: `server/dashboard/urls.py`
- Create: `server/dashboard/templates/dashboard/alerts/list.html`, `alerts/detail.html`, `alerts/_ack.html`
- Modify: `server/dashboard/templates/dashboard/app.html`, `server/dashboard/templates/dashboard/partials/overview_body.html`
- Modify: `server/dashboard/static/dashboard/argus.js`, `argus.css`
- Modify: `server/dashboard/tests/test_isolation.py`
- Test: `server/dashboard/tests/test_alerts_service.py`, `server/dashboard/tests/test_alerts_pages.py`

- [ ] **Step 1: Write the failing service tests** (`dashboard/tests/test_alerts_service.py`)

```python
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone

from alerts.models import Alert, AlertRule
from dashboard.services.alerts import AlertFilters, acknowledge, alert_facts, parse_alert_filters
from dashboard.tests.helpers import add_alert

T = AlertRule.Type


@pytest.mark.parametrize(
    "type_,details,expected",
    [
        (T.KEYWORD_SCREEN, {"keywords": ["salary", "bonus"], "snippet": "…salary…"},
         [("Keywords", "salary, bonus"), ("Text", "…salary…")]),
        (T.KEYWORD_KEYS, {"keywords": ["x"], "snippet": "x", "app": "a.exe", "title": "T", "url": ""},
         [("Keywords", "x"), ("Text", "x"), ("App", "a.exe"), ("Window", "T")]),
        (T.TAMPER, {"kind": "uninstall_attempt", "info": {}}, [("What happened", "Uninstall attempt")]),
        (T.TAMPER, {"kind": "weird"}, [("What happened", "weird")]),
        (T.DEVICE_OFFLINE, {"hostname": "PC-1", "last_seen": "2026-11-20T03:00:00+00:00", "user_logged_in": True},
         [("Last seen", "2026-11-20 09:00"), ("Someone was signed in", "Yes")]),
        (T.UNPRODUCTIVE_OVER, {"date": "2026-11-20", "unproductive_minutes": 75, "limit_minutes": 60},
         [("Day", "2026-11-20"), ("Unproductive time", "75 min"), ("Limit", "60 min")]),
    ],
)
def test_alert_facts(type_, details, expected):
    with timezone.override(ZoneInfo("Asia/Dhaka")):
        facts = alert_facts(SimpleNamespace(type=type_, details=details))
    assert [(str(label), text) for label, text in facts] == expected


def test_parse_alert_filters_drops_unknown_values():
    assert parse_alert_filters({"type": "tamper", "severity": "high", "ack": "no", "employee": "3"}, {3}) == AlertFilters(
        "tamper", "high", "no", 3
    )
    assert parse_alert_filters({"type": "x", "severity": "x", "ack": "x", "employee": "4"}, {3}) == AlertFilters()


@pytest.mark.django_db
def test_acknowledge_changes_only_open_alerts(world, company_admin):
    done = add_alert(world.rahim, acknowledged_at=timezone.now(), acknowledged_by=company_admin)
    open_alert = add_alert(world.rahim)
    changed = acknowledge(Alert.objects.filter(pk__in=[done.pk, open_alert.pk]), company_admin)
    assert changed == [open_alert.pk]
    open_alert.refresh_from_db()
    assert open_alert.acknowledged_by == company_admin and open_alert.acknowledged_at is not None
    assert acknowledge(Alert.objects.filter(pk=open_alert.pk), company_admin) == []
```

- [ ] **Step 2: Write the failing page tests** (`dashboard/tests/test_alerts_pages.py`)

```python
from datetime import date, timedelta

import pytest
from django.utils import timezone

from accounts.models import Role
from alerts.models import Alert, AlertRule, Severity
from audit.models import AuditLog
from dashboard.tests.helpers import add_alert, add_shot, add_video, local, login_as

pytestmark = pytest.mark.django_db
PAST = date(2026, 11, 20)
T = AlertRule.Type


@pytest.fixture
def manager(make_user, company, world):
    return make_user(Role.MANAGER, company, email="m@este.test", departments=[world.pharmacy])


def pks(client, query=""):
    return [a.pk for a in client.get(f"/app/alerts{query}").context["page"]]


def test_list_is_newest_first_and_paginated_at_50(admin_client, world):
    now = timezone.now()
    alerts = [add_alert(world.rahim, created_at=now - timedelta(minutes=i)) for i in range(51)]
    r = admin_client.get("/app/alerts")
    assert [a.pk for a in r.context["page"]] == [a.pk for a in alerts[:50]]
    assert r.context["page"].paginator.num_pages == 2
    assert 'href="?page=2" rel="next"' in r.content.decode()
    assert pks(admin_client, "?page=2") == [alerts[50].pk]


def test_filters_narrow_the_list(admin_client, company_admin, world):
    high = add_alert(world.rahim, type=T.TAMPER, severity=Severity.HIGH)
    low = add_alert(world.rahim, type=T.KEYWORD_KEYS, severity=Severity.LOW)
    done = add_alert(world.karim, type=T.TAMPER, acknowledged_at=timezone.now(), acknowledged_by=company_admin)
    assert set(pks(admin_client, "?type=tamper")) == {high.pk, done.pk}
    assert set(pks(admin_client, "?severity=low")) == {low.pk}
    assert set(pks(admin_client, "?ack=no")) == {high.pk, low.pk}
    assert set(pks(admin_client, "?ack=yes")) == {done.pk}
    assert set(pks(admin_client, f"?employee={world.karim.pk}")) == {done.pk}
    assert set(pks(admin_client, "?type=bogus&severity=bogus&ack=maybe&employee=abc")) == {high.pk, low.pk, done.pk}


def test_a_foreign_employee_filter_is_ignored(admin_client, world):
    own = add_alert(world.rahim)
    add_alert(world.outsider)
    assert pks(admin_client, f"?employee={world.outsider.pk}") == [own.pk]


def test_managers_see_their_departments_and_no_unmapped_alerts(client, manager, world, company):
    own = add_alert(world.rahim)
    add_alert(world.karim)
    add_alert(company=company, type=T.DEVICE_OFFLINE)  # PC offline with nobody signed in: no employee
    login_as(client, manager)
    assert pks(client) == [own.pk]


def test_admins_see_unmapped_alerts(admin_client, world, company):
    unmapped = add_alert(
        company=company, type=T.DEVICE_OFFLINE, device=world.karim.device,
        details={"hostname": "Karim-PC", "last_seen": "2026-11-20T03:00:00+00:00", "user_logged_in": False},
    )
    assert f'href="/app/alerts/{unmapped.pk}"' in admin_client.get("/app/alerts").content.decode()
    html = admin_client.get(f"/app/alerts/{unmapped.pk}").content.decode()
    assert "Unmapped user" in html and "Karim-PC" in html and "2026-11-20 09:00" in html


def test_detail_shows_facts_evidence_and_the_recording_link(admin_client, world):
    shot = add_shot(world.rahim, local(PAST, 9, 3))
    video = add_video(world.rahim, local(PAST, 9))
    alert = add_alert(
        world.rahim, type=T.KEYWORD_KEYS, occurred_at=local(PAST, 9, 2), evidence_screenshot=shot,
        details={"keywords": ["salary"], "snippet": "<b>salary</b> sheet", "app": "excel.exe", "title": "Pay.xlsx", "url": ""},
    )
    html = admin_client.get(f"/app/alerts/{alert.pk}").content.decode()
    assert "Keyword typed" in html and "excel.exe" in html and "Pay.xlsx" in html
    assert "&lt;b&gt;salary&lt;/b&gt; sheet" in html
    assert f'href="/app/media/screenshot/{shot.pk}?open=1" data-lightbox' in html
    assert f'src="/app/media/screenshot/{shot.pk}?size=thumb"' in html
    assert f'href="/app/employees/{world.rahim.pk}/recordings?segment={video.pk}&amp;t=120"' in html
    assert "20 Nov 2026, 09:02" in html
    assert f'hx-post="/app/alerts/{alert.pk}/ack"' in html


def test_no_recording_link_without_a_session(admin_client, world):
    alert = add_alert(
        world.rahim, type=T.UNPRODUCTIVE_OVER, session=None,
        details={"date": "2026-11-20", "unproductive_minutes": 75, "limit_minutes": 60},
    )
    html = admin_client.get(f"/app/alerts/{alert.pk}").content.decode()
    assert "Watch the recording" not in html and "75 min" in html and "60 min" in html


def test_acknowledge_sets_who_and_when_and_audits_once(admin_client, company_admin, world):
    alert = add_alert(world.rahim)
    r = admin_client.post(f"/app/alerts/{alert.pk}/ack")
    assert r.status_code == 302 and r.url == f"/app/alerts/{alert.pk}"
    alert.refresh_from_db()
    assert alert.acknowledged_by == company_admin and alert.acknowledged_at is not None
    admin_client.post(f"/app/alerts/{alert.pk}/ack")
    row = AuditLog.objects.get(action=AuditLog.Action.ALERT_ACK)
    assert row.user == company_admin and row.company == world.company and row.target == f"alert:{alert.pk}"


def test_htmx_acknowledge_returns_only_the_status_fragment(admin_client, world):
    alert = add_alert(world.rahim)
    r = admin_client.post(f"/app/alerts/{alert.pk}/ack", HTTP_HX_REQUEST="true")
    html = r.content.decode()
    assert r.status_code == 200 and "Acknowledged by admin@este.test" in html and "<html" not in html


def test_acknowledge_is_post_only(admin_client, world):
    assert admin_client.get(f"/app/alerts/{add_alert(world.rahim).pk}/ack").status_code == 405


def test_a_manager_acknowledges_in_scope_and_gets_404_outside(client, manager, world):
    own, other, foreign = add_alert(world.rahim), add_alert(world.karim), add_alert(world.outsider)
    login_as(client, manager)
    assert client.post(f"/app/alerts/{own.pk}/ack").status_code == 302
    assert client.post(f"/app/alerts/{other.pk}/ack").status_code == 404
    assert client.post(f"/app/alerts/{foreign.pk}/ack").status_code == 404
    assert Alert.objects.get(pk=own.pk).acknowledged_by == manager
    assert not Alert.objects.filter(pk__in=[other.pk, foreign.pk], acknowledged_at__isnull=False).exists()
    assert AuditLog.objects.filter(action=AuditLog.Action.ALERT_ACK).count() == 1


def test_bulk_acknowledge_touches_only_alerts_in_scope(client, manager, world):
    a, b = add_alert(world.rahim), add_alert(world.rahim)
    karim, foreign = add_alert(world.karim), add_alert(world.outsider)
    login_as(client, manager)
    r = client.post("/app/alerts/ack", {"ids": [a.pk, b.pk, karim.pk, foreign.pk, "x"], "query": "ack=no&page=1"})
    assert r.status_code == 302 and r.url == "/app/alerts?ack=no&page=1"
    assert set(Alert.objects.filter(acknowledged_at__isnull=False).values_list("pk", flat=True)) == {a.pk, b.pk}
    targets = set(AuditLog.objects.filter(action=AuditLog.Action.ALERT_ACK).values_list("target", flat=True))
    assert targets == {f"alert:{a.pk}", f"alert:{b.pk}"}


def test_bulk_acknowledge_skips_alerts_already_acknowledged(admin_client, company_admin, world):
    done = add_alert(world.rahim, acknowledged_at=timezone.now(), acknowledged_by=company_admin)
    assert admin_client.post("/app/alerts/ack", {"ids": [done.pk]}).url == "/app/alerts"
    assert not AuditLog.objects.filter(action=AuditLog.Action.ALERT_ACK).exists()


def test_sidebar_counts_open_alerts_in_scope(admin_client, client, manager, company_admin, world):
    add_alert(world.rahim)
    add_alert(world.karim)
    add_alert(world.outsider)
    add_alert(world.rahim, acknowledged_at=timezone.now(), acknowledged_by=company_admin)
    badge = '<span class="count">{}<span class="visually-hidden"> unacknowledged</span></span>'
    assert badge.format(2) in admin_client.get("/app/").content.decode()
    login_as(client, manager)
    assert badge.format(1) in client.get("/app/employees").content.decode()


def test_sidebar_has_alerts_without_a_count_when_nothing_is_open(admin_client, world):
    html = admin_client.get("/app/").content.decode()
    assert '<a href="/app/alerts">Alerts</a>' in html and 'class="count"' not in html


def test_overview_alerts_link_to_their_detail(admin_client, world):
    alert = add_alert(world.rahim)
    html = admin_client.get("/app/").content.decode()
    assert f'<a class="cell-link" href="/app/alerts/{alert.pk}">Agent tampering</a>' in html
```

- [ ] **Step 3: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_alerts_service.py dashboard/tests/test_alerts_pages.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'dashboard.services.alerts'`.

- [ ] **Step 4: Implement the service** (`dashboard/services/alerts.py`)

```python
"""Alerts pages: list filters, acknowledging, and what the detail page shows."""
from dataclasses import dataclass
from datetime import datetime

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from alerts.models import AlertRule, Severity
from capture.queries import video_at
from monitoring.models import TamperEvent

PAGE_SIZE = 50
ACK_FILTERS = ("no", "yes")  # not acknowledged / acknowledged; "" is both


@dataclass(frozen=True)
class AlertFilters:
    type: str = ""
    severity: str = ""
    ack: str = ""
    employee_id: int | None = None


def parse_alert_filters(params, employee_ids):
    """Filters from GET params. Unknown values and employees outside `employee_ids` mean "all"."""
    try:
        employee_id = int(params.get("employee"))
    except (TypeError, ValueError):
        employee_id = None
    rule_type, severity, ack = params.get("type", ""), params.get("severity", ""), params.get("ack", "")
    return AlertFilters(
        type=rule_type if rule_type in AlertRule.Type.values else "",
        severity=severity if severity in Severity.values else "",
        ack=ack if ack in ACK_FILTERS else "",
        employee_id=employee_id if employee_id in employee_ids else None,
    )


def filter_alerts(alerts, filters):
    """Already-scoped alerts narrowed by `filters`, newest first."""
    if filters.type:
        alerts = alerts.filter(type=filters.type)
    if filters.severity:
        alerts = alerts.filter(severity=filters.severity)
    if filters.ack == "no":
        alerts = alerts.filter(acknowledged_at__isnull=True)
    elif filters.ack == "yes":
        alerts = alerts.filter(acknowledged_at__isnull=False)
    if filters.employee_id is not None:
        alerts = alerts.filter(employee_id=filters.employee_id)
    return alerts.select_related("employee", "acknowledged_by").order_by("-created_at", "-pk")


def acknowledge(alerts, user, now=None):
    """Acknowledge the open alerts in `alerts` (already scoped) as `user`. Returns the pks that changed,
    so each is audited once; acknowledging again changes nothing. Rows are locked, so two people
    acknowledging at once cannot both count the same alert."""
    now = now or timezone.now()
    with transaction.atomic():
        pending = [a.pk for a in alerts.filter(acknowledged_at__isnull=True).select_for_update(of=("self",)).only("pk")]
        if pending:
            alerts.filter(pk__in=pending).update(acknowledged_by=user, acknowledged_at=now)
    return pending


def recording_for(alert):
    """(segment pk, whole seconds) of the recording at the alert's moment in its Windows session, or None."""
    if alert.session_id is None or alert.employee_id is None:
        return None
    pk, offset = video_at(alert.session_id, alert.occurred_at)
    return None if pk is None else (pk, int(offset))


def _local(value):
    """An ISO timestamp from `details`, shown in the active (company) time zone."""
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return value or ""
    if timezone.is_naive(moment):
        return value
    return timezone.localtime(moment).strftime("%Y-%m-%d %H:%M")


def alert_facts(alert):
    """(label, text) rows for the detail page, from the alert's details. Templates show the text escaped."""
    d = alert.details or {}
    t = AlertRule.Type
    if alert.type in (t.KEYWORD_SCREEN, t.KEYWORD_KEYS):
        facts = [(_("Keywords"), ", ".join(d.get("keywords") or [])), (_("Text"), d.get("snippet", ""))]
        if alert.type == t.KEYWORD_KEYS:
            facts += [(_("App"), d.get("app", "")), (_("Window"), d.get("title", "")), (_("Address"), d.get("url", ""))]
    elif alert.type == t.TAMPER:
        kind = d.get("kind", "")
        facts = [(_("What happened"), TamperEvent.Kind(kind).label if kind in TamperEvent.Kind.values else kind)]
    elif alert.type == t.DEVICE_OFFLINE:
        facts = [
            (_("Last seen"), _local(d.get("last_seen"))),
            (_("Someone was signed in"), _("Yes") if d.get("user_logged_in") else _("No")),
        ]
    elif alert.type == t.UNPRODUCTIVE_OVER:
        facts = [
            (_("Day"), d.get("date", "")),
            (_("Unproductive time"), _("%(n)s min") % {"n": d.get("unproductive_minutes", "?")}),
            (_("Limit"), _("%(n)s min") % {"n": d.get("limit_minutes", "?")}),
        ]
    else:
        facts = []
    return [(label, str(text)) for label, text in facts if text not in ("", None)]
```

- [ ] **Step 5: Write the views** (`dashboard/views/alerts.py`)

```python
from django.contrib import messages
from django.core.paginator import Paginator
from django.http import QueryDict
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import ngettext
from django.views.decorators.http import require_GET, require_POST

from alerts.models import Alert, AlertRule, Severity
from audit.log import audit
from audit.models import AuditLog
from dashboard.scoping import get_scoped_or_404, scoped
from dashboard.services.alerts import (
    PAGE_SIZE,
    acknowledge,
    alert_facts,
    filter_alerts,
    parse_alert_filters,
    recording_for,
)
from monitoring.models import Employee


def _alerts(request):
    return scoped(Alert.objects.all(), request)


@require_GET
def alert_list(request):
    employees = list(scoped(Employee.objects.all(), request).order_by("name"))
    filters = parse_alert_filters(request.GET, {e.pk for e in employees})
    page = Paginator(filter_alerts(_alerts(request), filters), PAGE_SIZE).get_page(request.GET.get("page"))
    context = {
        "nav": "alerts",
        "page": page,
        "filters": filters,
        "employees": employees,
        "types": AlertRule.Type.choices,
        "severities": Severity.choices,
    }
    return render(request, "dashboard/alerts/list.html", context)


@require_POST
def alerts_bulk_ack(request):
    """Acknowledge the ticked alerts. Ids outside the viewer's scope are ignored."""
    ids = [int(v) for v in request.POST.getlist("ids")[:PAGE_SIZE] if v.isdigit()]
    done = acknowledge(_alerts(request).filter(pk__in=ids), request.user)
    for pk in done:
        audit(request, AuditLog.Action.ALERT_ACK, target=f"alert:{pk}", bulk=True)
    if done:
        messages.success(
            request, ngettext("%(n)d alert acknowledged.", "%(n)d alerts acknowledged.", len(done)) % {"n": len(done)}
        )
    query = QueryDict(request.POST.get("query", "")).urlencode()
    url = reverse("dashboard:alerts")
    return redirect(f"{url}?{query}" if query else url)


@require_GET
def alert_detail(request, pk):
    alert = get_scoped_or_404(
        Alert.objects.select_related("employee", "device", "rule", "acknowledged_by"), request, pk=pk
    )
    context = {"nav": "alerts", "alert": alert, "facts": alert_facts(alert), "recording": recording_for(alert)}
    return render(request, "dashboard/alerts/detail.html", context)


@require_POST
def alert_ack(request, pk):
    """Acknowledge one alert. htmx gets the status fragment; a plain form post goes back to the detail."""
    alerts = _alerts(request)
    alert = get_scoped_or_404(Alert.objects.all(), request, pk=pk)
    if acknowledge(alerts.filter(pk=alert.pk), request.user):
        audit(request, AuditLog.Action.ALERT_ACK, target=f"alert:{alert.pk}")
    if request.headers.get("HX-Request"):
        alert = alerts.select_related("acknowledged_by").get(pk=alert.pk)
        return render(request, "dashboard/alerts/_ack.html", {"alert": alert})
    return redirect("dashboard:alert_detail", pk=alert.pk)
```

- [ ] **Step 6: Add the context processor** (`dashboard/context_processors.py`)

```python
from alerts.models import Alert
from dashboard.scoping import scoped


def nav(request):
    """Sidebar numbers. `nav_open_alerts` is a callable, so the count query runs only when a template
    shows it (app pages), never on sign-in pages, which have no request.company."""
    if getattr(request, "company", None) is None:
        return {}
    return {"nav_open_alerts": lambda: scoped(Alert.objects.filter(acknowledged_at__isnull=True), request).count()}
```

In `server/argus/settings.py`, change the `context_processors` list to:

```python
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "dashboard.context_processors.nav",
            ],
```

- [ ] **Step 7: Add the URLs**

In `server/dashboard/urls.py`, change the views import to:

```python
from dashboard.views import alerts, auth, company, employees, media, overview, recordings, search, twofactor
```

and add after the `search` line:

```python
    path("alerts", alerts.alert_list, name="alerts"),
    path("alerts/ack", alerts.alerts_bulk_ack, name="alerts_bulk_ack"),
    path("alerts/<int:pk>", alerts.alert_detail, name="alert_detail"),
    path("alerts/<int:pk>/ack", alerts.alert_ack, name="alert_ack"),
```

- [ ] **Step 8: Write the list template** (`dashboard/templates/dashboard/alerts/list.html`)

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "Alerts" %} · Argus{% endblock %}
{% block content %}
<div class="page-head">
  <h1>{% translate "Alerts" %}</h1>
</div>
<form class="card section filters" method="get" action="{% url 'dashboard:alerts' %}">
  <div class="field">
    <label for="f-type">{% translate "Type" %}</label>
    <select id="f-type" name="type">
      <option value="">{% translate "All types" %}</option>
      {% for value, label in types %}<option value="{{ value }}"{% if value == filters.type %} selected{% endif %}>{{ label }}</option>{% endfor %}
    </select>
  </div>
  <div class="field">
    <label for="f-severity">{% translate "Severity" %}</label>
    <select id="f-severity" name="severity">
      <option value="">{% translate "All severities" %}</option>
      {% for value, label in severities %}<option value="{{ value }}"{% if value == filters.severity %} selected{% endif %}>{{ label }}</option>{% endfor %}
    </select>
  </div>
  <div class="field">
    <label for="f-ack">{% translate "Status" %}</label>
    <select id="f-ack" name="ack">
      <option value="">{% translate "All" %}</option>
      <option value="no"{% if filters.ack == "no" %} selected{% endif %}>{% translate "Not acknowledged" %}</option>
      <option value="yes"{% if filters.ack == "yes" %} selected{% endif %}>{% translate "Acknowledged" %}</option>
    </select>
  </div>
  <div class="field">
    <label for="f-employee">{% translate "Employee" %}</label>
    <select id="f-employee" name="employee">
      <option value="">{% translate "All employees" %}</option>
      {% for e in employees %}<option value="{{ e.pk }}"{% if e.pk == filters.employee_id %} selected{% endif %}>{{ e.name }}</option>{% endfor %}
    </select>
  </div>
  <div class="form-actions"><button class="btn" type="submit">{% translate "Filter" %}</button></div>
</form>
{% if page.object_list %}
<form method="post" action="{% url 'dashboard:alerts_bulk_ack' %}">
  {% csrf_token %}
  <input type="hidden" name="query" value="{{ request.GET.urlencode }}">
  <div class="bulk-bar">
    <label class="check"><input type="checkbox" data-check-all> {% translate "Select all on this page" %}</label>
    <button class="btn btn-primary" type="submit">{% translate "Acknowledge selected" %}</button>
  </div>
  <table class="table stack">
    <thead>
      <tr>
        <th scope="col"><span class="visually-hidden">{% translate "Select" %}</span></th>
        <th scope="col">{% translate "When" %}</th>
        <th scope="col">{% translate "Alert" %}</th>
        <th scope="col">{% translate "Employee" %}</th>
        <th scope="col">{% translate "Severity" %}</th>
        <th scope="col">{% translate "Status" %}</th>
      </tr>
    </thead>
    <tbody>
      {% for alert in page %}
      <tr>
        <td data-label="{% translate 'Select' %}">{% if not alert.acknowledged_at %}<label class="check"><input type="checkbox" name="ids" value="{{ alert.pk }}"><span class="visually-hidden">{% blocktranslate with pk=alert.pk %}Select alert {{ pk }}{% endblocktranslate %}</span></label>{% endif %}</td>
        <td data-label="{% translate 'When' %}">{{ alert.created_at|date:"j M, H:i" }}</td>
        <td data-label="{% translate 'Alert' %}"><a class="cell-link" href="{% url 'dashboard:alert_detail' alert.pk %}">{{ alert.get_type_display }}</a></td>
        <td data-label="{% translate 'Employee' %}">{{ alert.employee.name|default:"—" }}</td>
        <td data-label="{% translate 'Severity' %}"><span class="badge sev sev-{{ alert.severity }}"><span class="swatch" aria-hidden="true"></span>{{ alert.get_severity_display }}</span></td>
        <td data-label="{% translate 'Status' %}">{% if alert.acknowledged_at %}{% translate "Acknowledged" %}{% else %}<strong>{% translate "Open" %}</strong>{% endif %}</td>
      </tr>
      {% endfor %}
    </tbody>
  </table>
</form>
{% if page.has_other_pages %}
<nav class="pager" aria-label="{% translate 'Pages' %}">
  {% if page.has_previous %}<a class="btn" href="{% querystring page=page.previous_page_number %}" rel="prev">‹ {% translate "Newer" %}</a>{% endif %}
  <span class="muted">{% blocktranslate with n=page.number total=page.paginator.num_pages %}Page {{ n }} of {{ total }}{% endblocktranslate %}</span>
  {% if page.has_next %}<a class="btn" href="{% querystring page=page.next_page_number %}" rel="next">{% translate "Older" %} ›</a>{% endif %}
</nav>
{% endif %}
{% else %}
<p class="empty">{% translate "No alerts match." %}</p>
{% endif %}
{% endblock %}
```

- [ ] **Step 9: Write the detail templates**

`dashboard/templates/dashboard/alerts/_ack.html`:

```django
{% load i18n %}
{% if alert.acknowledged_at %}
<p class="ack-done"><span class="dot dot-online" aria-hidden="true"></span>{% blocktranslate trimmed with who=alert.acknowledged_by.email|default:_("a removed user") when=alert.acknowledged_at|date:"j M Y, H:i" %}Acknowledged by {{ who }} on {{ when }}.{% endblocktranslate %}</p>
{% else %}
<form method="post" action="{% url 'dashboard:alert_ack' alert.pk %}" hx-post="{% url 'dashboard:alert_ack' alert.pk %}" hx-target="#ack-box" hx-swap="innerHTML">
  {% csrf_token %}
  <p class="muted">{% translate "Not acknowledged yet." %}</p>
  <button class="btn btn-primary" type="submit">{% translate "Acknowledge" %}</button>
</form>
{% endif %}
```

`dashboard/templates/dashboard/alerts/detail.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{{ alert.get_type_display }} · Argus{% endblock %}
{% block content %}
<p><a class="back" href="{% url 'dashboard:alerts' %}">‹ {% translate "All alerts" %}</a></p>
<div class="page-head">
  <h1>{{ alert.get_type_display }}</h1>
  <span class="badge sev sev-{{ alert.severity }}"><span class="swatch" aria-hidden="true"></span>{{ alert.get_severity_display }}</span>
</div>
<div class="grid grid-2 section">
  <section class="card" aria-labelledby="h-what">
    <h2 id="h-what">{% translate "What happened" %}</h2>
    <dl class="facts">
      <dt>{% translate "When" %}</dt><dd>{{ alert.occurred_at|date:"j M Y, H:i" }}</dd>
      <dt>{% translate "Noticed" %}</dt><dd>{{ alert.created_at|date:"j M Y, H:i" }}</dd>
      <dt>{% translate "Employee" %}</dt>
      <dd>{% if alert.employee %}<a href="{% url 'dashboard:employee_timeline' alert.employee.pk %}?date={{ alert.occurred_at|date:'Y-m-d' }}">{{ alert.employee.name }}</a>{% else %}{% translate "Unmapped user" %}{% endif %}</dd>
      {% if alert.device %}<dt>{% translate "PC" %}</dt><dd>{{ alert.device.hostname }}</dd>{% endif %}
      <dt>{% translate "Rule" %}</dt><dd>{{ alert.rule.name|default:_("(deleted rule)") }}</dd>
      {% for label, text in facts %}<dt>{{ label }}</dt><dd class="fact-text">{{ text }}</dd>{% endfor %}
    </dl>
  </section>
  <section class="card" aria-labelledby="h-evidence">
    <h2 id="h-evidence">{% translate "Evidence" %}</h2>
    {% if alert.evidence_screenshot_id %}
    <a class="evidence" href="{% url 'dashboard:screenshot_media' alert.evidence_screenshot_id %}?open=1" data-lightbox data-caption="{{ alert.occurred_at|date:'j M Y, H:i' }}">
      <img src="{% url 'dashboard:screenshot_media' alert.evidence_screenshot_id %}?size=thumb" loading="lazy" decoding="async" width="320" height="200" alt="{% translate 'Screenshot taken nearest the alert' %}">
    </a>
    {% else %}
    <p class="empty">{% translate "No screenshot near this moment." %}</p>
    {% endif %}
    {% if recording %}
    <a class="btn" href="{% url 'dashboard:employee_recordings' alert.employee_id %}?segment={{ recording.0 }}&amp;t={{ recording.1 }}">{% translate "Watch the recording at this moment" %}</a>
    {% endif %}
  </section>
</div>
<section class="card section" aria-labelledby="h-ack">
  <h2 id="h-ack">{% translate "Status" %}</h2>
  <div id="ack-box">{% include "dashboard/alerts/_ack.html" %}</div>
</section>
{% include "dashboard/partials/lightbox.html" %}
{% endblock %}
```

- [ ] **Step 10: Sidebar entry, badge and messages**

In `server/dashboard/templates/dashboard/app.html`, replace the `<nav class="nav" …>…</nav>` element with:

```django
    <nav class="nav" aria-label="{% translate 'Main' %}">
      <a href="{% url 'dashboard:overview' %}"{% if nav == "overview" %} aria-current="page"{% endif %}>{% translate "Overview" %}</a>
      <a href="{% url 'dashboard:employees' %}"{% if nav == "employees" %} aria-current="page"{% endif %}>{% translate "Employees" %}</a>
      <a href="{% url 'dashboard:search' %}"{% if nav == "search" %} aria-current="page"{% endif %}>{% translate "Search" %}</a>
      <a href="{% url 'dashboard:alerts' %}"{% if nav == "alerts" %} aria-current="page"{% endif %}>{% translate "Alerts" %}{% with open_alerts=nav_open_alerts %}{% if open_alerts %} <span class="count">{{ open_alerts }}<span class="visually-hidden"> {% translate "unacknowledged" %}</span></span>{% endif %}{% endwith %}</a>
    </nav>
```

and replace the `<main …>…</main>` element with:

```django
  <main class="main" id="main">
    {% if messages %}
    <ul class="messages" role="status">
      {% for message in messages %}<li>{{ message }}</li>{% endfor %}
    </ul>
    {% endif %}
    {% block content %}{% endblock %}
  </main>
```

- [ ] **Step 11: Link overview alerts to their detail**

In `server/dashboard/templates/dashboard/partials/overview_body.html`, replace

```django
        <td data-label="{% translate 'Alert' %}">{{ alert.get_type_display }}</td>
```

with

```django
        <td data-label="{% translate 'Alert' %}"><a class="cell-link" href="{% url 'dashboard:alert_detail' alert.pk %}">{{ alert.get_type_display }}</a></td>
```

- [ ] **Step 12: Select-all on the list**

In `server/dashboard/static/dashboard/argus.js`, replace the whole `document.addEventListener("change", …)` handler with:

```javascript
  document.addEventListener("change", function (event) {
    var input = event.target;
    if (input.matches("[data-autosubmit]") && input.form && input.value) {
      input.form.requestSubmit();
      return;
    }
    // Alerts list: "select all on this page" ticks every alert checkbox in the same form.
    if (input.matches("[data-check-all]") && input.form) {
      Array.prototype.forEach.call(input.form.querySelectorAll('input[type="checkbox"][name="ids"]'), function (box) {
        box.checked = input.checked;
      });
    }
  });
```

- [ ] **Step 13: Add the styles**

Append to `server/dashboard/static/dashboard/argus.css`:

```css

/* Plan 4b. Alerts: filters, the bulk bar, checkbox tap targets, the pager, fact lists, the sidebar count,
   and flash messages. */
.filters { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 11rem), 1fr)); gap: 0 0.75rem; align-items: end; }
.bulk-bar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 0.5rem; margin-bottom: 0.5rem; }
.check { display: inline-flex; align-items: center; gap: 0.5rem; min-width: var(--tap); min-height: var(--tap); cursor: pointer; }
.check input { width: 1.25rem; height: 1.25rem; margin: 0; accent-color: var(--accent); }
.pager { display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 0.75rem; margin: 1rem 0; }
.back { display: inline-flex; align-items: center; min-height: var(--tap); }
.facts { display: grid; grid-template-columns: minmax(0, 1fr); gap: 0.125rem; margin: 0; }
.facts dt { margin-top: 0.5rem; color: var(--muted); font-size: 0.8125rem; }
.facts dd { margin: 0; overflow-wrap: anywhere; }
.fact-text { white-space: pre-wrap; }
.evidence { display: block; margin-bottom: 0.75rem; overflow: hidden; border: 1px solid var(--border); border-radius: var(--radius-sm); }
.evidence img { display: block; width: 100%; height: auto; aspect-ratio: 16 / 10; object-fit: cover; background: var(--surface-2); }
.ack-done { display: flex; align-items: center; gap: 0.5rem; margin: 0; }
.nav .count { margin-left: auto; padding: 0 0.5rem; border-radius: 999px; background: var(--danger); color: var(--surface); font-size: 0.75rem; font-weight: 700; line-height: 1.5rem; }
.messages { margin: 0 0 1rem; padding: 0; list-style: none; }
.messages li { padding: 0.625rem 0.875rem; border-radius: var(--radius-sm); background: color-mix(in srgb, var(--productive) 14%, transparent); }
@media (min-width: 768px) {
  .facts { grid-template-columns: minmax(0, 10rem) minmax(0, 1fr); gap: 0.5rem 1rem; }
  .facts dt { margin-top: 0; }
}
```

- [ ] **Step 14: Add the URLs to the isolation suite**

In `server/dashboard/tests/test_isolation.py`:

Change the helpers import to:

```python
from dashboard.tests.helpers import add_alert, add_shot, add_video, login_as
```

and add `from alerts.models import Alert` to the imports (after `from accounts.models import Role`).

Add this builder below `recording_events_url`:

```python
def alert_url(name):
    """build(employee) for a URL about a fresh alert of that employee."""
    return lambda employee: reverse(name, args=[add_alert(employee).pk])
```

Add to the end of `OBJECT_URLS`:

```python
    "dashboard:alert_detail": ("get", alert_url("dashboard:alert_detail"), 200),
    "dashboard:alert_ack": ("post", alert_url("dashboard:alert_ack"), 302),
```

Change `LIST_URLS` to:

```python
LIST_URLS = [
    "dashboard:overview", "dashboard:overview_partial", "dashboard:employees", "dashboard:search", "dashboard:alerts",
]
```

Change `SPECIAL_URLS` to:

```python
# URLs with their own scoping tests: bulk acknowledge is covered by test_alerts_pages.py
# (test_bulk_acknowledge_touches_only_alerts_in_scope) and by the anonymous test at the end of this file.
SPECIAL_URLS = {"dashboard:alerts_bulk_ack"}
```

and append this test at the end of the file:

```python
def test_anonymous_bulk_acknowledge_is_sent_to_sign_in(client, world):
    r = client.post(reverse("dashboard:alerts_bulk_ack"), {"ids": [add_alert(world.rahim).pk]})
    assert r.status_code == 302 and r.url.startswith("/app/login?next=")
    assert not Alert.objects.filter(acknowledged_at__isnull=False).exists()
```

- [ ] **Step 15: Run the tests**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_alerts_service.py dashboard/tests/test_alerts_pages.py dashboard/tests/test_isolation.py dashboard/tests/test_overview_page.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: every test passes (8 service + 16 pages + 66 isolation + the existing overview tests).

- [ ] **Step 16: Run the full suite.** Expected: 630 passed.

- [ ] **Step 17: Commit**

```bash
git add server/argus/settings.py server/dashboard
git commit -m "feat(dashboard): alerts list, detail, acknowledge and bulk acknowledge; sidebar open-alert count

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 11: Alert rules editor

`/app/alerts/rules` (company admins and super admins working in a company; managers get 404): list, create, edit, turn on or off, delete. The form shows the fields of one rule type, taken from `alerts/params.py`: `minutes`, `only_open_session`, `kinds` (multi-select of `TamperEvent.Kind`), `keywords` (one per line). Every rule has a name, a severity, an active flag and `notify_emails` (one per line; empty means every company admin). Params are validated only by `normalize_params`, and emails by the model's own `AlertRule._clean_emails`; their `ValidationError` messages are shown on the matching fields. Every change writes an `alert_rule_change` audit row with `op` = `create` / `update` / `toggle` / `delete`.

**Files:**
- Modify: `server/dashboard/access.py`
- Create: `server/dashboard/services/alert_rules.py`
- Modify: `server/dashboard/forms.py`
- Create: `server/dashboard/views/alert_rules.py`
- Modify: `server/dashboard/views/alerts.py`
- Modify: `server/dashboard/urls.py`
- Create: `server/dashboard/templates/dashboard/alerts/rules.html`, `alerts/rule_type.html`, `alerts/rule_form.html`, `partials/field.html`
- Modify: `server/dashboard/templates/dashboard/alerts/list.html`
- Modify: `server/dashboard/static/dashboard/argus.js`, `argus.css`
- Modify: `server/dashboard/tests/test_isolation.py`
- Test: `server/dashboard/tests/test_alert_rules_service.py`, `server/dashboard/tests/test_alert_rules.py`

- [ ] **Step 1: Write the failing service tests** (`dashboard/tests/test_alert_rules_service.py`)

```python
import pytest

from alerts.models import AlertRule
from alerts.params import SCHEMAS, normalize_params
from dashboard.services.alert_rules import PARAM_FIELDS, initial_for, lines, params_from_form


def test_param_fields_cover_every_rule_type():
    assert set(PARAM_FIELDS) == set(SCHEMAS) == set(AlertRule.Type.values)


@pytest.mark.parametrize("rule_type", AlertRule.Type.values)
def test_param_fields_match_the_schema(rule_type):
    sample = {"keywords": ["x"]} if "keywords" in PARAM_FIELDS[rule_type] else {}
    assert set(normalize_params(rule_type, sample)) == set(PARAM_FIELDS[rule_type])


def test_lines_drops_blank_lines_and_trims():
    assert lines(" a \n\n b\r\n") == ["a", "b"]
    assert lines(None) == []


def test_params_from_form():
    assert params_from_form("unproductive_over", {"minutes": None}) == {}
    assert params_from_form("device_offline", {"minutes": 15, "only_open_session": False}) == {
        "minutes": 15, "only_open_session": False,
    }
    assert params_from_form("tamper", {"kinds": ("clock_changed",)}) == {"kinds": ["clock_changed"]}
    assert params_from_form("keyword_keys", {"keywords": "a\n\n b "}) == {"keywords": ["a", "b"]}


def test_initial_for_a_new_rule_uses_the_type_defaults():
    assert initial_for("device_offline") == {"minutes": 10, "only_open_session": True}
    assert initial_for("keyword_keys") == {}
```

- [ ] **Step 2: Write the failing page tests** (`dashboard/tests/test_alert_rules.py`)

```python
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
```

- [ ] **Step 3: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_alert_rules_service.py dashboard/tests/test_alert_rules.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'dashboard.services.alert_rules'`.

- [ ] **Step 4: Add the admin-only decorator**

In `server/dashboard/access.py`, add these imports directly below the module docstring:

```python
from functools import wraps

from django.http import Http404

from accounts.models import Role
```

and append at the end of the file:

```python
def is_company_admin(user):
    """Company admins, and super admins working in a company. Managers are not."""
    return getattr(user, "role", None) in (Role.COMPANY_ADMIN, Role.SUPER_ADMIN)


def company_admin_only(view):
    """A normal decorator, not a marker: anyone else gets a 404, like any object outside their scope."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not is_company_admin(request.user):
            raise Http404
        return view(request, *args, **kwargs)

    return wrapper
```

- [ ] **Step 5: Implement the service** (`dashboard/services/alert_rules.py`)

```python
"""Alert rules editor: the form fields of each rule type, and turning a form into AlertRule params.

alerts.params.normalize_params stays the only validator of params; this module only shapes the input.
"""
from django.core.exceptions import ValidationError

from alerts.params import normalize_params

# Form fields per rule type. Each name is a key of that type's params in alerts/params.py.
PARAM_FIELDS = {
    "device_offline": ("minutes", "only_open_session"),
    "tamper": ("kinds",),
    "unproductive_over": ("minutes",),
    "keyword_screen": ("keywords",),
    "keyword_keys": ("keywords",),
}
ALL_PARAM_FIELDS = ("minutes", "only_open_session", "kinds", "keywords")


def lines(text):
    """The non-blank lines of a textarea, trimmed."""
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


def params_from_form(rule_type, cleaned):
    """The params to give normalize_params(). A blank `minutes` is left out, so the type's default applies."""
    params = {}
    for name in PARAM_FIELDS[rule_type]:
        value = cleaned.get(name)
        if name == "minutes":
            if value is not None:
                params[name] = value
        elif name == "keywords":
            params[name] = lines(value)
        elif name == "kinds":
            params[name] = list(value or [])
        else:
            params[name] = bool(value)
    return params


def default_params(rule_type):
    try:
        return normalize_params(rule_type, {})
    except ValidationError:
        return {}  # keyword rules have no default keywords


def initial_for(rule_type, rule=None):
    """Form initial values: the rule's own, or the type's defaults for a new rule."""
    params = rule.params if rule is not None else default_params(rule_type)
    initial = {name: params[name] for name in PARAM_FIELDS[rule_type] if name in params}
    if "keywords" in initial:
        initial["keywords"] = "\n".join(initial["keywords"])
    if rule is not None:
        initial.update(
            name=rule.name, severity=rule.severity, active=rule.active, notify_emails="\n".join(rule.notify_emails)
        )
    return initial


def save_rule(rule, cleaned):
    """Copy a valid AlertRuleForm onto `rule` (its company and type already set) and save it."""
    rule.name = cleaned["name"]
    rule.severity = cleaned["severity"]
    rule.active = cleaned["active"]
    rule.params = cleaned["params"]
    rule.notify_emails = cleaned["emails"]
    rule.save()
    return rule
```

- [ ] **Step 6: Add the form**

In `server/dashboard/forms.py`, replace the imports with:

```python
from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from accounts.usernames import canonical_email
from alerts.models import AlertRule, Severity
from alerts.params import normalize_params
from dashboard.services.alert_rules import ALL_PARAM_FIELDS, PARAM_FIELDS, lines, params_from_form
from monitoring.models import TamperEvent
```

and append:

```python
MINUTES_LABELS = {
    "device_offline": _("Alert when the PC has been offline for (minutes)"),
    "unproductive_over": _("Alert when today's unproductive time passes (minutes)"),
}


class AlertRuleForm(forms.Form):
    """The fields of one rule type. Params are validated by alerts.params.normalize_params and emails by
    AlertRule._clean_emails, the same checks AlertRule.save() runs; their messages land on the fields."""

    name = forms.CharField(label=_("Name"), max_length=120)
    severity = forms.ChoiceField(label=_("Severity"), choices=Severity.choices, initial=Severity.MEDIUM)
    minutes = forms.IntegerField(label=_("Minutes"), required=False, widget=forms.NumberInput(attrs={"inputmode": "numeric"}))
    only_open_session = forms.BooleanField(label=_("Only while someone is signed in to the PC"), required=False)
    kinds = forms.MultipleChoiceField(
        label=_("Which tampering"), required=False, choices=TamperEvent.Kind.choices,
        widget=forms.CheckboxSelectMultiple, help_text=_("None ticked means every kind."),
    )
    keywords = forms.CharField(
        label=_("Keywords"), required=False, widget=forms.Textarea(attrs={"rows": 6}),
        help_text=_("One per line. Matching ignores upper and lower case."),
    )
    notify_emails = forms.CharField(
        label=_("Email alerts to"), required=False, widget=forms.Textarea(attrs={"rows": 3}),
        help_text=_("One address per line. Leave empty to email every company admin."),
    )
    active = forms.BooleanField(label=_("Active"), required=False, initial=True)

    def __init__(self, rule_type, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.rule_type = rule_type
        for name in set(ALL_PARAM_FIELDS) - set(PARAM_FIELDS[rule_type]):
            del self.fields[name]
        if "minutes" in self.fields:
            self.fields["minutes"].label = MINUTES_LABELS[rule_type]

    def clean(self):
        cleaned = super().clean()
        if self.errors:
            return cleaned
        try:
            cleaned["params"] = normalize_params(self.rule_type, params_from_form(self.rule_type, cleaned))
        except ValidationError as exc:
            self._attach(exc)
        try:
            cleaned["emails"] = AlertRule._clean_emails(lines(cleaned.get("notify_emails")))
        except ValidationError as exc:
            self.add_error("notify_emails", exc)
        return cleaned

    def _attach(self, exc):
        """normalize_params raises {param: message}. Show each message on its field, or above the form."""
        if not hasattr(exc, "error_dict"):
            self.add_error(None, exc)
            return
        for key, errors in exc.error_dict.items():
            self.add_error(key if key in self.fields else None, errors)
```

- [ ] **Step 7: Write the views** (`dashboard/views/alert_rules.py`)

```python
from django.contrib import messages
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from alerts.models import AlertRule
from audit.log import audit
from audit.models import AuditLog
from dashboard.access import company_admin_only
from dashboard.forms import AlertRuleForm
from dashboard.scoping import get_scoped_or_404, scoped
from dashboard.services.alert_rules import initial_for, save_rule


def _audit(request, rule, op, **extra):
    audit(
        request, AuditLog.Action.ALERT_RULE_CHANGE, target=f"alert_rule:{rule.pk}", op=op, name=rule.name,
        type=rule.type, **extra,
    )


def _saved(rule):
    return {"params": rule.params, "severity": rule.severity, "active": rule.active, "notify_emails": rule.notify_emails}


def _form_page(request, form, rule, rule_type):
    context = {"nav": "alerts", "form": form, "rule": rule, "type_label": AlertRule.Type(rule_type).label}
    return render(request, "dashboard/alerts/rule_form.html", context)


@company_admin_only
@require_GET
def rule_list(request):
    rules = scoped(AlertRule.objects.all(), request).order_by("type", "name", "pk")
    return render(request, "dashboard/alerts/rules.html", {"nav": "alerts", "rules": rules})


@company_admin_only
@require_http_methods(["GET", "POST"])
def rule_new(request):
    """`?type=` picks the rule type; without a valid one, the page asks for it."""
    rule_type = request.GET.get("type", "")
    if rule_type not in AlertRule.Type.values:
        return render(request, "dashboard/alerts/rule_type.html", {"nav": "alerts", "types": AlertRule.Type.choices})
    form = AlertRuleForm(rule_type, request.POST or None, initial=initial_for(rule_type))
    if request.method == "POST" and form.is_valid():
        rule = save_rule(AlertRule(company=request.company, type=rule_type), form.cleaned_data)
        _audit(request, rule, "create", **_saved(rule))
        messages.success(request, _("Rule created."))
        return redirect("dashboard:alert_rules")
    return _form_page(request, form, None, rule_type)


@company_admin_only
@require_http_methods(["GET", "POST"])
def rule_edit(request, pk):
    rule = get_scoped_or_404(AlertRule.objects.all(), request, pk=pk)
    form = AlertRuleForm(rule.type, request.POST or None, initial=initial_for(rule.type, rule))
    if request.method == "POST" and form.is_valid():
        before = {"name": rule.name, **_saved(rule)}
        save_rule(rule, form.cleaned_data)
        _audit(request, rule, "update", before=before, **_saved(rule))
        messages.success(request, _("Rule saved."))
        return redirect("dashboard:alert_rules")
    return _form_page(request, form, rule, rule.type)


@company_admin_only
@require_POST
def rule_toggle(request, pk):
    rule = get_scoped_or_404(AlertRule.objects.all(), request, pk=pk)
    rule.active = not rule.active
    rule.save(update_fields=["active"])
    _audit(request, rule, "toggle", active=rule.active)
    messages.success(request, _("Rule turned on.") if rule.active else _("Rule turned off."))
    return redirect("dashboard:alert_rules")


@company_admin_only
@require_POST
def rule_delete(request, pk):
    """Alerts the rule raised are kept (Alert.rule is SET_NULL)."""
    rule = get_scoped_or_404(AlertRule.objects.all(), request, pk=pk)
    _audit(request, rule, "delete")
    rule.delete()
    messages.success(request, _("Rule deleted."))
    return redirect("dashboard:alert_rules")
```

- [ ] **Step 8: Link the editor from the alerts list**

In `server/dashboard/views/alerts.py`, add `from dashboard.access import is_company_admin` to the imports and add this entry to the `context` dict in `alert_list`:

```python
        "can_edit_rules": is_company_admin(request.user),
```

In `server/dashboard/templates/dashboard/alerts/list.html`, replace

```django
<div class="page-head">
  <h1>{% translate "Alerts" %}</h1>
</div>
```

with

```django
<div class="page-head">
  <h1>{% translate "Alerts" %}</h1>
  {% if can_edit_rules %}<a class="btn" href="{% url 'dashboard:alert_rules' %}">{% translate "Alert rules" %}</a>{% endif %}
</div>
```

- [ ] **Step 9: Add the URLs**

In `server/dashboard/urls.py`, change the views import to:

```python
from dashboard.views import alert_rules, alerts, auth, company, employees, media, overview, recordings, search, twofactor
```

and add after the `alerts` line (before `alerts/ack`):

```python
    path("alerts/rules", alert_rules.rule_list, name="alert_rules"),
    path("alerts/rules/new", alert_rules.rule_new, name="alert_rule_new"),
    path("alerts/rules/<int:pk>", alert_rules.rule_edit, name="alert_rule_edit"),
    path("alerts/rules/<int:pk>/toggle", alert_rules.rule_toggle, name="alert_rule_toggle"),
    path("alerts/rules/<int:pk>/delete", alert_rules.rule_delete, name="alert_rule_delete"),
```

- [ ] **Step 10: Write the templates**

`dashboard/templates/dashboard/partials/field.html`:

```django
<div class="field{% if field.widget_type == 'checkbox' %} field-check{% endif %}">
  {% if field.widget_type == "checkbox" %}
  <label class="check">{{ field }} {{ field.label }}</label>
  {% elif field.widget_type == "checkboxselectmultiple" %}
  <fieldset class="choices">
    <legend>{{ field.label }}</legend>
    {% for choice in field %}<label class="check">{{ choice.tag }} {{ choice.choice_label }}</label>{% endfor %}
  </fieldset>
  {% else %}
  {{ field.label_tag }}
  {{ field }}
  {% endif %}
  {% if field.help_text %}<span class="muted help">{{ field.help_text }}</span>{% endif %}
  {% if field.errors %}<ul class="errors">{% for error in field.errors %}<li>{{ error }}</li>{% endfor %}</ul>{% endif %}
</div>
```

`dashboard/templates/dashboard/alerts/rules.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "Alert rules" %} · Argus{% endblock %}
{% block content %}
<p><a class="back" href="{% url 'dashboard:alerts' %}">‹ {% translate "Alerts" %}</a></p>
<div class="page-head">
  <h1>{% translate "Alert rules" %}</h1>
  <a class="btn btn-primary" href="{% url 'dashboard:alert_rule_new' %}">{% translate "New rule" %}</a>
</div>
{% if rules %}
<table class="table stack">
  <thead>
    <tr>
      <th scope="col">{% translate "Name" %}</th>
      <th scope="col">{% translate "Type" %}</th>
      <th scope="col">{% translate "Severity" %}</th>
      <th scope="col">{% translate "Status" %}</th>
      <th scope="col"><span class="visually-hidden">{% translate "Actions" %}</span></th>
    </tr>
  </thead>
  <tbody>
    {% for rule in rules %}
    <tr>
      <td data-label="{% translate 'Name' %}"><a class="cell-link" href="{% url 'dashboard:alert_rule_edit' rule.pk %}">{{ rule.name }}</a></td>
      <td data-label="{% translate 'Type' %}">{{ rule.get_type_display }}</td>
      <td data-label="{% translate 'Severity' %}"><span class="badge sev sev-{{ rule.severity }}"><span class="swatch" aria-hidden="true"></span>{{ rule.get_severity_display }}</span></td>
      <td data-label="{% translate 'Status' %}">{% if rule.active %}{% translate "On" %}{% else %}{% translate "Off" %}{% endif %}</td>
      <td data-label="{% translate 'Actions' %}">
        <div class="row-actions">
          <form method="post" action="{% url 'dashboard:alert_rule_toggle' rule.pk %}">
            {% csrf_token %}
            <button class="btn" type="submit">{% if rule.active %}{% translate "Turn off" %}{% else %}{% translate "Turn on" %}{% endif %}</button>
          </form>
          <form method="post" action="{% url 'dashboard:alert_rule_delete' rule.pk %}" data-confirm="{% translate 'Delete this rule? Alerts it already raised are kept.' %}">
            {% csrf_token %}
            <button class="btn btn-danger" type="submit">{% translate "Delete" %}</button>
          </form>
        </div>
      </td>
    </tr>
    {% endfor %}
  </tbody>
</table>
{% else %}
<p class="empty">{% translate "No rules yet." %}</p>
{% endif %}
{% endblock %}
```

`dashboard/templates/dashboard/alerts/rule_type.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% translate "New rule" %} · Argus{% endblock %}
{% block content %}
<p><a class="back" href="{% url 'dashboard:alert_rules' %}">‹ {% translate "Alert rules" %}</a></p>
<div class="page-head"><h1>{% translate "What should the rule watch for?" %}</h1></div>
<ul class="type-list">
  {% for value, label in types %}
  <li><a class="card" href="?type={{ value }}">{{ label }}</a></li>
  {% endfor %}
</ul>
{% endblock %}
```

`dashboard/templates/dashboard/alerts/rule_form.html`:

```django
{% extends "dashboard/app.html" %}
{% load i18n %}
{% block title %}{% if rule %}{% translate "Edit rule" %}{% else %}{% translate "New rule" %}{% endif %} · Argus{% endblock %}
{% block content %}
<p><a class="back" href="{% url 'dashboard:alert_rules' %}">‹ {% translate "Alert rules" %}</a></p>
<div class="page-head">
  <h1>{% if rule %}{% translate "Edit rule" %}{% else %}{% translate "New rule" %}{% endif %}</h1>
  <span class="badge">{{ type_label }}</span>
</div>
<form class="card section rule-form" method="post" novalidate>
  {% csrf_token %}
  {% if form.non_field_errors %}<ul class="errors">{% for error in form.non_field_errors %}<li>{{ error }}</li>{% endfor %}</ul>{% endif %}
  {% for field in form %}{% include "dashboard/partials/field.html" %}{% endfor %}
  <div class="form-actions">
    <button class="btn btn-primary" type="submit">{% translate "Save" %}</button>
    <a class="btn" href="{% url 'dashboard:alert_rules' %}">{% translate "Cancel" %}</a>
  </div>
</form>
{% endblock %}
```

The form posts to its own URL (no `action`), so a new rule keeps its `?type=`.

- [ ] **Step 11: Confirm before deleting**

In `server/dashboard/static/dashboard/argus.js`, add this handler directly after the `document.addEventListener("change", …)` handler:

```javascript
  // Forms with data-confirm (deleting an alert rule) ask first. Without JS they submit directly.
  document.addEventListener("submit", function (event) {
    var question = event.target.getAttribute && event.target.getAttribute("data-confirm");
    if (question && !window.confirm(question)) {
      event.preventDefault();
    }
  });
```

- [ ] **Step 12: Add the styles**

Append to `server/dashboard/static/dashboard/argus.css`:

```css

/* Plan 4b. Alert rules: a one-column form, checkbox groups, row actions that wrap, the type chooser. */
.rule-form { max-width: 40rem; }
.field-check label, .choices label { font-weight: 400; }
.choices { display: grid; gap: 0; margin: 0; padding: 0; border: 0; }
.choices legend { margin-bottom: 0.25rem; padding: 0; font-size: 0.9375rem; font-weight: 500; }
.row-actions { display: flex; flex-wrap: wrap; gap: 0.5rem; }
.row-actions form { margin: 0; }
.btn-danger { border-color: var(--danger); color: var(--danger); }
.type-list { display: grid; gap: 0.5rem; margin: 0; padding: 0; list-style: none; }
.type-list a { display: flex; align-items: center; min-height: var(--tap); color: var(--text); font-weight: 600; text-decoration: none; }
.type-list a:hover { border-color: var(--accent); }
```

- [ ] **Step 13: Add the URLs to the isolation suite**

In `server/dashboard/tests/test_isolation.py`:

Change the helpers import to:

```python
from dashboard.tests.helpers import add_alert, add_rule, add_shot, add_video, login_as
```

Add below `SPECIAL_URLS`:

```python
def rule_url(name):
    """build(company) for a URL about a fresh alert rule of that company."""
    return lambda company: reverse(name, args=[add_rule(company).pk])


# Company-admin-only URLs: name -> (method, build(company) -> URL, status for an admin, about one rule?)
ADMIN_URLS = {
    "dashboard:alert_rules": ("get", lambda company: reverse("dashboard:alert_rules"), 200, False),
    "dashboard:alert_rule_new": (
        "get", lambda company: reverse("dashboard:alert_rule_new") + "?type=keyword_keys", 200, False,
    ),
    "dashboard:alert_rule_edit": ("get", rule_url("dashboard:alert_rule_edit"), 200, True),
    "dashboard:alert_rule_toggle": ("post", rule_url("dashboard:alert_rule_toggle"), 302, True),
    "dashboard:alert_rule_delete": ("post", rule_url("dashboard:alert_rule_delete"), 302, True),
}
RULE_URLS = [name for name, case in ADMIN_URLS.items() if case[3]]


def admin_hit(client, name, company):
    method, build, _, _ = ADMIN_URLS[name]
    return getattr(client, method)(build(company))
```

Replace `all_suite_urls` with:

```python
def all_suite_urls():
    return set(OBJECT_URLS) | set(LIST_URLS) | set(ADMIN_URLS) | ACCOUNT_URLS | SPECIAL_URLS
```

and append these tests at the end of the file:

```python
@pytest.mark.parametrize("name", list(ADMIN_URLS))
def test_admin_urls_work_for_admins(admin_client, world, name):
    assert admin_hit(admin_client, name, world.company).status_code == ADMIN_URLS[name][2]


@pytest.mark.parametrize("name", RULE_URLS)
def test_another_companys_rule_is_404(admin_client, world, other_company, name):
    assert admin_hit(admin_client, name, other_company).status_code == 404


@pytest.mark.parametrize("name", list(ADMIN_URLS))
def test_managers_get_404_on_admin_urls(make_user, world, company, name):
    assert admin_hit(manager_client(make_user, world, company), name, company).status_code == 404


@pytest.mark.parametrize("name", RULE_URLS)
def test_super_admin_edits_rules_only_in_the_chosen_company(super_client, world, other_company, name):
    session = super_client.session
    session[SESSION_COMPANY_KEY] = world.company.pk
    session.save()
    assert admin_hit(super_client, name, other_company).status_code == 404
    session[SESSION_COMPANY_KEY] = other_company.pk
    session.save()
    assert admin_hit(super_client, name, other_company).status_code == ADMIN_URLS[name][2]


@pytest.mark.parametrize("name", list(ADMIN_URLS))
def test_anonymous_admin_urls_go_to_sign_in(client, world, name):
    r = admin_hit(client, name, world.company)
    assert r.status_code == 302 and r.url.startswith("/app/login?next=")
```

- [ ] **Step 14: Run the tests**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_alert_rules_service.py dashboard/tests/test_alert_rules.py dashboard/tests/test_isolation.py dashboard/tests/test_alerts_pages.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: every test passes (9 service + 19 pages + 87 isolation + 16 alerts pages).

- [ ] **Step 15: Run the full suite.** Expected: 679 passed.

- [ ] **Step 16: Commit**

```bash
git add server/dashboard
git commit -m "feat(dashboard): alert rules editor for company admins, validated by normalize_params, audited

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---
### Task 12: Mobile checks, spec notes, manual check

Regression guards for the new pages on phones, the no-fixed-width rule for the new CSS and templates, and the spec updates.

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

from dashboard.tests.helpers import PASSWORD, add_alert
```

and append:

```python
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
```

- [ ] **Step 2: Run them**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q dashboard/tests/test_mobile.py 2>&1 | tee /tmp/argus-one.log | tail -n 20`
Expected: 19 passed (9 from Plan 4a + 10 new). Tasks 5 to 11 already built the behaviour, so these are regression guards. If one fails, fix the CSS or template. Do not change the test.

- [ ] **Step 3: Update the spec**

In `docs/superpowers/specs/2026-11-24-argus-phase1-design.md`:

Replace
`- JSON under `/api/v1/…` for the video player, timeline and live view.`
with
`- JSON under `/app/api/v1/…` (session auth, same scoping as the pages): `employees/<id>/recording-events?segment=<pk>` gives the player's event track. Live view comes later.`

Replace
`   - Timeline: day bar coloured by category, click to seek video`
with
`   - Timeline: day bar coloured by category; a click opens Recordings at that moment (`employees/<id>/seek?at=<unix s>` uses the activity event's session and `video_at`, else the employee's segment covering the moment)`

Replace
`   - Recordings: MP4 segment player with event track, 1–16× speed, multi-monitor switch`
with
`   - Recordings: MP4 segment player (native `<video>`, source `/app/media/video/<pk>`: audited, `no-store`, 300 s presigned URL; first-frame thumbnails at `/app/media/video/<pk>/thumb`, not audited). Event track under the video (click to seek), 1–16× speed, multi-monitor switch at the same moment, prev/next and auto-advance on the same monitor, deep links `?segment=<pk>&t=<s>`. A day's segments are those that start in it`

Replace
`   - Keystrokes: blocks by window, with search`
with
`   - Keystrokes: blocks grouped into consecutive runs of the same window (app + title + url), with the Search page's query syntax; text shown escaped and wrapped; one audit row per view (date, query)`

Replace
`4. **Search:** full-text across ScreenText and KeystrokeBlock, filtered by employee and date. Each hit shows a thumbnail and a jump-to-video link.`
with
`4. **Search:** full-text across ScreenText and KeystrokeBlock in the current company, filtered by kind, employee and company-local dates. The newest 50 hits; each shows a thumbnail, the snippet with escaped highlights and a jump-to-video link. One audit row per search.`

Replace
`6. **Alerts:** list (acknowledge) and rules editor.`
with
`6. **Alerts:** list (filters, 50 per page, bulk acknowledge), detail (evidence screenshot, recording at the moment, acknowledge) and a rules editor for company admins (fields per rule type from `alerts/params.py`). The sidebar shows the number of open alerts in the viewer's scope.`

Directly after the line that starts with `- Every view of recordings, live view, keystrokes, search and screenshots is written to the audit log`, add:

```markdown
- Audit actions for the data screens: `video_view` (each playback; one row per viewer and segment per minute, because browsers can fetch one video URL more than once), `keystrokes_view` (each page view, with date and query), `search` (query, filters, result count), `alert_ack` (one row per alert acknowledged), `alert_rule_change` (create, update, toggle, delete, with the new values).
```

- [ ] **Step 4: Run the full suite.** Expected: 689 passed, no missing migrations, `System check identified no issues`.

- [ ] **Step 5: Manual check (in a browser)**

There is no JS test runner, so check the player by hand once. Start the dev stack with `docker compose -f docker-compose.dev.yml up web`, sign in at `http://localhost:8000/app/login`, and with the browser's device toolbar at 375 px wide confirm:
- Recordings: the video fills the card width; the event strip scrolls sideways inside its box while the page itself does not scroll sideways; tapping an event seeks; the current event is outlined; 1× to 16× change speed; Next and the end of a segment open the next segment of the same monitor; Monitor 2 opens at the same moment.
- Timeline: clicking the bar at 10:30 opens Recordings near 10:30 (or the day with the "No recording covers that moment." note).
- Alerts: Acknowledge swaps in "Acknowledged by …" without a page reload; "Select all on this page" ticks every open alert.

Browsing media from the host needs `S3_PUBLIC_ENDPOINT_URL` reachable from the browser (see Plan 4a, Known limits). Without it the video shows its error state; the rest of the page still works.

- [ ] **Step 6: Commit**

```bash
git add server/dashboard docs/superpowers/specs/2026-11-24-argus-phase1-design.md
git commit -m "test(dashboard): mobile and fixed-width checks for the data screens; spec notes

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

## Deploy notes (for the user, never run by the agent)

Nothing new is needed in production settings. The plan adds one migration (`audit 0004_plan4b_actions`) and new static files, so after pulling, the user runs this one line on the VPS:
`docker compose build web worker beat && docker compose run --rm web sh -c "python manage.py migrate && python manage.py collectstatic --noinput" && docker compose up -d`

Files that change on the server in this plan:
- `server/argus/settings.py`
- `server/audit/models.py`, `server/audit/migrations/0004_plan4b_actions.py`
- `server/monitoring/search.py`
- `server/dashboard/` : `access.py`, `context_processors.py`, `forms.py`, `urls.py`, `services/recordings.py`, `services/keystrokes.py`, `services/search.py`, `services/alerts.py`, `services/alert_rules.py`, `views/media.py`, `views/employees.py`, `views/recordings.py`, `views/search.py`, `views/alerts.py`, `views/alert_rules.py`, `templatetags/argus_tags.py`, `static/dashboard/argus.css`, `static/dashboard/argus.js`, `static/dashboard/player.js`, and the templates listed in the file map
- Tests (`server/*/tests/`) and the spec do not need to be on the server, but uploading them does no harm.

---

## Self-review notes (for the controller)

- **Scope coverage (brief → task):**
  1. Recordings tab: segments by monitor + switch, native `<video>` → Task 5. Audited `/app/media/video/<pk>` (scoped, `video_view`, 302, 300 s, `no-store`) and `/thumb` (scoped, unaudited, `private, max-age=240`, `thumb_key`, 404 + placeholder) → Task 3. Speed 1–16× → Tasks 5 (buttons) and 6 (`playbackRate`). Event-track JSON via `monitoring.activity.overlapping` with offset_s, duration_s, app, title, domain, idle, category (Classifier) → Tasks 4 and 5. Clickable strip, current event highlighted → Task 6. Prev/next + auto-advance on the same monitor → Tasks 4, 5, 6. Deep links `?segment=&t=` → Task 5, used by search (Task 9) and alerts (Task 10). Timeline click-to-seek via `video_at` → Task 7. Mobile: full-width player, strip scrolls in its own box → Tasks 5 and 12.
  2. Keystrokes tab: grouped by window with time ranges, `q` via tsv, escaped wrapped text, one `keystrokes_view` row (employee, date, q) → Task 8.
  3. Search page: form, `search()` results, employee, local time, kind badge, escaped `«»` → `<mark>` with an XSS test, app/title for keys, thumbnail via `?size=thumb`, jump to video, scoped employee options, `search` audit row, newest 50 note, sidebar entry → Tasks 2 and 9.
  4. Alerts: list with filters and 50-per-page Paginator, detail at `/app/alerts/<pk>` with evidence thumb → open view, recording link via `video_at`, HTMX-friendly POST acknowledge with `alert_ack`, bulk acknowledge, manager scoping and hidden unmapped alerts → Task 10. Rules editor (admin only, list/create/edit/toggle/delete, per-type fields from `alerts/params.py`, severity, notify_emails textarea, `normalize_params` / `ValidationError` messages, `alert_rule_change` rows) → Task 11. Sidebar "Alerts" with open count → Task 10.
  5. Audit actions + migration → Task 1.
  6. Tests: isolation entries for every new URL in the task that adds it (guard stays green) → Tasks 3, 5, 7, 8, 9, 10, 11; audit rows → Tasks 3, 8, 9, 10, 11; XSS → Tasks 5 (JSON as data), 6 (no HTML sinks), 8, 9, 10; JSON math → Tasks 4 and 5; speed controls and monitor switch in HTML → Task 5; ack permissions → Task 10; rules validation and admin-only → Task 11; mobile → Task 12; services unit-tested → Tasks 4, 8, 9, 10, 11.
- **Test counts:** 491 → 493 (T1) → 495 (T2) → 513 (T3) → 530 (T4) → 555 (T5) → 558 (T6) → 571 (T7) → 583 (T8) → 595 (T9) → 630 (T10) → 679 (T11) → 689 (T12). If a count is off by a few because the baseline moved, what matters is no `F` or `E` and that each task's new tests are among the dots.
- **Decisions not dictated by the brief:**
  - `monitoring.search.search()` gains `company_id`. `scope_for_user()` gives a super admin every company, so without it a super admin's search would cross tenants.
  - The video redirect writes at most one `video_view` row per viewer and segment per 60 s. Browsers (Safari's range probe, then the data) can request one video URL more than once per playback.
  - The player uses `preload="none"` with a `poster` thumbnail, so the audited video URL is requested only when the user presses Play. Opening the Recordings tab writes no `video_view` row; only playback counts as a view.
  - A day's segments are those that start in it; prev/next and auto-advance stay within the day's list on the same monitor.
  - The player keeps the chosen speed in `sessionStorage` (wrapped in `try`/`catch`); the strip is 4 px per second; on a media error (expired presigned URL) it reloads the same audited `src` up to twice and resumes.
  - Timeline seek is its own URL (`employees/<id>/seek?at=<unix s>`), so it works without JS and is covered by the isolation suite. With no activity event at the moment it falls back to the employee's segment covering it. Segment links are `tabindex="-1"`; the events table has a "Watch" link per row for keyboard users.
  - Keystrokes group consecutive runs of the same window (time order), cap a day at 2000 blocks with a note, cap `q` at 200 characters, and show URLs as text, never as links.
  - Search ignores an out-of-scope employee filter (results stay within scope) rather than returning 404; dates are company-local whole days, future dates are dropped and reversed ones swapped.
  - Bulk acknowledge writes one `alert_ack` row per alert changed (with `bulk: true`) and takes at most 50 ids per post. Acknowledging locks the rows, so two people cannot both be recorded for one alert.
  - The alert recording link is shown only when the alert has a Windows session (`video_at` needs one); "unproductive time" alerts have none.
  - Rules editor: super admins working in a company count as admins; a new rule starts by choosing its type (`?type=`); an unticked Active saves the rule inactive; deleting a rule keeps its alerts (`Alert.rule` is SET_NULL); emails are checked with `AlertRule._clean_emails` so the model stays the one validator.
  - The overview's recent alerts now link to their detail page; the app shell renders Django messages; the screenshot lightbox markup moved to `partials/lightbox.html` for reuse.
- **Known limits:**
  - No JS test runner: the player is covered by static checks and the Task 12 manual check.
  - Presigned URLs use `S3_PUBLIC_ENDPOINT_URL`, so browsers must reach the same S3 host as agents (unchanged from 4a).
  - A segment that crosses local midnight is listed on the day it starts.

---

## Review fixes

Done after Task 12, one commit per fix (M5 and M6 share one, and so do the M8 count refresh and its index). Each fix started with a failing test. Suite: 689 → 733, no `F` or `E`.

- **I1. Search N+1.** `capture.queries.nearest_screenshots(points)` and `videos_at(points)` take every `(session_id, at)` of the result page and run one query each. Each query reads each session's instants ±120 s, with overlapping windows merged, so hits months apart never load the months between. The picks are the same as the per-hit functions: the latest screenshot at or before `at`, then the earliest after it, the lowest monitor on equal times, the closer of the two, and "before" on a tie. A test compares both forms over a mixed fixture and over a real search. Another test caps a 50-hit search at 4 queries (it was 151).
- **I2.** Opening a `keyword_keys` or `keyword_screen` alert writes `alert_view` ("Viewed an alert with captured text"), target `alert:<pk>`. Other alert types are not audited. Migration `audit/0005_alert_view_action`.
- **I3.** The recordings event strip filters by the segment's session too. The same employee can be signed in on two sessions at once.
- **M1.** Bulk acknowledge parses each id with `int()` and keeps it only if it is positive. `str.isdigit()` accepted `²`, which gave a 500.
- **M2.** A segment covers `[start, end)`, ordered by `("monitor", "-start")` (`capture.queries.VIDEO_ORDER`), in both `video_at` and the `seek` fallback. Where two segments meet, the shared instant belongs to the later one. The exact end of the last segment is not covered. All callers handle `(None, None)`: search hides "Jump to video", the alert detail hides the recording link, and seek falls back to the day with a note.
- **M3.** Removed the stray fence line from `argus.css`. A test now fails on any CSS line that starts with a backtick.
- **M4.** The video audit dedupe also filters by `company`, so the `(company, -at)` index applies.
- **M5/M6.** `player.js` resets `retries` on `playing`. On metadata it clamps `resumeAt` to `duration - 0.1` when the duration is finite. A start point past the end of the file used to be dropped and playback started at 0.
- **M7.** Monitor-switch links point at the seek view: `employees/<id>/seek?at=<current segment start>&monitor=<n>`. On click, the script sets `at` to the segment start plus `position()`. The seek view takes that monitor's segment covering `at`, preferring the session of the activity event at that moment. Otherwise it takes that monitor's segment of the same local day whose start is nearest `at`, with `t` clamped to the segment. Failing both, it seeks as before. A bad `monitor` value is ignored. The isolation suite gained a scoped test for the `monitor` form. The link attribute is now `data-switch-seek` (it was `data-switch-start`).
- **M8.**
  - An htmx acknowledge returns the sidebar count slot (`#nav-open-alerts`, `display: contents`) with `hx-swap-oob="true"`. Bulk acknowledge is a plain form post, and its redirect re-renders the sidebar.
  - Rule notify emails split on commas, semicolons and new lines. The help text now says so.
  - Partial index `alert_open_by_company` on `Alert(company) WHERE acknowledged_at IS NULL`. Migration `alerts/0004_alert_open_by_company`.
- **Known limits added:**
  - Auto-advance stops at the last segment of the day. It does not cross into the next day's recordings.
  - The new index is built with a plain `CREATE INDEX`, which locks writes to `alerts_alert` while it builds. That is fine at the current table size. A large table would need `AddIndexConcurrently`.
