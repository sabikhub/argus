# Argus Plan 3: Search and Alerts Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Full-text search over screen text (OCR) and keystrokes, plus an alert engine (device offline, tamper, unproductive time, keyword on screen, keyword typed) that emails admins.

**Architecture:**
- `ScreenText` and `KeystrokeBlock` get a stored generated `tsv` column (`to_tsvector('simple', text)`) with a GIN index. `monitoring/search.py` queries both with `websearch_to_tsquery('simple', …)`, scoped by `scope_for_user()`, and attaches the nearest screenshot and the covering video segment.
- A new `alerts` app holds `AlertRule` and `Alert`. Every alert has a `dedupe_key`, unique per company, so re-evaluation is always safe.
- Keyword and tamper rules run in a Celery task queued after each ingest commit, plus a 10-minute safety-net sweep over recently received rows. Offline runs every 2 min and unproductive time every 5 min.
- Email is sent by a retried task, plus a sweep for unsent alerts. A row lock prevents double sends.

**Tech Stack:** Django 5.2 (`GeneratedField`, `django.contrib.postgres.search`), PostgreSQL 16, Celery 5, pytest-django. Everything runs inside Docker; never use the host Python.

---

## Conventions (read once)

- **Run all commands from `server/`.** The test command is:
  `docker compose -f docker-compose.dev.yml run --rm web sh -c "python manage.py makemigrations --check --dry-run && python manage.py check && pytest -q"`
  For a single file: `docker compose -f docker-compose.dev.yml run --rm web pytest -q path/to/test.py`
- **Migrations:** create them with `docker compose -f docker-compose.dev.yml run --rm web python manage.py makemigrations <app>`. Never hand-write schema SQL.
- **Docker:** Docker Desktop must be running. If `docker info` fails, run `open -a Docker` and wait about 20 s.
- **Tenant models:** inherit `companies.tenancy.TenantModel` (gives `company` FK). Set `EMPLOYEE_PATH` so `scope_for_user()` can scope managers.
- **Fixtures:** existing ones in `server/conftest.py` are `company`, `other_company`, `device`, `agent` (a `SignedAgentClient`), `s3`, `agent_session` (a Session whose WindowsAccount has sid `S-1-5-21-1-2-3-1001`, no employee). pytest-django provides `django_capture_on_commit_callbacks` and `mailoutbox`.
- **Commits:** one per task. Messages end with a blank line and then `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## File map

| File | Responsibility |
|---|---|
| `monitoring/models.py` (modify) | `tsv` generated columns + GIN indexes; `received_at` on `CapturedRow`; new `TamperEvent` |
| `capture/queries.py` (new) | `nearest_screenshot()`, `video_at()`: shared media lookups |
| `monitoring/search.py` (new) | `search()` service returning `SearchHit`s |
| `monitoring/serializers.py`, `services.py`, `views.py` (modify) | `tamper` event type, batch `health`, queue alert evaluation |
| `devices/auth.py` (modify) | mark device `online` on every authenticated request |
| `alerts/` (new app) | `models.py`, `params.py`, `engine.py`, `notify.py`, `tasks.py`, `defaults.py`, `signals.py`, `admin.py` |
| `ops/retention.py` (modify) | purge `Alert` and `TamperEvent` |
| `argus/settings.py`, `argus/celery.py`, `docker-compose.dev.yml` (modify) | email settings, alert settings, beat entries |

---

### Task 1: Search columns and `received_at`

**Files:**
- Modify: `server/argus/settings.py` (INSTALLED_APPS)
- Modify: `server/monitoring/models.py`
- Test: `server/monitoring/tests/test_models.py` (append)

- [ ] **Step 1: Write the failing tests** (append to `monitoring/tests/test_models.py`; add imports at the top if missing)

```python
from django.contrib.postgres.search import SearchQuery
from django.utils import timezone
import uuid

from monitoring.models import KeystrokeBlock, ScreenText


def _query(q):
    return SearchQuery(q, search_type="websearch", config="simple")


@pytest.mark.django_db
def test_screen_text_tsv_matches_bangla_and_english(agent_session):
    now = timezone.now()
    ScreenText.objects.create(
        company=agent_session.company, session=agent_session, event_id=uuid.uuid4(),
        captured_at=now, source="screenshot", text="প্যারাসিটামল ৫০০ বিক্রি Salary sheet",
    )
    assert ScreenText.objects.filter(tsv=_query("প্যারাসিটামল")).count() == 1
    assert ScreenText.objects.filter(tsv=_query("salary")).count() == 1
    assert ScreenText.objects.filter(tsv=_query("SALARY -sheet")).count() == 0
    assert ScreenText.objects.filter(tsv=_query("invoice")).count() == 0


@pytest.mark.django_db
def test_keystroke_tsv_and_received_at(agent_session):
    now = timezone.now()
    row = KeystrokeBlock.objects.create(
        company=agent_session.company, session=agent_session, event_id=uuid.uuid4(),
        start=now, end=now, app="chrome.exe", text="send me the password",
    )
    assert KeystrokeBlock.objects.filter(tsv=_query("password")).count() == 1
    assert row.received_at is not None
```

- [ ] **Step 2: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q monitoring/tests/test_models.py`
Expected: FAIL (`Cannot resolve keyword 'tsv'`).

- [ ] **Step 3: Implement**

In `argus/settings.py`, add `"django.contrib.postgres",` to `INSTALLED_APPS` right after `"django.contrib.staticfiles",`.

In `monitoring/models.py`, add these imports:

```python
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVector, SearchVectorField
from django.utils import timezone
```

Add this helper above `CapturedRow`:

```python
def search_vector_column():
    """Stored tsvector of `text`. The 'simple' config lowercases and splits on punctuation and spaces,
    with no stemming, so Bangla and English both tokenise (checked on postgres:16-alpine)."""
    return models.GeneratedField(
        expression=SearchVector("text", config="simple"),
        output_field=SearchVectorField(),
        db_persist=True,
    )
```

Add to `CapturedRow`, after `employee`:

```python
    # Server receive time. Lets the alert sweep re-check recently ingested rows whatever their capture time.
    received_at = models.DateTimeField(default=timezone.now, editable=False)
```

Change `KeystrokeBlock`:

```python
class KeystrokeBlock(CapturedRow):
    start = models.DateTimeField()
    end = models.DateTimeField()
    app = models.CharField(max_length=256)
    title = models.CharField(max_length=1024, blank=True)
    url = models.CharField(max_length=2048, blank=True)
    text = models.TextField()
    tsv = search_vector_column()

    class Meta:
        indexes = [
            models.Index(fields=["employee", "start"], name="keys_employee_start"),
            models.Index(fields=["received_at"], name="keys_received"),
            GinIndex(fields=["tsv"], name="keys_tsv"),
        ]
```

Change `ScreenText` in the same way: add `tsv = search_vector_column()` after `text`, and set its indexes to:

```python
        indexes = [
            models.Index(fields=["employee", "captured_at"], name="screentext_employee_time"),
            models.Index(fields=["received_at"], name="screentext_received"),
            GinIndex(fields=["tsv"], name="screentext_tsv"),
        ]
```

Create the migration: `docker compose -f docker-compose.dev.yml run --rm web python manage.py makemigrations monitoring -n search_and_received_at`

Open the generated migration and confirm the `tsv` columns are `GeneratedField`s with `db_persist=True`. **Fallback:** if `makemigrations` or `migrate` errors on the generated expression (params inside a generated column), replace the two `AddField(tsv)` operations with `migrations.SeparateDatabaseAndState`. Its `state_operations` keep the `AddField`s. Its `database_operations` hold one `RunSQL` per table:
`ALTER TABLE monitoring_keystrokeblock ADD COLUMN tsv tsvector GENERATED ALWAYS AS (to_tsvector('simple'::regconfig, COALESCE(text, ''))) STORED;`
and the same for `monitoring_screentext`. Give each a matching `reverse_sql` of `ALTER TABLE … DROP COLUMN tsv;`. The table names come from Django's default `<app>_<model>` naming; confirm them in `monitoring/migrations/0002_*.py`. The GIN `AddIndex` operations stay as they are.

- [ ] **Step 4: Run the full suite**

Run the full test command from Conventions. Expected: all pass, no missing migrations.

- [ ] **Step 5: Commit**

```bash
git add server/argus/settings.py server/monitoring/models.py server/monitoring/migrations server/monitoring/tests/test_models.py
git commit -m "feat(search): tsvector columns on screen text and keystrokes; received_at on captured rows"
```

---

### Task 2: Media lookups and the search service

**Files:**
- Create: `server/capture/queries.py`
- Create: `server/monitoring/search.py`
- Test: `server/capture/tests/test_queries.py`, `server/monitoring/tests/test_search.py`

- [ ] **Step 1: Write failing tests**

`capture/tests/test_queries.py`:

```python
from datetime import timedelta

import pytest
from django.utils import timezone

from capture.models import Screenshot, VideoSegment
from capture.queries import nearest_screenshot, video_at

pytestmark = pytest.mark.django_db


def shot(session, at, monitor=0):
    return Screenshot.objects.create(
        company=session.company, session=session, taken_at=at, monitor=monitor,
        object_key=f"k/{at.timestamp()}-{monitor}", size=1, sha256="0" * 64,
    )


def test_nearest_screenshot_picks_closest_within_window(agent_session):
    t = timezone.now()
    shot(agent_session, t - timedelta(seconds=50))
    near = shot(agent_session, t + timedelta(seconds=10))
    assert nearest_screenshot(agent_session.pk, t) == near.pk
    assert nearest_screenshot(agent_session.pk, t + timedelta(minutes=10)) is None


def test_video_at_returns_segment_and_offset(agent_session):
    t = timezone.now()
    seg = VideoSegment.objects.create(
        company=agent_session.company, session=agent_session, start=t, end=t + timedelta(minutes=5),
        monitor=0, object_key="v/1", size=1, sha256="0" * 64,
    )
    assert video_at(agent_session.pk, t + timedelta(seconds=90)) == (seg.pk, 90.0)
    assert video_at(agent_session.pk, t + timedelta(minutes=6)) == (None, None)
```

`monitoring/tests/test_search.py`:

```python
import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from accounts.models import Role, User
from capture.models import Screenshot
from companies.models import Department
from monitoring.models import Employee, KeystrokeBlock, ScreenText, Session, WindowsAccount
from monitoring.search import search

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin(company):
    return User.objects.create_user("a@este.test", "pw-1234567!", role=Role.COMPANY_ADMIN, company=company)


def add_text(session, text, at=None, employee=None):
    return ScreenText.objects.create(
        company=session.company, session=session, employee=employee, event_id=uuid.uuid4(),
        captured_at=at or timezone.now(), source="screenshot", text=text,
    )


def add_keys(session, text, at=None, employee=None):
    at = at or timezone.now()
    return KeystrokeBlock.objects.create(
        company=session.company, session=session, employee=employee, event_id=uuid.uuid4(),
        start=at, end=at, app="chrome.exe", title="Gmail", text=text,
    )


def test_finds_screen_and_keystroke_hits_newest_first(agent_session, admin):
    t = timezone.now()
    add_text(agent_session, "Monthly salary report", at=t - timedelta(minutes=5))
    add_keys(agent_session, "what is my salary", at=t)
    add_text(agent_session, "unrelated", at=t)
    hits = search(admin, "salary")
    assert [h.kind for h in hits] == ["keys", "screen"]
    assert "«salary»" in hits[0].snippet
    assert hits[0].app == "chrome.exe"


def test_bangla_query(agent_session, admin):
    add_text(agent_session, "প্যারাসিটামল ৫০০ বিক্রি")
    assert len(search(admin, "প্যারাসিটামল")) == 1


def test_empty_or_blank_query_returns_nothing(agent_session, admin):
    add_text(agent_session, "salary")
    assert search(admin, "") == []
    assert search(admin, "   ") == []


def test_kind_employee_and_date_filters(agent_session, admin, company):
    rahim = Employee.objects.create(company=company, name="Rahim")
    t = timezone.now()
    add_text(agent_session, "salary", at=t, employee=rahim)
    add_text(agent_session, "salary", at=t - timedelta(days=3))
    add_keys(agent_session, "salary", at=t, employee=rahim)
    assert len(search(admin, "salary", kinds=("screen",))) == 2
    assert len(search(admin, "salary", employee_id=rahim.pk)) == 2
    assert len(search(admin, "salary", start=t - timedelta(days=1))) == 2
    assert len(search(admin, "salary", end=t - timedelta(days=1))) == 1


def test_other_company_cannot_see_hits(agent_session, other_company):
    add_text(agent_session, "salary")
    outsider = User.objects.create_user("o@other.test", "pw-1234567!", role=Role.COMPANY_ADMIN, company=other_company)
    assert search(outsider, "salary") == []


def test_manager_sees_only_managed_departments(agent_session, company):
    pharmacy = Department.objects.create(company=company, name="Pharmacy")
    sales = Department.objects.create(company=company, name="Sales")
    rahim = Employee.objects.create(company=company, name="Rahim", department=pharmacy)
    karim = Employee.objects.create(company=company, name="Karim", department=sales)
    add_text(agent_session, "salary", employee=rahim)
    add_text(agent_session, "salary", employee=karim)
    mgr = User.objects.create_user("m@este.test", "pw-1234567!", role=Role.MANAGER, company=company)
    mgr.managed_departments.add(pharmacy)
    hits = search(mgr, "salary")
    assert [h.employee_id for h in hits] == [rahim.pk]


def test_hit_carries_nearest_screenshot(agent_session, admin):
    t = timezone.now()
    s = Screenshot.objects.create(
        company=agent_session.company, session=agent_session, taken_at=t, monitor=0,
        object_key="k/1", size=1, sha256="0" * 64,
    )
    add_text(agent_session, "salary", at=t + timedelta(seconds=5))
    assert search(admin, "salary")[0].screenshot_id == s.pk


def test_limit_is_clamped(agent_session, admin):
    for _ in range(5):
        add_text(agent_session, "salary")
    assert len(search(admin, "salary", limit=2)) == 2
    assert len(search(admin, "salary", limit=0)) == 1
```

- [ ] **Step 2: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q capture/tests/test_queries.py monitoring/tests/test_search.py`
Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement**

`capture/queries.py`:

```python
from datetime import timedelta

from capture.models import Screenshot, VideoSegment

SCREENSHOT_WINDOW = timedelta(seconds=120)


def nearest_screenshot(session_id, at, window=SCREENSHOT_WINDOW):
    """pk of the screenshot in this session closest to `at` (any monitor), or None if none is within `window`."""
    shots = Screenshot.objects.filter(session_id=session_id)
    before = shots.filter(taken_at__lte=at, taken_at__gte=at - window).order_by("-taken_at", "monitor").first()
    after = shots.filter(taken_at__gt=at, taken_at__lte=at + window).order_by("taken_at", "monitor").first()
    candidates = [s for s in (before, after) if s is not None]
    if not candidates:
        return None
    return min(candidates, key=lambda s: abs((s.taken_at - at).total_seconds())).pk


def video_at(session_id, at):
    """(segment pk, offset seconds) of the lowest-numbered monitor's segment covering `at`, else (None, None)."""
    seg = (
        VideoSegment.objects.filter(session_id=session_id, start__lte=at, end__gte=at)
        .order_by("monitor")
        .only("pk", "start")
        .first()
    )
    if seg is None:
        return None, None
    return seg.pk, (at - seg.start).total_seconds()
```

`monitoring/search.py`:

```python
from dataclasses import dataclass
from datetime import datetime

from django.contrib.postgres.search import SearchHeadline, SearchQuery

from capture.queries import nearest_screenshot, video_at
from companies.tenancy import scope_for_user
from monitoring.models import KeystrokeBlock, ScreenText

MAX_RESULTS = 200
KINDS = ("screen", "keys")


@dataclass
class SearchHit:
    kind: str  # "screen" (OCR text) or "keys" (typed text)
    pk: int
    employee_id: int | None
    session_id: int
    at: datetime
    snippet: str  # matches wrapped in « »
    app: str = ""
    title: str = ""
    screenshot_id: int | None = None
    video_segment_id: int | None = None
    video_offset_s: float | None = None


def _headline(query):
    return SearchHeadline(
        "text", query, config="simple", start_sel="«", stop_sel="»", max_words=25, min_words=8, max_fragments=2
    )


def _filtered(qs, time_field, employee_id, start, end):
    if employee_id is not None:
        qs = qs.filter(employee_id=employee_id)
    if start is not None:
        qs = qs.filter(**{f"{time_field}__gte": start})
    if end is not None:
        qs = qs.filter(**{f"{time_field}__lt": end})
    return qs


def search(user, q, *, kinds=KINDS, employee_id=None, start=None, end=None, limit=50):
    """Full-text search over OCR screen text and keystrokes visible to `user`, newest first.

    `q` uses web-search syntax: words are ANDed, "quoted phrase", -exclude, or.
    `start` is inclusive and `end` exclusive.
    """
    q = (q or "").strip()
    if not q:
        return []
    limit = max(1, min(int(limit), MAX_RESULTS))
    query = SearchQuery(q, search_type="websearch", config="simple")
    hits = []

    if "screen" in kinds:
        qs = _filtered(scope_for_user(ScreenText.objects.all(), user), "captured_at", employee_id, start, end)
        for row in qs.filter(tsv=query).annotate(snippet=_headline(query)).order_by("-captured_at", "-pk")[:limit]:
            hits.append(SearchHit("screen", row.pk, row.employee_id, row.session_id, row.captured_at, row.snippet))

    if "keys" in kinds:
        qs = _filtered(scope_for_user(KeystrokeBlock.objects.all(), user), "start", employee_id, start, end)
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

- [ ] **Step 4: Run the full suite.** Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add server/capture/queries.py server/capture/tests/test_queries.py server/monitoring/search.py server/monitoring/tests/test_search.py
git commit -m "feat(search): scoped full-text search over screen text and keystrokes with media links"
```

---

### Task 3: Tamper events, batch health, device online status

**Files:**
- Modify: `server/monitoring/models.py`, `serializers.py`, `services.py`, `views.py`
- Modify: `server/devices/auth.py`
- Test: `server/monitoring/tests/test_ingest.py`, `server/devices/tests/test_auth.py`

- [ ] **Step 1: Write failing tests**

In `monitoring/tests/test_ingest.py`, **change** the existing assertion at line 75 to:

```python
    assert r.data["received"] == {"activity": 1, "keystrokes": 1, "screen_text": 1, "tamper": 0}
```

Then append:

```python
from devices.models import Device
from monitoring.models import TamperEvent


def tamper_event(kind="helper_killed", **extra):
    return {"type": "tamper", "event_id": str(uuid.uuid4()), "at": "2026-11-24T03:01:00Z", "kind": kind, **extra}


def test_tamper_event_stored(agent):
    r = agent.post(URL, make_batch(events=[tamper_event(details={"pid": 4242})]))
    assert r.status_code == 200, r.data
    assert r.data["received"]["tamper"] == 1
    ev = TamperEvent.objects.get()
    assert ev.kind == "helper_killed" and ev.details == {"pid": 4242}


def test_unknown_tamper_kind_rejected(agent):
    assert agent.post(URL, make_batch(events=[tamper_event(kind="nope")])).status_code == 400


def test_oversized_tamper_details_rejected(agent):
    assert agent.post(URL, make_batch(events=[tamper_event(details={"x": "a" * 5000})])).status_code == 400


def test_health_saved_on_device(agent, device):
    batch = make_batch(events=[])
    batch["health"] = {"cpu": 3.5, "queue_mb": 12}
    assert agent.post(URL, batch).status_code == 200
    device.refresh_from_db()
    assert device.health == {"cpu": 3.5, "queue_mb": 12}


def test_oversized_health_rejected(agent):
    batch = make_batch(events=[])
    batch["health"] = {"x": "a" * 20000}
    assert agent.post(URL, batch).status_code == 400


def test_ingest_queues_alert_evaluation(agent, django_capture_on_commit_callbacks):
    from unittest import mock

    with mock.patch("alerts.tasks.evaluate_ingested.delay") as delay:
        with django_capture_on_commit_callbacks(execute=True):
            assert agent.post(URL, make_batch()).status_code == 200
    (payload,), _ = delay.call_args
    assert set(payload) == {"keystrokes", "screen_text", "tamper"}
    assert len(payload["keystrokes"]) == 1 and len(payload["screen_text"]) == 1 and payload["tamper"] == []


def test_activity_only_batch_queues_nothing(agent, django_capture_on_commit_callbacks):
    from unittest import mock

    batch = make_batch()
    batch["events"] = [e for e in batch["events"] if e["type"] == "activity"]
    with mock.patch("alerts.tasks.evaluate_ingested.delay") as delay:
        with django_capture_on_commit_callbacks(execute=True):
            assert agent.post(URL, batch).status_code == 200
    delay.assert_not_called()
```

In `devices/tests/test_auth.py`, append:

```python
def test_authenticated_request_marks_device_online(agent, device):
    from devices.models import Device

    assert device.status == Device.Status.OFFLINE
    assert agent.get(URL).status_code == 200
    device.refresh_from_db()
    assert device.status == Device.Status.ONLINE and device.last_seen is not None
```

(`URL` in that file is the config endpoint already used by its other tests.)

- [ ] **Step 2: Run them and check they fail**

Run: `docker compose -f docker-compose.dev.yml run --rm web pytest -q monitoring/tests/test_ingest.py devices/tests/test_auth.py`
Expected: FAIL. (`test_ingest_queues_alert_evaluation` fails on the missing `alerts` module until Task 5; that is expected. Every other new test must pass at the end of this task.)

- [ ] **Step 3: Implement**

`monitoring/models.py`, append:

```python
class TamperEvent(CapturedRow):
    """Something tried to stop, blind or remove the agent. Reported by the agent itself."""

    class Kind(models.TextChoices):
        SERVICE_STOP_ATTEMPT = "service_stop_attempt", "Tried to stop the service"
        HELPER_KILLED = "helper_killed", "Capture helper was killed"
        UNINSTALL_ATTEMPT = "uninstall_attempt", "Uninstall attempt"
        CLOCK_CHANGED = "clock_changed", "System clock changed"
        CAPTURE_BLOCKED = "capture_blocked", "Screen capture blocked"
        CONFIG_TAMPERED = "config_tampered", "Agent files or config changed"
        OTHER = "other", "Other"

    at = models.DateTimeField()
    kind = models.CharField(max_length=32, choices=Kind.choices)
    details = models.JSONField(default=dict, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["employee", "at"], name="tamper_employee_at"),
            models.Index(fields=["received_at"], name="tamper_received"),
        ]
```

Then run `docker compose -f docker-compose.dev.yml run --rm web python manage.py makemigrations monitoring -n tamper_event`.

`monitoring/serializers.py`. Add `import json` at the top and `from monitoring.models import TamperEvent`, then add:

```python
MAX_TAMPER_DETAILS_BYTES = 4096
MAX_HEALTH_BYTES = 16384


def _json_size(value):
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode())


class TamperInSerializer(serializers.Serializer):
    event_id = serializers.UUIDField()
    at = serializers.DateTimeField()
    kind = serializers.ChoiceField(choices=TamperEvent.Kind.choices)
    details = serializers.DictField(required=False, default=dict)

    def validate_details(self, value):
        if _json_size(value) > MAX_TAMPER_DETAILS_BYTES:
            raise serializers.ValidationError("details too large.")
        return value
```

Add `"tamper": TamperInSerializer,` to `EVENT_SERIALIZERS`. In `BatchSerializer`, add the field `health = serializers.DictField(required=False)` and this method:

```python
    def validate_health(self, value):
        if _json_size(value) > MAX_HEALTH_BYTES:
            raise serializers.ValidationError("health too large.")
        return value
```

`monitoring/services.py`:
- Import `TamperEvent` and `Device` (`from devices.models import Device`).
- Add `TamperEvent` to `CAPTURED_MODELS` (after `ScreenText`).
- Change the signature to `def ingest_batch(device, session_data, events, health=None):`.
- `rows` gets a `"tamper": []` key. In the loop, replace the final `else` with explicit branches:

```python
            elif kind == "screen_text":
                rows[kind].append(ScreenText(**common, **data))
            else:  # "tamper"
                rows[kind].append(TamperEvent(**common, **data))
```

- After the `ScreenText.objects.bulk_create(...)` line, still inside the `atomic()` block, add:

```python
        TamperEvent.objects.bulk_create(rows["tamper"], ignore_conflicts=True)
        if health is not None:
            Device.objects.filter(pk=device.pk).update(health=health)

        # Keyword and tamper alerts. Re-sent event_ids are re-evaluated harmlessly (alerts are deduped);
        # if this enqueue fails, alerts.tasks.evaluate_recent picks the rows up.
        to_evaluate = {
            kind: [str(r.event_id) for r in rows[kind]] for kind in ("keystrokes", "screen_text", "tamper")
        }
        if any(to_evaluate.values()):
            transaction.on_commit(lambda: _queue_evaluation(to_evaluate), robust=True)
```

- Add this module-level function. The import is local because `alerts` imports `monitoring`:

```python
def _queue_evaluation(event_ids_by_kind):
    from alerts.tasks import evaluate_ingested

    evaluate_ingested.delay(event_ids_by_kind)
```

`monitoring/views.py`: pass `health=s.validated_data.get("health")` to `ingest_batch`.

`devices/auth.py`: change the `last_seen` update line to:

```python
        Device.objects.filter(pk=device.pk).update(last_seen=timezone.now(), status=Device.Status.ONLINE)
```

- [ ] **Step 4: Run the full suite.** Expected: everything passes except `test_ingest_queues_alert_evaluation` (it needs `alerts`, added in Task 5). Write that one failure in your report.

- [ ] **Step 5: Commit**

```bash
git add server/monitoring server/devices/auth.py server/devices/tests/test_auth.py
git commit -m "feat(ingest): tamper events, device health, online status, queue alert evaluation"
```

---

### Task 4: `alerts` app, models and parameter validation

**Files:**
- Create: `server/alerts/__init__.py`, `apps.py`, `params.py`, `models.py`, `admin.py`, `migrations/__init__.py`
- Modify: `server/argus/settings.py` (add `"alerts"` to INSTALLED_APPS after `"ops"`)
- Test: `server/alerts/tests/__init__.py`, `server/alerts/tests/test_models.py`

- [ ] **Step 1: Write failing tests**

`alerts/tests/test_models.py`:

```python
import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError

from alerts.models import Alert, AlertRule
from alerts.params import normalize_params

pytestmark = pytest.mark.django_db
T = AlertRule.Type


def test_defaults_filled_in():
    assert normalize_params(T.DEVICE_OFFLINE, {}) == {"minutes": 10, "only_open_session": True}
    assert normalize_params(T.UNPRODUCTIVE_OVER, {}) == {"minutes": 60}
    assert normalize_params(T.TAMPER, {}) == {"kinds": []}


@pytest.mark.parametrize(
    "rule_type,params",
    [
        (T.DEVICE_OFFLINE, {"minutes": 1}),
        (T.DEVICE_OFFLINE, {"minutes": "10"}),
        (T.DEVICE_OFFLINE, {"minutes": True}),
        (T.UNPRODUCTIVE_OVER, {"minutes": 2000}),
        (T.TAMPER, {"kinds": ["nope"]}),
        (T.KEYWORD_SCREEN, {}),
        (T.KEYWORD_SCREEN, {"keywords": []}),
        (T.KEYWORD_KEYS, {"keywords": ["ok", ""]}),
        (T.KEYWORD_KEYS, {"keywords": ["x" * 101]}),
        (T.KEYWORD_KEYS, {"keywords": "salary"}),
        (T.DEVICE_OFFLINE, {"minutes": 10, "surprise": 1}),
        (T.DEVICE_OFFLINE, ["not", "a", "dict"]),
    ],
)
def test_bad_params_rejected(rule_type, params):
    with pytest.raises(ValidationError):
        normalize_params(rule_type, params)


def test_keywords_trimmed_and_deduped_case_insensitively():
    out = normalize_params(T.KEYWORD_KEYS, {"keywords": [" Salary ", "salary", "পাসওয়ার্ড"]})
    assert out == {"keywords": ["Salary", "পাসওয়ার্ড"]}


def test_save_normalizes_and_validates_emails(company):
    rule = AlertRule.objects.create(
        company=company, name="kw", type=T.KEYWORD_SCREEN, params={"keywords": [" salary "]},
        notify_emails=[" Boss@Este.test "],
    )
    rule.refresh_from_db()
    assert rule.params == {"keywords": ["salary"]}
    assert rule.notify_emails == ["boss@este.test"]
    with pytest.raises(ValidationError):
        AlertRule.objects.create(company=company, name="bad", type=T.TAMPER, notify_emails=["not-an-email"])


def test_alert_dedupe_key_unique_per_company(company, other_company):
    Alert.objects.create(company=company, type=T.TAMPER, severity="high", dedupe_key="k")
    Alert.objects.create(company=other_company, type=T.TAMPER, severity="high", dedupe_key="k")
    with pytest.raises(IntegrityError):
        Alert.objects.create(company=company, type=T.TAMPER, severity="high", dedupe_key="k")
```

- [ ] **Step 2: Run and check it fails** (`ModuleNotFoundError: alerts`).

- [ ] **Step 3: Implement**

`alerts/apps.py`:

```python
from django.apps import AppConfig


class AlertsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "alerts"
```

(Task 5 adds a `ready()` method. Check `companies/apps.py` and copy its `default_auto_field` if it differs.)

`alerts/params.py`:

```python
"""Per-rule-type parameter schemas. normalize_params() is the only place params are validated."""

from django.core.exceptions import ValidationError

from monitoring.models import TamperEvent

MAX_KEYWORDS = 200
MAX_KEYWORD_LENGTH = 100


def _int(params, key, default, lo, hi):
    value = params.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise ValidationError({key: f"Must be a whole number from {lo} to {hi}."})
    return value


def _bool(params, key, default):
    value = params.get(key, default)
    if not isinstance(value, bool):
        raise ValidationError({key: "Must be true or false."})
    return value


def _keywords(params):
    value = params.get("keywords")
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_KEYWORDS:
        raise ValidationError({"keywords": f"Give 1 to {MAX_KEYWORDS} keywords."})
    seen, out = set(), []
    for item in value:
        word = item.strip() if isinstance(item, str) else ""
        if not word or len(word) > MAX_KEYWORD_LENGTH:
            raise ValidationError({"keywords": f"Each keyword must be 1 to {MAX_KEYWORD_LENGTH} characters."})
        if word.casefold() not in seen:
            seen.add(word.casefold())
            out.append(word)
    return out


def _kinds(params):
    value = params.get("kinds", [])
    valid = set(TamperEvent.Kind.values)
    if not isinstance(value, list) or any(k not in valid for k in value):
        raise ValidationError({"kinds": f"Allowed: {', '.join(sorted(valid))}. Empty means all."})
    return sorted(set(value))


SCHEMAS = {
    "device_offline": lambda p: {"minutes": _int(p, "minutes", 10, 2, 1440), "only_open_session": _bool(p, "only_open_session", True)},
    "tamper": lambda p: {"kinds": _kinds(p)},
    "unproductive_over": lambda p: {"minutes": _int(p, "minutes", 60, 5, 1440)},
    "keyword_screen": lambda p: {"keywords": _keywords(p)},
    "keyword_keys": lambda p: {"keywords": _keywords(p)},
}


def normalize_params(rule_type, params):
    """Return a canonical params dict for `rule_type`, or raise ValidationError. Unknown keys are rejected."""
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise ValidationError({"params": "Must be an object."})
    schema = SCHEMAS.get(rule_type)
    if schema is None:
        raise ValidationError({"type": "Unknown rule type."})
    out = schema(params)
    unknown = set(params) - set(out)
    if unknown:
        raise ValidationError({"params": f"Unknown keys: {', '.join(sorted(unknown))}."})
    return out
```

`alerts/models.py`:

```python
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import models
from django.utils import timezone

from alerts.params import normalize_params
from companies.tenancy import TenantModel


class Severity(models.TextChoices):
    LOW = "low", "Low"
    MEDIUM = "medium", "Medium"
    HIGH = "high", "High"


class AlertRule(TenantModel):
    class Type(models.TextChoices):
        DEVICE_OFFLINE = "device_offline", "PC went offline"
        TAMPER = "tamper", "Agent tampering"
        UNPRODUCTIVE_OVER = "unproductive_over", "Unproductive time over limit"
        KEYWORD_SCREEN = "keyword_screen", "Keyword on screen"
        KEYWORD_KEYS = "keyword_keys", "Keyword typed"

    name = models.CharField(max_length=120)
    type = models.CharField(max_length=32, choices=Type.choices)
    params = models.JSONField(default=dict, blank=True)
    severity = models.CharField(max_length=8, choices=Severity.choices, default=Severity.MEDIUM)
    # Empty list: send to every active company admin.
    notify_emails = models.JSONField(default=list, blank=True)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["company", "type", "active"], name="alertrule_lookup")]

    def save(self, *args, **kwargs):
        self.params = normalize_params(self.type, self.params)
        self.notify_emails = self._clean_emails(self.notify_emails)
        super().save(*args, **kwargs)

    @staticmethod
    def _clean_emails(emails):
        if not isinstance(emails, list):
            raise ValidationError({"notify_emails": "Must be a list."})
        out = []
        for email in emails:
            email = email.strip().lower() if isinstance(email, str) else ""
            validate_email(email)
            if email not in out:
                out.append(email)
        return out

    def __str__(self):
        return f"{self.name} ({self.type})"


class Alert(TenantModel):
    EMPLOYEE_PATH = "employee"  # managers see alerts for their departments' employees only

    rule = models.ForeignKey(AlertRule, null=True, blank=True, on_delete=models.SET_NULL, related_name="alerts")
    type = models.CharField(max_length=32, choices=AlertRule.Type.choices)
    severity = models.CharField(max_length=8, choices=Severity.choices)
    employee = models.ForeignKey("monitoring.Employee", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    device = models.ForeignKey("devices.Device", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    # When the triggering thing happened (capture time); created_at is when we noticed.
    occurred_at = models.DateTimeField(default=timezone.now)
    details = models.JSONField(default=dict, blank=True)
    evidence_screenshot = models.ForeignKey(
        "capture.Screenshot", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    # Identifies the triggering condition, so evaluating it again never makes a second alert.
    dedupe_key = models.CharField(max_length=255)
    acknowledged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    notified_at = models.DateTimeField(null=True, blank=True)
    notify_attempts = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "dedupe_key"], name="uniq_alert_dedupe")]
        indexes = [
            models.Index(fields=["company", "-created_at"], name="alert_company_recent"),
            models.Index(fields=["notified_at", "created_at"], name="alert_unsent"),
        ]
```

`alerts/admin.py`:

```python
from django.contrib import admin

from alerts.models import Alert, AlertRule


@admin.register(AlertRule)
class AlertRuleAdmin(admin.ModelAdmin):
    list_display = ("name", "company", "type", "severity", "active")
    list_filter = ("type", "active", "company")


@admin.register(Alert)
class AlertAdmin(admin.ModelAdmin):
    list_display = ("created_at", "company", "type", "severity", "employee", "device", "notified_at", "acknowledged_at")
    list_filter = ("type", "severity", "company")
    raw_id_fields = ("employee", "device", "evidence_screenshot", "rule", "acknowledged_by")
```

Add `"alerts",` to INSTALLED_APPS, then run `makemigrations alerts`.

- [ ] **Step 4: Run the full suite.** Expected: all new tests pass. `test_ingest_queues_alert_evaluation` still fails (it needs `alerts.tasks`).

- [ ] **Step 5: Commit**

```bash
git add server/alerts server/argus/settings.py
git commit -m "feat(alerts): AlertRule and Alert models with validated per-type params"
```

---

### Task 5: Alert engine (keyword and tamper), ingest task, sweep, default rules

**Files:**
- Create: `server/alerts/engine.py`, `server/alerts/tasks.py`, `server/alerts/defaults.py`, `server/alerts/signals.py`
- Create: data migration `server/alerts/migrations/0002_default_rules.py`
- Modify: `server/alerts/apps.py` (add `ready()`)
- Test: `server/alerts/tests/test_engine.py`

- [ ] **Step 1: Write failing tests**

`alerts/tests/test_engine.py`:

```python
import uuid
from datetime import timedelta
from unittest import mock

import pytest
from django.utils import timezone

from alerts import engine
from alerts.models import Alert, AlertRule
from capture.models import Screenshot
from monitoring.models import Employee, KeystrokeBlock, ScreenText, TamperEvent

pytestmark = pytest.mark.django_db
T = AlertRule.Type


@pytest.fixture(autouse=True)
def no_email():
    with mock.patch("alerts.engine._queue_notification") as queued:
        yield queued


def kw_rule(company, rule_type, words, **kw):
    return AlertRule.objects.create(company=company, name="kw", type=rule_type, params={"keywords": words}, **kw)


def screen(session, text, at=None, employee=None):
    return ScreenText.objects.create(
        company=session.company, session=session, employee=employee, event_id=uuid.uuid4(),
        captured_at=at or timezone.now(), source="screenshot", text=text,
    )


def keys(session, text, employee=None):
    now = timezone.now()
    return KeystrokeBlock.objects.create(
        company=session.company, session=session, employee=employee, event_id=uuid.uuid4(),
        start=now, end=now, app="chrome.exe", title="ChatGPT", url="https://chatgpt.com/", text=text,
    )


def test_new_company_gets_default_rules(company):
    types = sorted(AlertRule.objects.filter(company=company).values_list("type", flat=True))
    assert types == ["device_offline", "tamper"]


def test_screen_keyword_creates_one_alert_with_evidence(agent_session, company, no_email):
    rahim = Employee.objects.create(company=company, name="Rahim")
    t = timezone.now()
    shot = Screenshot.objects.create(
        company=company, session=agent_session, taken_at=t, monitor=0, object_key="k", size=1, sha256="0" * 64
    )
    rule = kw_rule(company, T.KEYWORD_SCREEN, ["Salary"], severity="high")
    row = screen(agent_session, "Q4 SALARY sheet for staff", at=t, employee=rahim)

    assert engine.evaluate_captured("screen_text", [str(row.event_id)]) == 1
    assert engine.evaluate_captured("screen_text", [str(row.event_id)]) == 0  # deduped
    alert = Alert.objects.get()
    assert (alert.rule, alert.type, alert.severity, alert.employee, alert.device_id) == (
        rule, "keyword_screen", "high", rahim, agent_session.device_id
    )
    assert alert.details["keywords"] == ["Salary"]
    assert "SALARY" in alert.details["snippet"]
    assert alert.evidence_screenshot == shot and alert.occurred_at == t
    no_email.assert_called_once_with(alert.pk)


def test_bangla_keyword_typed(agent_session, company):
    kw_rule(company, T.KEYWORD_KEYS, ["পাসওয়ার্ড"])
    row = keys(agent_session, "আমার পাসওয়ার্ড হলো ...")
    assert engine.evaluate_captured("keystrokes", [str(row.event_id)]) == 1
    assert Alert.objects.get().details["url"] == "https://chatgpt.com/"


def test_keyword_rules_do_not_cross_kinds_companies_or_inactive(agent_session, company, other_company):
    kw_rule(company, T.KEYWORD_KEYS, ["salary"])  # wrong kind for screen text
    kw_rule(company, T.KEYWORD_SCREEN, ["salary"], active=False)
    kw_rule(other_company, T.KEYWORD_SCREEN, ["salary"])
    row = screen(agent_session, "salary")
    assert engine.evaluate_captured("screen_text", [str(row.event_id)]) == 0


def test_no_match_no_alert(agent_session, company):
    kw_rule(company, T.KEYWORD_SCREEN, ["salary"])
    row = screen(agent_session, "nothing to see")
    assert engine.evaluate_captured("screen_text", [str(row.event_id)]) == 0


def test_keyword_with_regex_characters_is_literal(agent_session, company):
    kw_rule(company, T.KEYWORD_SCREEN, ["a.b(c"])
    hit = screen(agent_session, "value a.b(c here")
    miss = screen(agent_session, "value axb(c here")
    assert engine.evaluate_captured("screen_text", [str(hit.event_id), str(miss.event_id)]) == 1


def tamper(session, kind):
    return TamperEvent.objects.create(
        company=session.company, session=session, event_id=uuid.uuid4(), at=timezone.now(), kind=kind
    )


def test_default_tamper_rule_fires_for_any_kind(agent_session):
    ev = tamper(agent_session, "helper_killed")
    assert engine.evaluate_captured("tamper", [str(ev.event_id)]) == 1
    assert Alert.objects.get().details["kind"] == "helper_killed"


def test_tamper_rule_kind_filter(agent_session, company):
    AlertRule.objects.filter(company=company, type=T.TAMPER).update(active=False)
    AlertRule.objects.create(company=company, name="uninstall", type=T.TAMPER, params={"kinds": ["uninstall_attempt"]})
    ev1 = tamper(agent_session, "clock_changed")
    ev2 = tamper(agent_session, "uninstall_attempt")
    assert engine.evaluate_captured("tamper", [str(ev1.event_id), str(ev2.event_id)]) == 1


def test_evaluate_recent_catches_missed_rows(agent_session, company):
    kw_rule(company, T.KEYWORD_SCREEN, ["salary"])
    row = screen(agent_session, "salary")
    ScreenText.objects.filter(pk=row.pk).update(received_at=timezone.now() - timedelta(minutes=5))
    old = screen(agent_session, "salary")
    ScreenText.objects.filter(pk=old.pk).update(received_at=timezone.now() - timedelta(hours=2))
    assert engine.evaluate_recent() == 1


def test_evaluate_ingested_task_runs_each_kind(agent_session, company):
    from alerts.tasks import evaluate_ingested

    kw_rule(company, T.KEYWORD_SCREEN, ["salary"])
    row = screen(agent_session, "salary")
    ev = tamper(agent_session, "helper_killed")
    assert evaluate_ingested({"screen_text": [str(row.event_id)], "tamper": [str(ev.event_id)], "keystrokes": []}) == 2
```

- [ ] **Step 2: Run and check it fails.**

- [ ] **Step 3: Implement**

`alerts/engine.py`:

```python
"""Turns captured rows and periodic checks into Alert rows. Every path goes through create_alert()."""

import logging
import re
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from alerts.models import Alert, AlertRule
from capture.queries import nearest_screenshot
from monitoring.models import KeystrokeBlock, ScreenText, TamperEvent

log = logging.getLogger(__name__)

SNIPPET_RADIUS = 80
# Rows received this long ago are left to the on-ingest task; older rows within the lookback are re-checked.
RECENT_GRACE = timedelta(minutes=2)
RECENT_LOOKBACK = timedelta(minutes=30)

CAPTURED = {
    # kind: (model, rule type, time field)
    "screen_text": (ScreenText, AlertRule.Type.KEYWORD_SCREEN, "captured_at"),
    "keystrokes": (KeystrokeBlock, AlertRule.Type.KEYWORD_KEYS, "end"),
    "tamper": (TamperEvent, AlertRule.Type.TAMPER, "at"),
}


def _queue_notification(alert_id):
    from alerts.tasks import send_alert_notifications

    send_alert_notifications.delay(alert_id)


def create_alert(rule, dedupe_key, *, occurred_at, employee_id=None, device_id=None, details=None, evidence_screenshot_id=None):
    """Create the alert unless one with this dedupe_key exists. Returns the new Alert or None."""
    try:
        with transaction.atomic():
            alert = Alert.objects.create(
                company_id=rule.company_id,
                rule=rule,
                type=rule.type,
                severity=rule.severity,
                employee_id=employee_id,
                device_id=device_id,
                occurred_at=occurred_at,
                details=details or {},
                evidence_screenshot_id=evidence_screenshot_id,
                dedupe_key=dedupe_key,
            )
    except IntegrityError:
        if Alert.objects.filter(company_id=rule.company_id, dedupe_key=dedupe_key).exists():
            return None
        raise
    # A failed enqueue is retried by alerts.tasks.sweep_unsent_notifications.
    transaction.on_commit(lambda: _queue_notification(alert.pk), robust=True)
    return alert


def _keyword_hits(keywords, text):
    """Keywords found in text, case-insensitively and literally, with a snippet around the first hit."""
    found, first = [], None
    for word in keywords:
        m = re.search(re.escape(word), text, re.IGNORECASE)
        if m:
            found.append(word)
            first = first or m
    if not found:
        return [], ""
    lo, hi = max(0, first.start() - SNIPPET_RADIUS), min(len(text), first.end() + SNIPPET_RADIUS)
    snippet = ("…" if lo else "") + text[lo:hi] + ("…" if hi < len(text) else "")
    return found, snippet


def _details(kind, row, rule):
    """The alert details for this row and rule, or None if the rule does not match."""
    if kind == "tamper":
        if rule.params["kinds"] and row.kind not in rule.params["kinds"]:
            return None
        return {"kind": row.kind, "info": row.details}
    found, snippet = _keyword_hits(rule.params["keywords"], row.text)
    if not found:
        return None
    details = {"keywords": found, "snippet": snippet}
    if kind == "keystrokes":
        details.update(app=row.app, title=row.title, url=row.url)
    return details


def _evaluate_rows(kind, rows):
    model, rule_type, time_field = CAPTURED[kind]
    rules_by_company = {}
    created = 0
    for row in rows:
        rules = rules_by_company.get(row.company_id)
        if rules is None:
            rules = list(AlertRule.objects.filter(company_id=row.company_id, type=rule_type, active=True))
            rules_by_company[row.company_id] = rules
        for rule in rules:
            details = _details(kind, row, rule)
            if details is None:
                continue
            at = getattr(row, time_field)
            alert = create_alert(
                rule,
                f"{rule.type}:{rule.pk}:{row.event_id}",
                occurred_at=at,
                employee_id=row.employee_id,
                device_id=row.session.device_id,
                details=details,
                evidence_screenshot_id=nearest_screenshot(row.session_id, at),
            )
            created += alert is not None
    return created


def evaluate_captured(kind, event_ids):
    """Evaluate rows of `kind` ('screen_text', 'keystrokes', 'tamper') by event_id. Returns alerts created."""
    model = CAPTURED[kind][0]
    if not event_ids:
        return 0
    rows = model.objects.filter(event_id__in=event_ids).select_related("session").order_by("pk")
    return _evaluate_rows(kind, rows.iterator(chunk_size=500))


def evaluate_recent(now=None):
    """Safety net for lost on-ingest tasks: re-check rows received 2 to 30 minutes ago."""
    now = now or timezone.now()
    created = 0
    for kind, (model, _, _) in CAPTURED.items():
        rows = model.objects.filter(
            received_at__gte=now - RECENT_LOOKBACK, received_at__lt=now - RECENT_GRACE
        ).select_related("session").order_by("pk")
        created += _evaluate_rows(kind, rows.iterator(chunk_size=500))
    return created
```

`alerts/tasks.py` (Task 6 and Task 7 add more tasks here):

```python
import logging

from celery import shared_task
from django.db import OperationalError

from alerts import engine

log = logging.getLogger(__name__)


@shared_task(
    name="alerts.tasks.evaluate_ingested", autoretry_for=(OperationalError,), retry_backoff=10, max_retries=3
)
def evaluate_ingested(event_ids_by_kind):
    """Queued by ingest_batch after commit: {'keystrokes': [...], 'screen_text': [...], 'tamper': [...]}."""
    created = 0
    for kind, ids in event_ids_by_kind.items():
        if kind in engine.CAPTURED:
            created += engine.evaluate_captured(kind, ids)
    return created


@shared_task(name="alerts.tasks.evaluate_recent")
def evaluate_recent():
    return engine.evaluate_recent()


@shared_task(name="alerts.tasks.send_alert_notifications")
def send_alert_notifications(alert_id):
    """Placeholder until Task 7 adds email; kept so engine.create_alert can enqueue it."""
    return alert_id
```

> Task 7 replaces the body of `send_alert_notifications`. The stub exists only so this task's tests and imports work. This is the one deliberate stub in the plan.

`alerts/defaults.py`:

```python
DEFAULT_RULES = [
    {"name": "PC went offline while in use", "type": "device_offline", "params": {"minutes": 10, "only_open_session": True}, "severity": "high"},
    {"name": "Agent tampering", "type": "tamper", "params": {"kinds": []}, "severity": "high"},
]


def ensure_default_rules(company, rule_model=None):
    """Create the default rules a new company starts with. Safe to call again: it adds none twice."""
    if rule_model is None:
        from alerts.models import AlertRule as rule_model
    for spec in DEFAULT_RULES:
        if not rule_model.objects.filter(company_id=company.pk, type=spec["type"], name=spec["name"]).exists():
            rule_model.objects.create(company_id=company.pk, **spec)
```

`alerts/signals.py`:

```python
from django.db.models.signals import post_save
from django.dispatch import receiver

from alerts.defaults import ensure_default_rules
from companies.models import Company


@receiver(post_save, sender=Company, dispatch_uid="alerts-default-rules")
def create_default_rules(sender, instance, created, raw=False, **kwargs):
    if created and not raw:
        ensure_default_rules(instance)
```

`alerts/apps.py`, add:

```python
    def ready(self):
        from alerts import signals  # noqa: F401
```

`alerts/migrations/0002_default_rules.py` (for companies that already exist):

```python
from django.db import migrations


def forwards(apps, schema_editor):
    from alerts.defaults import ensure_default_rules

    Company = apps.get_model("companies", "Company")
    AlertRule = apps.get_model("alerts", "AlertRule")
    for company in Company.objects.all():
        ensure_default_rules(company, rule_model=AlertRule)


class Migration(migrations.Migration):
    dependencies = [("alerts", "0001_initial"), ("companies", "0001_initial")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
```

(The historical model skips `save()` normalization. The default params above are already canonical.)

- [ ] **Step 4: Run the full suite.** Expected: all pass, including `test_ingest_queues_alert_evaluation`. Some earlier tests may count `AlertRule` rows or create companies expecting no side effects; none exist today, but if one breaks, report it rather than weakening the default-rules behaviour.

- [ ] **Step 5: Commit**

```bash
git add server/alerts
git commit -m "feat(alerts): keyword and tamper evaluation on ingest, recent-row sweep, default rules"
```

---

### Task 6: Offline and unproductive checks, beat schedule

**Files:**
- Modify: `server/alerts/engine.py`, `server/alerts/tasks.py`, `server/argus/settings.py`, `server/argus/celery.py`
- Test: `server/alerts/tests/test_periodic.py`

- [ ] **Step 1: Write failing tests**

`alerts/tests/test_periodic.py`:

```python
import uuid
from datetime import date, datetime, timedelta, timezone as dt_tz
from unittest import mock

import pytest
from django.utils import timezone

from alerts import engine
from alerts.models import Alert, AlertRule
from analytics.models import DailySummary
from devices.models import Device
from monitoring.models import Employee, Session

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def no_email():
    with mock.patch("alerts.engine._queue_notification"):
        yield


def go_quiet(device, minutes_ago, now):
    Device.objects.filter(pk=device.pk).update(status=Device.Status.ONLINE, last_seen=now - timedelta(minutes=minutes_ago))


def test_offline_with_open_session_alerts_once_per_outage(agent_session, device, company):
    rahim = Employee.objects.create(company=company, name="Rahim")
    agent_session.windows_account.employee = rahim
    agent_session.windows_account.save()
    now = timezone.now()
    go_quiet(device, 15, now)

    assert engine.check_offline(now) == 1
    assert engine.check_offline(now + timedelta(minutes=2)) == 0
    alert = Alert.objects.get()
    assert (alert.type, alert.device_id, alert.employee) == ("device_offline", device.pk, rahim)
    device.refresh_from_db()
    assert device.status == Device.Status.OFFLINE

    go_quiet(device, 12, now + timedelta(hours=1))  # came back, then went quiet again: a new outage
    assert engine.check_offline(now + timedelta(hours=1)) == 1


def test_not_offline_yet(agent_session, device):
    now = timezone.now()
    go_quiet(device, 5, now)
    assert engine.check_offline(now) == 0


def test_clean_shutdown_does_not_alert(agent_session, device):
    now = timezone.now()
    Session.objects.filter(pk=agent_session.pk).update(ended_at=now - timedelta(minutes=16))
    go_quiet(device, 15, now)
    assert engine.check_offline(now) == 0


def test_rule_without_session_requirement_alerts(device, company):
    AlertRule.objects.filter(company=company, type="device_offline").update(params={"minutes": 10, "only_open_session": False})
    now = timezone.now()
    go_quiet(device, 15, now)
    assert engine.check_offline(now) == 1


def test_long_dead_and_revoked_devices_ignored(agent_session, device):
    now = timezone.now()
    go_quiet(device, 60 * 48, now)
    assert engine.check_offline(now) == 0
    go_quiet(device, 15, now)
    Device.objects.filter(pk=device.pk).update(revoked=True)
    assert engine.check_offline(now) == 0


def test_status_flips_offline_even_without_rules(device, company):
    AlertRule.objects.filter(company=company).delete()
    now = timezone.now()
    go_quiet(device, 6, now)
    engine.check_offline(now)
    device.refresh_from_db()
    assert device.status == Device.Status.OFFLINE


def summary(employee, day, unproductive_s):
    return DailySummary.objects.create(
        company=employee.company, employee=employee, date=day, unproductive_s=unproductive_s
    )


def test_unproductive_over_alerts_once_per_day(company):
    rahim = Employee.objects.create(company=company, name="Rahim")
    AlertRule.objects.create(company=company, name="slack", type="unproductive_over", params={"minutes": 60})
    now = datetime(2026, 11, 24, 8, 0, tzinfo=dt_tz.utc)  # 14:00 in Dhaka
    summary(rahim, date(2026, 11, 24), 59 * 60)
    assert engine.check_unproductive(now) == 0
    DailySummary.objects.filter(employee=rahim).update(unproductive_s=61 * 60)
    assert engine.check_unproductive(now) == 1
    assert engine.check_unproductive(now) == 0
    alert = Alert.objects.get()
    assert alert.employee == rahim and alert.details == {"date": "2026-11-24", "unproductive_minutes": 61, "limit_minutes": 60}


def test_unproductive_uses_company_local_day(company):
    rahim = Employee.objects.create(company=company, name="Rahim")
    AlertRule.objects.create(company=company, name="slack", type="unproductive_over", params={"minutes": 60})
    summary(rahim, date(2026, 11, 24), 2 * 3600)
    # 19:30 UTC on the 23rd is already 01:30 on the 24th in Dhaka
    assert engine.check_unproductive(datetime(2026, 11, 23, 19, 30, tzinfo=dt_tz.utc)) == 1


def test_beat_schedule_has_alert_jobs():
    from argus.celery import app

    tasks = {e["task"] for e in app.conf.beat_schedule.values()}
    assert {"alerts.tasks.check_offline", "alerts.tasks.check_unproductive", "alerts.tasks.evaluate_recent"} <= tasks
```

Before writing these, check `analytics/models.py`. If `DailySummary` has required fields with no default besides `unproductive_s`, pass zeros for them in `summary()`.

- [ ] **Step 2: Run and check it fails.**

- [ ] **Step 3: Implement**

`argus/settings.py`, append:

```python
# A device that has made no authenticated request for this long is shown offline.
ARGUS_DEVICE_OFFLINE_SECONDS = 300
# Offline alerts only for devices seen within this window, so long-retired PCs do not alert.
ARGUS_OFFLINE_LOOKBACK_HOURS = 24
```

`alerts/engine.py`. Add imports:

```python
from zoneinfo import ZoneInfo

from django.conf import settings

from analytics.models import DailySummary
from devices.models import Device
from monitoring.models import Session
```

Append:

```python
def check_offline(now=None):
    """Mark quiet devices offline, then alert per active device_offline rule. Returns alerts created.

    One alert per outage: the dedupe key holds the device's last_seen, which only changes when it reconnects.
    """
    now = now or timezone.now()
    Device.objects.filter(
        status=Device.Status.ONLINE, last_seen__lt=now - timedelta(seconds=settings.ARGUS_DEVICE_OFFLINE_SECONDS)
    ).update(status=Device.Status.OFFLINE)

    created = 0
    lookback = now - timedelta(hours=settings.ARGUS_OFFLINE_LOOKBACK_HOURS)
    for rule in AlertRule.objects.filter(type=AlertRule.Type.DEVICE_OFFLINE, active=True):
        quiet = Device.objects.filter(
            company_id=rule.company_id,
            revoked=False,
            last_seen__lt=now - timedelta(minutes=rule.params["minutes"]),
            last_seen__gte=lookback,
        )
        for device in quiet:
            latest = (
                Session.objects.filter(device=device)
                .select_related("windows_account")
                .order_by("-started_at", "-pk")
                .first()
            )
            in_use = latest is not None and latest.ended_at is None
            if rule.params["only_open_session"] and not in_use:
                continue  # normal shutdown or logoff: the agent closed the session
            alert = create_alert(
                rule,
                f"device_offline:{rule.pk}:{device.pk}:{device.last_seen.isoformat()}",
                occurred_at=device.last_seen,
                employee_id=latest.windows_account.employee_id if in_use else None,
                device_id=device.pk,
                details={
                    "hostname": device.hostname,
                    "last_seen": device.last_seen.isoformat(),
                    "user_logged_in": in_use,
                },
            )
            created += alert is not None
    return created


def check_unproductive(now=None):
    """Alert once per employee per company-local day when today's unproductive time passes the rule's limit."""
    now = now or timezone.now()
    created = 0
    rules = AlertRule.objects.filter(type=AlertRule.Type.UNPRODUCTIVE_OVER, active=True).select_related("company")
    for rule in rules:
        today = now.astimezone(ZoneInfo(rule.company.timezone)).date()
        limit_s = rule.params["minutes"] * 60
        over = DailySummary.objects.filter(company_id=rule.company_id, date=today, unproductive_s__gt=limit_s)
        for s in over:
            alert = create_alert(
                rule,
                f"unproductive_over:{rule.pk}:{s.employee_id}:{today.isoformat()}",
                occurred_at=now,
                employee_id=s.employee_id,
                details={
                    "date": today.isoformat(),
                    "unproductive_minutes": s.unproductive_s // 60,
                    "limit_minutes": rule.params["minutes"],
                },
            )
            created += alert is not None
    return created
```

The unproductive test expects 59 minutes not to fire, so the comparison is `__gt` (strictly over the limit).

`alerts/tasks.py`, append:

```python
@shared_task(name="alerts.tasks.check_offline")
def check_offline():
    return engine.check_offline()


@shared_task(name="alerts.tasks.check_unproductive")
def check_unproductive():
    return engine.check_unproductive()
```

`argus/celery.py`. Add to `beat_schedule`:

```python
    "check-offline": {"task": "alerts.tasks.check_offline", "schedule": 120.0},
    "check-unproductive": {"task": "alerts.tasks.check_unproductive", "schedule": 300.0},
    "evaluate-recent": {"task": "alerts.tasks.evaluate_recent", "schedule": 600.0},
```

- [ ] **Step 4: Run the full suite.** Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add server/alerts server/argus/settings.py server/argus/celery.py
git commit -m "feat(alerts): device-offline and unproductive-time checks on beat"
```

---

### Task 7: Email notifications

**Files:**
- Create: `server/alerts/notify.py`
- Modify: `server/alerts/tasks.py`, `server/argus/settings.py`, `server/argus/celery.py`, `server/docker-compose.dev.yml`
- Test: `server/alerts/tests/test_notify.py`

- [ ] **Step 1: Write failing tests**

`alerts/tests/test_notify.py`:

```python
import smtplib
from datetime import timedelta
from unittest import mock

import pytest
from django.utils import timezone

from accounts.models import Role, User
from alerts import notify
from alerts.models import Alert, AlertRule
from alerts.tasks import send_alert_notifications, sweep_unsent_notifications
from monitoring.models import Employee

pytestmark = pytest.mark.django_db


@pytest.fixture
def admins(company, other_company):
    User.objects.create_user("admin@este.test", "pw-1234567!", role=Role.COMPANY_ADMIN, company=company)
    User.objects.create_user("off@este.test", "pw-1234567!", role=Role.COMPANY_ADMIN, company=company, is_active=False)
    User.objects.create_user("mgr@este.test", "pw-1234567!", role=Role.MANAGER, company=company)
    User.objects.create_user("x@other.test", "pw-1234567!", role=Role.COMPANY_ADMIN, company=other_company)


def make_alert(company, rule=None, **kw):
    rule = rule or AlertRule.objects.get(company=company, type="tamper")
    defaults = dict(company=company, rule=rule, type=rule.type, severity=rule.severity, dedupe_key=str(kw.pop("key", "k")))
    defaults.update(kw)
    return Alert.objects.create(**defaults)


def test_sends_to_active_company_admins_by_default(company, device, admins, mailoutbox):
    rahim = Employee.objects.create(company=company, name="Rahim")
    alert = make_alert(company, employee=rahim, device=device, details={"kind": "helper_killed", "info": {}})
    assert notify.send_alert_email(alert.pk) is True
    (mail,) = mailoutbox
    assert mail.to == ["admin@este.test"]
    assert "[Argus]" in mail.subject and "HIGH" in mail.subject and "Rahim" in mail.subject
    assert "PC-01" in mail.body and f"/app/alerts/{alert.pk}" in mail.body
    alert.refresh_from_db()
    assert alert.notified_at is not None and alert.notify_attempts == 1


def test_rule_emails_override_admins(company, admins, mailoutbox):
    rule = AlertRule.objects.create(
        company=company, name="kw", type="keyword_screen", params={"keywords": ["salary"]}, notify_emails=["boss@este.test"]
    )
    alert = make_alert(company, rule=rule, details={"keywords": ["salary"], "snippet": "the salary list"})
    notify.send_alert_email(alert.pk)
    assert mailoutbox[0].to == ["boss@este.test"]
    assert "the salary list" in mailoutbox[0].body


def test_never_sends_twice(company, admins, mailoutbox):
    alert = make_alert(company)
    assert notify.send_alert_email(alert.pk) is True
    assert notify.send_alert_email(alert.pk) is False
    assert len(mailoutbox) == 1


def test_no_recipients_marks_done_without_sending(company, mailoutbox):
    alert = make_alert(company)
    assert notify.send_alert_email(alert.pk) is False
    alert.refresh_from_db()
    assert alert.notified_at is not None and mailoutbox == []


def test_smtp_failure_leaves_alert_unsent_and_counts_attempt(company, admins):
    alert = make_alert(company)
    with mock.patch("alerts.notify.send_mail", side_effect=smtplib.SMTPServerDisconnected("down")):
        with pytest.raises(smtplib.SMTPException):
            notify.send_alert_email(alert.pk)
    alert.refresh_from_db()
    assert alert.notified_at is None and alert.notify_attempts == 1


def test_task_retries_on_smtp_error(company, admins):
    alert = make_alert(company)
    with mock.patch("alerts.notify.send_mail", side_effect=smtplib.SMTPServerDisconnected("down")), mock.patch.object(
        send_alert_notifications, "retry", side_effect=RuntimeError("retry called")
    ) as retry:
        with pytest.raises(RuntimeError, match="retry called"):
            send_alert_notifications.run(alert.pk)
    retry.assert_called_once()


def test_sweep_sends_old_unsent_and_skips_others(company, admins, mailoutbox):
    now = timezone.now()
    due = make_alert(company, key="due", created_at=now - timedelta(minutes=10))
    make_alert(company, key="fresh", created_at=now - timedelta(minutes=1))
    make_alert(company, key="stale", created_at=now - timedelta(days=2))
    make_alert(company, key="gaveup", created_at=now - timedelta(minutes=10), notify_attempts=5)
    assert sweep_unsent_notifications() == 1
    assert len(mailoutbox) == 1 and f"/app/alerts/{due.pk}" in mailoutbox[0].body


def test_sweep_continues_after_one_failure(company, admins, mailoutbox):
    now = timezone.now()
    a = make_alert(company, key="a", created_at=now - timedelta(minutes=10))
    b = make_alert(company, key="b", created_at=now - timedelta(minutes=9))
    real = notify.send_mail
    calls = []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise smtplib.SMTPServerDisconnected("down")
        return real(*args, **kwargs)

    with mock.patch("alerts.notify.send_mail", side_effect=flaky):
        assert sweep_unsent_notifications() == 1
    assert len(mailoutbox) == 1
```

- [ ] **Step 2: Run and check it fails.**

- [ ] **Step 3: Implement**

`argus/settings.py`. Replace the single `DEFAULT_FROM_EMAIL` line with:

```python
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "argus@nexityservices.com")
EMAIL_BACKEND = os.environ.get("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = os.environ.get("EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "1") == "1"
EMAIL_TIMEOUT = 20

# Used to build links in emails.
ARGUS_PUBLIC_BASE_URL = os.environ.get("ARGUS_PUBLIC_BASE_URL", "https://argus.nexityservices.com").rstrip("/")
ARGUS_ALERT_EMAIL_MAX_ATTEMPTS = 5
```

`docker-compose.dev.yml`. Add to the `x-app-env` block:

```yaml
  EMAIL_BACKEND: django.core.mail.backends.console.EmailBackend
  ARGUS_PUBLIC_BASE_URL: http://localhost:8000
```

`alerts/notify.py`:

```python
import logging
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from accounts.models import Role, User
from alerts.models import Alert

log = logging.getLogger(__name__)


def recipients_for(alert):
    """The rule's notify_emails, or else every active admin of the alert's company."""
    if alert.rule is not None and alert.rule.notify_emails:
        return sorted(set(alert.rule.notify_emails))
    return sorted(
        User.objects.filter(company_id=alert.company_id, role=Role.COMPANY_ADMIN, is_active=True).values_list(
            "email", flat=True
        )
    )


def _detail_lines(alert):
    d = alert.details
    if alert.type in ("keyword_screen", "keyword_keys"):
        lines = [f"Keywords: {', '.join(d.get('keywords', []))}", f"Text: {d.get('snippet', '')}"]
        if alert.type == "keyword_keys":
            lines.append(f"Typed in: {d.get('app', '')} — {d.get('title', '')} {d.get('url', '')}".rstrip())
        return lines
    if alert.type == "tamper":
        return [f"What happened: {d.get('kind', '')}"]
    if alert.type == "device_offline":
        state = "a user was logged in" if d.get("user_logged_in") else "no open session"
        return [f"Last seen: {d.get('last_seen', '')} ({state})"]
    if alert.type == "unproductive_over":
        return [f"Unproductive today: {d.get('unproductive_minutes')} min (limit {d.get('limit_minutes')} min)"]
    return []


def render(alert):
    tz = ZoneInfo(alert.company.timezone)
    who = alert.employee.name if alert.employee else "Unmapped user"
    title = alert.get_type_display()
    subject = f"[Argus][{alert.severity.upper()}] {title} — {who}"
    body = "\n".join(
        [
            f"{title}",
            f"Rule: {alert.rule.name if alert.rule else '(deleted rule)'}",
            f"Employee: {who}",
            f"PC: {alert.device.hostname if alert.device else '-'}",
            f"When: {alert.occurred_at.astimezone(tz):%Y-%m-%d %H:%M} ({alert.company.timezone})",
            *_detail_lines(alert),
            "",
            f"Open in Argus: {settings.ARGUS_PUBLIC_BASE_URL}/app/alerts/{alert.pk}",
        ]
    )
    return subject, body


def send_alert_email(alert_id):
    """Email one alert. Returns True if sent, False if it was already handled or had no recipients.

    SMTP errors propagate (the caller retries). The row lock means concurrent callers never send twice.
    """
    Alert.objects.filter(pk=alert_id, notified_at__isnull=True).update(notify_attempts=F("notify_attempts") + 1)
    with transaction.atomic():
        alert = (
            Alert.objects.select_for_update(skip_locked=True, of=("self",))
            .select_related("company", "rule", "employee", "device")
            .filter(pk=alert_id, notified_at__isnull=True)
            .first()
        )
        if alert is None:
            return False
        recipients = recipients_for(alert)
        if recipients:
            subject, body = render(alert)
            send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, recipients)
        else:
            log.warning("alert %s has no recipients; marking handled", alert_id)
        alert.notified_at = timezone.now()
        alert.save(update_fields=["notified_at"])
        return bool(recipients)
```

Note: `select_for_update(of=("self",))` is needed because nullable `select_related` joins cannot be locked in PostgreSQL. If Django rejects `of=` with these joins, drop the `select_related` from the locking query and fetch the related objects afterwards.

`alerts/tasks.py`. Replace the stub `send_alert_notifications` and add the sweep. Add these imports at the top: `import smtplib`, `from datetime import timedelta`, `from django.conf import settings`, `from django.utils import timezone`, `from alerts import notify`, `from alerts.models import Alert`.

```python
UNSENT_MIN_AGE = timedelta(minutes=5)
UNSENT_MAX_AGE = timedelta(hours=24)


@shared_task(bind=True, name="alerts.tasks.send_alert_notifications", max_retries=3)
def send_alert_notifications(self, alert_id):
    try:
        return notify.send_alert_email(alert_id)
    except (smtplib.SMTPException, OSError) as exc:
        raise self.retry(exc=exc, countdown=60 * 2**self.request.retries)


@shared_task(name="alerts.tasks.sweep_unsent_notifications")
def sweep_unsent_notifications():
    """Send alerts whose email was never queued or ran out of task retries. Returns emails sent."""
    now = timezone.now()
    pending = Alert.objects.filter(
        notified_at__isnull=True,
        notify_attempts__lt=settings.ARGUS_ALERT_EMAIL_MAX_ATTEMPTS,
        created_at__lt=now - UNSENT_MIN_AGE,
        created_at__gte=now - UNSENT_MAX_AGE,
    ).order_by("created_at").values_list("pk", flat=True)
    sent = 0
    for pk in list(pending[:500]):
        try:
            sent += notify.send_alert_email(pk)
        except Exception:
            log.exception("alert email failed alert=%s", pk)
    return sent
```

`test_task_retries_on_smtp_error` calls `send_alert_notifications.run(alert.pk)` with `retry` patched. Because the task is `bind=True`, `.run` passes `self` automatically; confirm it behaves this way.

`argus/celery.py`. Add to `beat_schedule`:

```python
    "sweep-unsent-alert-emails": {"task": "alerts.tasks.sweep_unsent_notifications", "schedule": 600.0},
```

- [ ] **Step 4: Run the full suite.** Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add server/alerts server/argus server/docker-compose.dev.yml
git commit -m "feat(alerts): email notifications with retry, unsent sweep and double-send lock"
```

---

### Task 8: Retention, remapping coverage, spec notes

**Files:**
- Modify: `server/ops/retention.py`
- Modify: `docs/superpowers/specs/2026-11-24-argus-phase1-design.md`
- Test: `server/ops/tests/test_retention.py`, `server/monitoring/tests/test_ingest.py` (or wherever `map_windows_account` is tested; find it with `grep -rn map_windows_account server/*/tests`)

- [ ] **Step 1: Write failing tests**

Append to `ops/tests/test_retention.py`. Reuse that file's existing imports and helpers; add `uuid`, `timedelta`, `timezone` imports if missing.

```python
def test_purges_old_alerts_and_tamper_events(agent_session, company):
    from alerts.models import Alert
    from monitoring.models import TamperEvent

    now = timezone.now()
    old, new = now - timedelta(days=400), now - timedelta(days=1)
    Alert.objects.create(company=company, type="tamper", severity="high", dedupe_key="old", created_at=old)
    Alert.objects.create(company=company, type="tamper", severity="high", dedupe_key="new", created_at=new)
    for at in (old, new):
        TamperEvent.objects.create(company=company, session=agent_session, event_id=uuid.uuid4(), at=at, kind="other")
    result = purge_company(company, now=now)
    assert result["alerts"] == 1 and result["tamper"] == 1
    assert list(Alert.objects.values_list("dedupe_key", flat=True)) == ["new"]
    assert TamperEvent.objects.count() == 1
```

Append next to the existing `map_windows_account` tests:

```python
def test_mapping_reattributes_tamper_events(agent_session, company):
    from monitoring.models import Employee, TamperEvent
    from monitoring.services import map_windows_account

    ev = TamperEvent.objects.create(
        company=company, session=agent_session, event_id=uuid.uuid4(), at=timezone.now(), kind="other"
    )
    rahim = Employee.objects.create(company=company, name="Rahim")
    map_windows_account(agent_session.windows_account, rahim)
    ev.refresh_from_db()
    assert ev.employee == rahim
```

- [ ] **Step 2: Run them.** The retention test should fail. The mapping test should already pass (Task 3 added `TamperEvent` to `CAPTURED_MODELS`). That is fine: it is a regression guard.

- [ ] **Step 3: Implement**

`ops/retention.py`. Import `from alerts.models import Alert` and `TamperEvent`. Add these entries to the returned dict, before `"sessions"`:

```python
        "tamper": _purge_rows(TamperEvent.objects.filter(**c, at__lt=data_cutoff)),
        "alerts": _purge_rows(Alert.objects.filter(**c, created_at__lt=data_cutoff)),
```

Spec (`docs/superpowers/specs/2026-11-24-argus-phase1-design.md`):
- In §5.2, after the `KeystrokeBlock` bullet, add: `- **TamperEvent:** employee, at, kind (service_stop_attempt / helper_killed / uninstall_attempt / clock_changed / capture_blocked / config_tampered / other), details. Sent by the agent as event type "tamper".`
- In the `Alert` bullet, append: `, occurred_at, dedupe_key (unique per company: re-evaluation never duplicates), notified_at, notify_attempts`.
- In §5.4, replace the `evaluate_alerts` bullet with:
  - `evaluate_ingested` queued after each ingest commit (keyword and tamper rules), plus `evaluate_recent` every 10 min as a safety net
  - `check_offline` every 2 min: only while a session is open, by default, one alert per outage
  - `check_unproductive` every 5 min
  - `sweep_unsent_notifications` every 10 min
- In §5.3, in the `/api/agent/events` row, add `tamper` to the event list and note: optional `health` object (≤ 16 KB) stored on the Device.

- [ ] **Step 4: Run the full suite.** Expected: all pass, no missing migrations.

- [ ] **Step 5: Commit**

```bash
git add server/ops server/monitoring docs/superpowers/specs/2026-11-24-argus-phase1-design.md
git commit -m "feat(ops): purge alerts and tamper events; document search and alert design"
```

---

## Self-review notes (for the controller)

- **Spec coverage:**
  - §5.2: `tsv` + GIN on ScreenText/KeystrokeBlock (Task 1); AlertRule/Alert (Task 4).
  - §5.4: evaluate on ingest (Tasks 3, 5); `check_offline` every 2 min (Task 6).
  - §6.4: search with thumbnail and jump-to-video (Task 2).
  - Email notifications (Task 7). Rule type `unproductive_over` (Task 6). Retention (Task 8).
- **Deliberate limits:**
  - Manager scoping hides alerts with no employee (unmapped accounts, offline with no open session) from managers; company admins see them.
  - Keyword matching is a literal, case-insensitive substring, so "ass" matches "class".
  - Evidence screenshots are attached only if the screenshot has already been uploaded when the rule runs. The dashboard (Plan 4) can look up the nearest one at view time.
  - Keyword and tamper alerts dedupe on the condition, not the row: one alert per rule, session (and tamper kind) and 15-minute UTC bucket of the capture time (`ALERT_BUCKET` in `alerts/engine.py`). OCR repeats every 30 s, so per-row keys would flood email. Later matches in a bucket that already has an alert are absorbed, not merged: the alert keeps the first match's keywords, snippet and evidence, and records no count. A burst that straddles a bucket boundary gives two alerts.
  - An alert email is retried by the task (3 retries) and then by the unsent sweep, up to `ARGUS_ALERT_EMAIL_MAX_ATTEMPTS` (10) attempts and only for 24 h after the alert was created. Reaching the cap logs one error; the alert stays visible in the dashboard, unsent.
- **Out of scope here:** dashboard views and the alert editor UI (Plan 4); WebSocket alert push (Plan 7); agent-side tamper detection (Plans 5–6).
