# Argus Plan 2: Server Media & Data Jobs — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let agents upload screenshots and video segments straight to S3-compatible storage through presigned URLs. On top of that, add:
- video thumbnails
- productivity rules and per-employee daily summaries
- nightly retention purge
- a storage-capacity alert

**Architecture:**
- **Storage:** an S3 API (SeaweedFS in Docker for dev and the VPS; DigitalOcean Spaces or B2 later through settings only).
- **Upload flow:**
  1. `POST /api/agent/upload-url` validates the metadata. It returns a presigned PUT URL and a signed `upload_token`, so the server keeps no pending-upload table.
  2. The agent PUTs the file.
  3. `POST /api/agent/upload-done` checks the object's size with HEAD and creates the row. Idempotent by `(company, sha256)`.
- **Background work:** Celery on Redis runs the thumbnails (ffmpeg), the rollups (every 10 min, today + yesterday in each company's time zone), the retention purge (nightly) and the storage watch (hourly).

**Tech Stack:** Django 5.2, DRF, Celery 5, Redis 7, boto3, SeaweedFS (S3 gateway), ffmpeg, pytest.

**Spec:** `docs/superpowers/specs/2026-11-24-argus-phase1-design.md`
**Previous plan:** `docs/superpowers/plans/2026-11-24-argus-01-server-foundation.md` (done, merged to `master`)

**Decisions made in this plan:**
- **MinIO → SeaweedFS.** The public `minio/minio` Docker image is no longer pullable. SeaweedFS is Apache-2.0 and actively maintained.
- **No monthly partitioning.** Postgres requires unique constraints on a partitioned table to include the partition key, which conflicts with the unique `event_id` that makes ingest idempotent. Batched deletes are enough at this scale.
- **The server does not re-hash uploaded bytes.** `sha256` is the agent's claim, used for idempotency and the object key. Size is verified with HEAD.

## Conventions

- Work in `/Users/sttrinity/Desktop/Matteit/Nexity/hrm`, on branch `feat/server-media`.
- **RUN-TESTS** = `cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm/server && docker compose -f docker-compose.dev.yml run --rm web pytest`. Add a path to run one file.
- **MAKEMIGRATIONS** = `cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm/server && docker compose -f docker-compose.dev.yml run --rm web python manage.py makemigrations <app>`
- Each new app has `__init__.py`, `apps.py` (with `default_auto_field = "django.db.models.BigAutoField"`), `migrations/__init__.py`, `tests/__init__.py`.
- Commit messages end with a blank line, then `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Never use the local Mac Python. Docker Desktop must be running.

## File structure

```
server/
  Dockerfile                      # + ffmpeg
  docker-compose.dev.yml          # + redis, s3 (SeaweedFS), worker, beat
  dev/seaweedfs-s3.json           # dev S3 identity
  requirements.txt                # + celery, redis, boto3
  argus/celery.py                 # Celery app + beat schedule
  argus/__init__.py               # exposes celery_app
  capture/                        # Screenshot, VideoSegment, S3 storage helpers, upload endpoints, thumbnail task
    storage.py models.py serializers.py views.py tasks.py admin.py
  analytics/                      # ProductivityRule, DailySummary, classifier, rollups
    models.py classify.py rollup.py tasks.py admin.py
  ops/                            # retention purge, storage watch
    retention.py storage_watch.py tasks.py
```

---

### Task 1: Infrastructure (Redis, SeaweedFS, Celery, ffmpeg)

**Files:**
- Modify: `server/requirements.txt`, `server/Dockerfile`, `server/docker-compose.dev.yml`, `server/argus/settings.py`, `server/argus/__init__.py`
- Create: `server/argus/celery.py`, `server/dev/seaweedfs-s3.json`
- Test: `server/argus/tests/test_infra.py`

- [ ] **Step 1: Write the failing test**

`server/argus/tests/test_infra.py`:
```python
import shutil
import subprocess

import redis
from django.conf import settings

from argus.celery import app


def test_celery_app_configured():
    assert app.main == "argus"
    assert "rollup-recent" in app.conf.beat_schedule


def test_redis_reachable():
    assert redis.Redis.from_url(settings.CELERY_BROKER_URL).ping() is True


def test_ffmpeg_installed():
    assert shutil.which("ffmpeg")
    out = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, check=True)
    assert "ffmpeg version" in out.stdout
```

- [ ] **Step 2: Run it to verify it fails**

Run: RUN-TESTS `argus/tests/test_infra.py`
Expected: collection error `ModuleNotFoundError: No module named 'redis'`

- [ ] **Step 3: Update dependencies and the image**

Append to `server/requirements.txt`:
```
celery>=5.4,<6
redis>=5,<7
boto3>=1.35,<2
```

Replace `server/Dockerfile`:
```dockerfile
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt requirements-dev.txt ./
RUN pip install --no-cache-dir -r requirements-dev.txt
COPY . .
CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]
```

`server/dev/seaweedfs-s3.json`:
```json
{
  "identities": [
    {
      "name": "argus",
      "credentials": [{ "accessKey": "argus-dev", "secretKey": "argus-dev-secret" }],
      "actions": ["Admin", "Read", "Write", "List", "Tagging"]
    }
  ]
}
```

Replace `server/docker-compose.dev.yml`:
```yaml
x-app-env: &app-env
  DJANGO_DEBUG: "1"
  DJANGO_SECRET_KEY: dev-insecure-secret-key
  ARGUS_DEVICE_KEY_SECRET: dev-device-key-secret
  POSTGRES_HOST: db
  POSTGRES_DB: argus
  POSTGRES_USER: argus
  POSTGRES_PASSWORD: argus
  REDIS_URL: redis://redis:6379/0
  S3_ENDPOINT_URL: http://s3:8333
  S3_PUBLIC_ENDPOINT_URL: http://s3:8333
  S3_ACCESS_KEY: argus-dev
  S3_SECRET_KEY: argus-dev-secret
  S3_BUCKET: argus

x-app: &app
  build: .
  volumes:
    - .:/app
  environment: *app-env
  depends_on:
    db:
      condition: service_healthy
    redis:
      condition: service_started
    s3:
      condition: service_started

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
  redis:
    image: redis:7-alpine
  s3:
    image: chrislusf/seaweedfs:latest
    command: "server -dir=/data -s3 -s3.port=8333 -s3.config=/etc/seaweedfs/s3.json -filer.encryptVolumeData"
    volumes:
      - ./dev/seaweedfs-s3.json:/etc/seaweedfs/s3.json:ro
      - s3data:/data
  web:
    <<: *app
    ports:
      - "8000:8000"
  worker:
    <<: *app
    command: celery -A argus worker -l info
  beat:
    <<: *app
    command: celery -A argus beat -l info

volumes:
  s3data:
```

Note: `chrislusf/seaweedfs:latest` is fine for dev. Plan 8 pins an exact version for production. If `-filer.encryptVolumeData` is rejected by the installed version, check with `docker compose -f docker-compose.dev.yml run --rm s3 server -h`. Use the flag the version prints for encrypting volume data, and report the change.

- [ ] **Step 4: Add the Celery app and settings**

`server/argus/celery.py`:
```python
import os

from celery import Celery
from celery.schedules import crontab

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "argus.settings")

app = Celery("argus")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

app.conf.beat_schedule = {
    "rollup-recent": {"task": "analytics.tasks.rollup_recent", "schedule": 600.0},
    # 21:00 UTC = 03:00 Asia/Dhaka, the quietest hour for the first customer
    "retention-purge": {"task": "ops.tasks.retention_purge", "schedule": crontab(hour=21, minute=0)},
    "storage-watch": {"task": "ops.tasks.storage_watch", "schedule": crontab(minute=5)},
}
```

Replace `server/argus/__init__.py`:
```python
from argus.celery import app as celery_app

__all__ = ("celery_app",)
```

Append to `server/argus/settings.py`:
```python

# Celery / Redis
REDIS_URL = os.environ.get("REDIS_URL", "redis://redis:6379/0")
CELERY_BROKER_URL = REDIS_URL
CELERY_TIMEZONE = "UTC"
CELERY_TASK_ACKS_LATE = True

CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL}}

# S3-compatible object storage (SeaweedFS in dev/VPS; Spaces/B2 later)
ARGUS_S3 = {
    "endpoint_url": os.environ.get("S3_ENDPOINT_URL", "http://s3:8333"),
    # Host the *agent* uses for presigned URLs; must match what the agent connects to.
    "public_endpoint_url": os.environ.get("S3_PUBLIC_ENDPOINT_URL", os.environ.get("S3_ENDPOINT_URL", "http://s3:8333")),
    "access_key": os.environ.get("S3_ACCESS_KEY", ""),
    "secret_key": os.environ.get("S3_SECRET_KEY", ""),
    "bucket": os.environ.get("S3_BUCKET", "argus"),
    "region": os.environ.get("S3_REGION", "us-east-1"),
}
ARGUS_UPLOAD_URL_TTL_SECONDS = 600
ARGUS_UPLOAD_TOKEN_MAX_AGE_SECONDS = 3600
ARGUS_UPLOAD_MAX_BYTES = {"screenshot": 5 * 1024 * 1024, "video": 200 * 1024 * 1024}
ARGUS_STORAGE_CAPACITY_BYTES = int(os.environ.get("ARGUS_STORAGE_CAPACITY_BYTES", str(200 * 1024**3)))
ARGUS_STORAGE_ALERT_RATIO = 0.85

DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "argus@nexityservices.com")
```

- [ ] **Step 5: Rebuild and run the tests**

Run: `cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm/server && docker compose -f docker-compose.dev.yml build web`
Then: RUN-TESTS
Expected: all pass. That is the 72 earlier tests plus the 3 new ones, so `75 passed`.

- [ ] **Step 6: Commit**

```bash
cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm && git add server && git commit -m "feat(server): add Redis, SeaweedFS S3, Celery app and ffmpeg to dev stack"
```

---

### Task 2: S3 storage helpers

**Files:**
- Create: `server/capture/__init__.py`, `server/capture/apps.py`, `server/capture/storage.py`, `server/capture/migrations/__init__.py`, `server/capture/tests/__init__.py`
- Modify: `server/argus/settings.py` (INSTALLED_APPS), `server/conftest.py`
- Test: `server/capture/tests/test_storage.py`

- [ ] **Step 1: Add an isolated-bucket fixture**

Append to `server/conftest.py`:
```python


import uuid as _uuid


@pytest.fixture
def s3(settings):
    """A fresh, empty bucket per test, deleted afterwards."""
    from capture import storage

    settings.ARGUS_S3 = {**settings.ARGUS_S3, "bucket": f"argus-test-{_uuid.uuid4().hex[:12]}"}
    storage.ensure_bucket()
    yield storage
    client = storage.internal_client()
    bucket = storage.bucket_name()
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket):
        keys = [o["Key"] for o in page.get("Contents", [])]
        if keys:
            storage.delete_keys(keys)
    client.delete_bucket(Bucket=bucket)
```

- [ ] **Step 2: Write the failing tests**

`server/capture/tests/test_storage.py`:
```python
import urllib.request


def http_put(url, data, headers):
    req = urllib.request.Request(url, data=data, method="PUT", headers=headers)
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status


def test_put_and_size(s3):
    s3.put_bytes("a/b.txt", b"hello", "text/plain")
    assert s3.object_size("a/b.txt") == 5


def test_missing_object_size_is_none(s3):
    assert s3.object_size("nope/missing.bin") is None


def test_presigned_put_upload(s3):
    url = s3.presign_put("up/x.webp", "image/webp", ttl=60)
    assert http_put(url, b"\x00" * 10, {"Content-Type": "image/webp"}) == 200
    assert s3.object_size("up/x.webp") == 10


def test_presigned_get(s3):
    s3.put_bytes("g/y.txt", b"data", "text/plain")
    with urllib.request.urlopen(s3.presign_get("g/y.txt", ttl=60), timeout=10) as resp:
        assert resp.read() == b"data"


def test_delete_keys(s3):
    for i in range(3):
        s3.put_bytes(f"d/{i}", b"x", "application/octet-stream")
    s3.delete_keys(["d/0", "d/1", "d/2"])
    assert all(s3.object_size(f"d/{i}") is None for i in range(3))


def test_delete_keys_empty_is_noop(s3):
    s3.delete_keys([])


def test_download_to(s3, tmp_path):
    s3.put_bytes("dl/z.bin", b"abc", "application/octet-stream")
    target = tmp_path / "z.bin"
    s3.download_to("dl/z.bin", str(target))
    assert target.read_bytes() == b"abc"
```

- [ ] **Step 3: Run them to verify they fail**

Run: RUN-TESTS `capture/tests/test_storage.py`
Expected: errors `ModuleNotFoundError: No module named 'capture'`

- [ ] **Step 4: Implement**

`server/capture/__init__.py`, `server/capture/migrations/__init__.py`, `server/capture/tests/__init__.py`: empty files.

`server/capture/apps.py`:
```python
from django.apps import AppConfig


class CaptureConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "capture"
```

`server/capture/storage.py`:
```python
"""Thin wrapper over the S3 API. All object-storage access in Argus goes through here."""
import time

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, EndpointConnectionError
from django.conf import settings

_BOTO_CONFIG = Config(
    signature_version="s3v4",
    s3={"addressing_style": "path"},
    # Newer boto3 adds CRC checksums by default; S3-compatible servers and presigned PUTs dislike that.
    request_checksum_calculation="when_required",
    response_checksum_validation="when_required",
    retries={"max_attempts": 3, "mode": "standard"},
)


def _client(endpoint_url):
    cfg = settings.ARGUS_S3
    return boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        aws_access_key_id=cfg["access_key"],
        aws_secret_access_key=cfg["secret_key"],
        region_name=cfg["region"],
        config=_BOTO_CONFIG,
    )


def internal_client():
    return _client(settings.ARGUS_S3["endpoint_url"])


def public_client():
    return _client(settings.ARGUS_S3["public_endpoint_url"])


def bucket_name():
    return settings.ARGUS_S3["bucket"]


def ensure_bucket(wait_seconds=30):
    """Create the bucket if missing. Retries while the S3 service is still starting."""
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            client = internal_client()
            try:
                client.head_bucket(Bucket=bucket_name())
            except ClientError:
                client.create_bucket(Bucket=bucket_name())
            return
        except (EndpointConnectionError, ClientError):
            if time.monotonic() > deadline:
                raise
            time.sleep(1)


def presign_put(key, content_type, ttl):
    return public_client().generate_presigned_url(
        "put_object",
        Params={"Bucket": bucket_name(), "Key": key, "ContentType": content_type},
        ExpiresIn=ttl,
        HttpMethod="PUT",
    )


def presign_get(key, ttl=300):
    return public_client().generate_presigned_url(
        "get_object", Params={"Bucket": bucket_name(), "Key": key}, ExpiresIn=ttl
    )


def object_size(key):
    """Size in bytes, or None if the object does not exist."""
    try:
        return internal_client().head_object(Bucket=bucket_name(), Key=key)["ContentLength"]
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
            return None
        raise


def put_bytes(key, data, content_type):
    internal_client().put_object(Bucket=bucket_name(), Key=key, Body=data, ContentType=content_type)


def download_to(key, path):
    internal_client().download_file(bucket_name(), key, path)


def delete_keys(keys):
    keys = list(keys)
    client = internal_client()
    for i in range(0, len(keys), 1000):
        chunk = keys[i : i + 1000]
        client.delete_objects(Bucket=bucket_name(), Delete={"Objects": [{"Key": k} for k in chunk], "Quiet": True})
```

Modify `server/argus/settings.py`: append `"capture",` after `"devices",` in `INSTALLED_APPS`.

- [ ] **Step 5: Run the tests to verify they pass**

Run: RUN-TESTS
Expected: all pass (`82 passed`).

- [ ] **Step 6: Commit**

```bash
cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm && git add server && git commit -m "feat(server): S3 storage helpers with presigned PUT/GET and isolated test buckets"
```

---

### Task 3: Screenshot and VideoSegment models

**Files:**
- Create: `server/capture/models.py`, `server/capture/admin.py`
- Modify: `server/monitoring/services.py` (`CAPTURED_MODELS`)
- Test: `server/capture/tests/test_models.py`

- [ ] **Step 1: Write the failing tests**

`server/capture/tests/test_models.py`:
```python
import uuid

import pytest
from django.db import IntegrityError
from django.utils import timezone

from capture.models import Screenshot, VideoSegment
from monitoring.models import Employee, Session, WindowsAccount
from monitoring.services import map_windows_account

pytestmark = pytest.mark.django_db


@pytest.fixture
def session(company, device):
    wa = WindowsAccount.objects.create(company=company, sid="S-1-5-21-1-2-3-1001", username="rahim")
    return Session.objects.create(
        company=company, device=device, windows_account=wa, client_session_id=uuid.uuid4(), started_at=timezone.now()
    )


def shot(session, sha="a" * 64):
    return Screenshot.objects.create(
        company=session.company, session=session, taken_at=timezone.now(), object_key=f"k/{sha}.webp", size=10, sha256=sha
    )


def test_screenshot_sha_unique_per_company(session):
    shot(session)
    with pytest.raises(IntegrityError):
        shot(session)


def test_video_segment_defaults(session):
    now = timezone.now()
    seg = VideoSegment.objects.create(
        company=session.company, session=session, start=now, end=now, object_key="k/v.mp4", size=100, sha256="b" * 64
    )
    assert seg.thumb_key == ""
    assert seg.monitor == 0


def test_mapping_windows_account_backfills_media(session, company):
    s = shot(session)
    rahim = Employee.objects.create(company=company, name="Rahim")
    map_windows_account(session.windows_account, rahim)
    s.refresh_from_db()
    assert s.employee == rahim
```

- [ ] **Step 2: Run them to verify they fail**

Run: RUN-TESTS `capture/tests/test_models.py`
Expected: `ModuleNotFoundError: No module named 'capture.models'`

- [ ] **Step 3: Implement**

`server/capture/models.py`:
```python
from django.db import models

from companies.tenancy import TenantModel


class MediaRow(TenantModel):
    EMPLOYEE_PATH = "employee"

    session = models.ForeignKey("monitoring.Session", on_delete=models.CASCADE, related_name="+")
    employee = models.ForeignKey("monitoring.Employee", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    monitor = models.PositiveSmallIntegerField(default=0)
    object_key = models.CharField(max_length=512)
    size = models.PositiveBigIntegerField()
    sha256 = models.CharField(max_length=64)

    class Meta:
        abstract = True


class Screenshot(MediaRow):
    class Trigger(models.TextChoices):
        INTERVAL = "interval", "Interval"
        ALERT = "alert", "Alert"
        MANUAL = "manual", "Manual"

    taken_at = models.DateTimeField()
    trigger = models.CharField(max_length=16, choices=Trigger.choices, default=Trigger.INTERVAL)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "sha256"], name="uniq_screenshot_sha_per_company")]
        indexes = [models.Index(fields=["employee", "taken_at"], name="shot_employee_time")]


class VideoSegment(MediaRow):
    start = models.DateTimeField()
    end = models.DateTimeField()
    thumb_key = models.CharField(max_length=512, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "sha256"], name="uniq_video_sha_per_company")]
        indexes = [models.Index(fields=["employee", "start"], name="video_employee_start")]
```

`server/capture/admin.py`:
```python
from django.contrib import admin

from capture.models import Screenshot, VideoSegment

admin.site.register(Screenshot)
admin.site.register(VideoSegment)
```

In `server/monitoring/services.py`:
- Add `from capture.models import Screenshot, VideoSegment` to the imports.
- Change `CAPTURED_MODELS` to:
```python
CAPTURED_MODELS = (ActivityEvent, KeystrokeBlock, ScreenText, Screenshot, VideoSegment)
```

- [ ] **Step 4: Make migrations and run tests**

Run: MAKEMIGRATIONS `capture`. Expect `capture/migrations/0001_initial.py`.
Then: RUN-TESTS. Expect all pass (`85 passed`).

- [ ] **Step 5: Commit**

```bash
cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm && git add server && git commit -m "feat(server): Screenshot and VideoSegment models; mapping back-fills media"
```

---

### Task 4: Upload endpoints (upload-url, upload-done)

**Files:**
- Create: `server/capture/serializers.py`, `server/capture/views.py`, `server/capture/tasks.py` (stub task, completed in Task 5)
- Modify: `server/devices/urls.py`, `server/conftest.py`
- Test: `server/capture/tests/test_uploads.py`

**Wire format:**
- **Request** `POST /api/agent/upload-url` (signed):
  ```json
  {"kind": "screenshot|video", "client_session_id": "uuid", "start": "iso", "end": "iso (video only)",
   "monitor": 0, "size": 12345, "sha256": "64 hex", "trigger": "interval|alert|manual (screenshot only)"}
  ```
- **Response:**
  - `200 {"already_uploaded": true}` if the file is already stored, or
  - `200 {"already_uploaded": false, "url": "...", "method": "PUT", "headers": {"Content-Type": "..."}, "upload_token": "..."}`
- Then the agent sends `POST /api/agent/upload-done` with `{"upload_token": "..."}`.
- **upload-done responses:**
  - `201 {"id": n, "created": true}`, or `200 {"id": n, "created": false}`
  - `409` when the object is missing or its size differs
  - `400` when the token is bad or expired
  - `403` when the token belongs to another device

- [ ] **Step 1: Add the session fixture**

Append to `server/conftest.py`:
```python


@pytest.fixture
def agent_session(company, device):
    from django.utils import timezone

    from monitoring.models import Session, WindowsAccount

    wa = WindowsAccount.objects.create(company=company, sid="S-1-5-21-1-2-3-1001", username="rahim")
    return Session.objects.create(
        company=company, device=device, windows_account=wa, client_session_id=_uuid.uuid4(), started_at=timezone.now()
    )
```

- [ ] **Step 2: Write the failing tests**

`server/capture/tests/test_uploads.py`:
```python
import hashlib
import urllib.request
from unittest import mock

import pytest
from django.core import signing

from capture.models import Screenshot, VideoSegment
from conftest import SignedAgentClient
from devices.models import Device
from monitoring.models import Employee

pytestmark = pytest.mark.django_db
URL_EP = "/api/agent/upload-url"
DONE_EP = "/api/agent/upload-done"
DATA = b"\x52\x49\x46\x46" + b"\x00" * 60  # stand-in WebP bytes


def meta(session, kind="screenshot", data=DATA, **over):
    body = {
        "kind": kind,
        "client_session_id": str(session.client_session_id),
        "start": "2026-11-24T03:00:00Z",
        "monitor": 0,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    if kind == "video":
        body["end"] = "2026-11-24T03:05:00Z"
    body.update(over)
    return body


def put(url, data, headers):
    req = urllib.request.Request(url, data=data, method="PUT", headers=headers)
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status


def upload(agent, session, kind="screenshot", data=DATA):
    r = agent.post(URL_EP, meta(session, kind, data))
    assert r.status_code == 200, r.data
    assert put(r.data["url"], data, r.data["headers"]) == 200
    return agent.post(DONE_EP, {"upload_token": r.data["upload_token"]})


def test_full_screenshot_flow(agent, agent_session, s3):
    rahim = Employee.objects.create(company=agent_session.company, name="Rahim")
    agent_session.windows_account.employee = rahim
    agent_session.windows_account.save()
    r = upload(agent, agent_session)
    assert r.status_code == 201, r.data
    shot = Screenshot.objects.get(pk=r.data["id"])
    assert shot.employee == rahim
    assert shot.size == len(DATA)
    assert shot.object_key.endswith(".webp")
    assert shot.object_key.startswith(f"{agent_session.company_id}/screenshot/2026/11/24/")
    assert s3.object_size(shot.object_key) == len(DATA)


def test_done_is_idempotent(agent, agent_session, s3):
    r = agent.post(URL_EP, meta(agent_session))
    put(r.data["url"], DATA, r.data["headers"])
    first = agent.post(DONE_EP, {"upload_token": r.data["upload_token"]})
    second = agent.post(DONE_EP, {"upload_token": r.data["upload_token"]})
    assert (first.status_code, second.status_code) == (201, 200)
    assert second.data["created"] is False
    assert Screenshot.objects.count() == 1


def test_already_uploaded_short_circuits(agent, agent_session, s3):
    assert upload(agent, agent_session).status_code == 201
    r = agent.post(URL_EP, meta(agent_session))
    assert r.status_code == 200
    assert r.data == {"already_uploaded": True}


def test_unknown_session_is_409(agent, agent_session, s3):
    r = agent.post(URL_EP, meta(agent_session, client_session_id="00000000-0000-0000-0000-000000000000"))
    assert r.status_code == 409


def test_done_before_put_is_409(agent, agent_session, s3):
    r = agent.post(URL_EP, meta(agent_session))
    assert agent.post(DONE_EP, {"upload_token": r.data["upload_token"]}).status_code == 409
    assert Screenshot.objects.count() == 0


def test_size_mismatch_is_409_and_object_removed(agent, agent_session, s3):
    r = agent.post(URL_EP, meta(agent_session))
    put(r.data["url"], DATA + b"extra", r.data["headers"])
    payload = signing.loads(r.data["upload_token"], salt="argus.upload")
    assert agent.post(DONE_EP, {"upload_token": r.data["upload_token"]}).status_code == 409
    assert s3.object_size(payload["key"]) is None


def test_tampered_token_is_400(agent, agent_session, s3):
    r = agent.post(URL_EP, meta(agent_session))
    assert agent.post(DONE_EP, {"upload_token": r.data["upload_token"] + "x"}).status_code == 400


def test_token_from_other_device_is_403(agent, agent_session, company, s3):
    r = agent.post(URL_EP, meta(agent_session))
    other = Device.objects.create(company=company, hostname="PC-02", os_version="Windows 11", agent_version="0.1.0")
    assert SignedAgentClient(other).post(DONE_EP, {"upload_token": r.data["upload_token"]}).status_code == 403


def test_oversized_screenshot_rejected(agent, agent_session, s3, settings):
    settings.ARGUS_UPLOAD_MAX_BYTES = {"screenshot": 10, "video": 10}
    assert agent.post(URL_EP, meta(agent_session)).status_code == 400


def test_video_requires_end(agent, agent_session, s3):
    body = meta(agent_session, "video")
    del body["end"]
    assert agent.post(URL_EP, body).status_code == 400


def test_bad_sha_rejected(agent, agent_session, s3):
    assert agent.post(URL_EP, meta(agent_session, sha256="XYZ")).status_code == 400


def test_video_done_enqueues_thumbnail(agent, agent_session, s3, django_capture_on_commit_callbacks):
    with mock.patch("capture.views.make_video_thumb.delay") as delay:
        with django_capture_on_commit_callbacks(execute=True):
            r = upload(agent, agent_session, kind="video", data=b"\x00" * 50)
    assert r.status_code == 201, r.data
    seg = VideoSegment.objects.get()
    assert seg.object_key.endswith(".mp4")
    delay.assert_called_once_with(seg.pk)
```

- [ ] **Step 3: Run them to verify they fail**

Run: RUN-TESTS `capture/tests/test_uploads.py`
Expected: FAIL with `404` on `/api/agent/upload-url`, or `ModuleNotFoundError: capture.views`.

- [ ] **Step 4: Implement**

`server/capture/tasks.py` (a stub so it can be imported; Task 5 fills it in):
```python
from celery import shared_task


@shared_task(name="capture.tasks.make_video_thumb")
def make_video_thumb(segment_id):
    raise NotImplementedError("implemented in Plan 2 Task 5")
```

`server/capture/serializers.py`:
```python
from django.conf import settings
from rest_framework import serializers


class UploadUrlSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=["screenshot", "video"])
    client_session_id = serializers.UUIDField()
    start = serializers.DateTimeField()
    end = serializers.DateTimeField(required=False)
    monitor = serializers.IntegerField(min_value=0, max_value=15, default=0)
    size = serializers.IntegerField(min_value=1)
    sha256 = serializers.RegexField(r"^[0-9a-f]{64}$")
    trigger = serializers.ChoiceField(choices=["interval", "alert", "manual"], default="interval")

    def validate(self, attrs):
        if attrs["kind"] == "video":
            if "end" not in attrs:
                raise serializers.ValidationError({"end": "Required for video."})
            if attrs["end"] < attrs["start"]:
                raise serializers.ValidationError({"end": "end must not be before start."})
        limit = settings.ARGUS_UPLOAD_MAX_BYTES[attrs["kind"]]
        if attrs["size"] > limit:
            raise serializers.ValidationError({"size": f"Exceeds {limit} bytes for {attrs['kind']}."})
        return attrs


class UploadDoneSerializer(serializers.Serializer):
    upload_token = serializers.CharField(max_length=4096)
```

`server/capture/views.py`:
```python
from django.conf import settings
from django.core import signing
from django.db import transaction
from django.utils.dateparse import parse_datetime
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.response import Response

from capture import storage
from capture.models import Screenshot, VideoSegment
from capture.serializers import UploadDoneSerializer, UploadUrlSerializer
from capture.tasks import make_video_thumb
from devices.auth import DeviceAuthentication, IsDevice
from monitoring.models import Session

TOKEN_SALT = "argus.upload"
KINDS = {
    "screenshot": {"model": Screenshot, "content_type": "image/webp", "ext": "webp"},
    "video": {"model": VideoSegment, "content_type": "video/mp4", "ext": "mp4"},
}


def object_key(company_id, kind, start, device_id, sha256):
    return f"{company_id}/{kind}/{start:%Y/%m/%d}/{device_id}/{sha256}.{KINDS[kind]['ext']}"


@api_view(["POST"])
@authentication_classes([DeviceAuthentication])
@permission_classes([IsDevice])
def upload_url(request):
    device = request.auth
    s = UploadUrlSerializer(data=request.data)
    s.is_valid(raise_exception=True)
    data = s.validated_data
    kind = KINDS[data["kind"]]

    session = Session.objects.filter(device=device, client_session_id=data["client_session_id"]).first()
    if session is None:
        return Response({"detail": "Unknown session; send its events first."}, status=status.HTTP_409_CONFLICT)
    if kind["model"].objects.filter(company_id=device.company_id, sha256=data["sha256"]).exists():
        return Response({"already_uploaded": True})

    key = object_key(device.company_id, data["kind"], data["start"], device.pk, data["sha256"])
    token = signing.dumps(
        {
            "device": str(device.pk),
            "session": session.pk,
            "kind": data["kind"],
            "key": key,
            "size": data["size"],
            "sha256": data["sha256"],
            "start": data["start"].isoformat(),
            "end": data["end"].isoformat() if data.get("end") else None,
            "monitor": data["monitor"],
            "trigger": data["trigger"],
        },
        salt=TOKEN_SALT,
    )
    return Response(
        {
            "already_uploaded": False,
            "url": storage.presign_put(key, kind["content_type"], settings.ARGUS_UPLOAD_URL_TTL_SECONDS),
            "method": "PUT",
            "headers": {"Content-Type": kind["content_type"]},
            "upload_token": token,
        }
    )


@api_view(["POST"])
@authentication_classes([DeviceAuthentication])
@permission_classes([IsDevice])
def upload_done(request):
    device = request.auth
    s = UploadDoneSerializer(data=request.data)
    s.is_valid(raise_exception=True)
    try:
        t = signing.loads(
            s.validated_data["upload_token"], salt=TOKEN_SALT, max_age=settings.ARGUS_UPLOAD_TOKEN_MAX_AGE_SECONDS
        )
    except signing.BadSignature:  # includes SignatureExpired
        return Response({"detail": "Invalid or expired upload token."}, status=status.HTTP_400_BAD_REQUEST)
    if t["device"] != str(device.pk):
        return Response({"detail": "Upload token belongs to another device."}, status=status.HTTP_403_FORBIDDEN)

    actual = storage.object_size(t["key"])
    if actual is None:
        return Response({"detail": "Object has not been uploaded."}, status=status.HTTP_409_CONFLICT)
    if actual != t["size"]:
        storage.delete_keys([t["key"]])
        return Response({"detail": "Uploaded size does not match."}, status=status.HTTP_409_CONFLICT)

    session = Session.objects.select_related("windows_account").get(pk=t["session"])
    common = {
        "session": session,
        "employee_id": session.windows_account.employee_id,
        "monitor": t["monitor"],
        "object_key": t["key"],
        "size": t["size"],
    }
    with transaction.atomic():
        if t["kind"] == "screenshot":
            obj, created = Screenshot.objects.get_or_create(
                company_id=device.company_id,
                sha256=t["sha256"],
                defaults={**common, "taken_at": parse_datetime(t["start"]), "trigger": t["trigger"]},
            )
        else:
            obj, created = VideoSegment.objects.get_or_create(
                company_id=device.company_id,
                sha256=t["sha256"],
                defaults={**common, "start": parse_datetime(t["start"]), "end": parse_datetime(t["end"])},
            )
            if created:
                transaction.on_commit(lambda: make_video_thumb.delay(obj.pk))
    return Response(
        {"id": obj.pk, "created": created}, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK
    )
```

Replace `server/devices/urls.py`:
```python
from django.urls import path

from capture.views import upload_done, upload_url
from devices import views
from monitoring.views import ingest_events

urlpatterns = [
    path("enroll", views.enroll, name="agent-enroll"),
    path("config", views.agent_config, name="agent-config"),
    path("events", ingest_events, name="agent-events"),
    path("upload-url", upload_url, name="agent-upload-url"),
    path("upload-done", upload_done, name="agent-upload-done"),
]
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: RUN-TESTS
Expected: all pass (`97 passed`).

- [ ] **Step 6: Commit**

```bash
cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm && git add server && git commit -m "feat(server): presigned media upload endpoints with signed upload tokens"
```

---

### Task 5: Video thumbnail task

**Files:**
- Modify: `server/capture/tasks.py`
- Test: `server/capture/tests/test_thumbs.py`

- [ ] **Step 1: Write the failing tests**

`server/capture/tests/test_thumbs.py`:
```python
import subprocess

import pytest
from django.utils import timezone

from capture.models import VideoSegment
from capture.tasks import make_video_thumb

pytestmark = pytest.mark.django_db


def tiny_mp4(path):
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=1",
         "-t", "2", "-pix_fmt", "yuv420p", str(path)],
        check=True,
    )
    return path.read_bytes()


def segment(session, key):
    now = timezone.now()
    return VideoSegment.objects.create(
        company=session.company, session=session, start=now, end=now, object_key=key, size=1, sha256="c" * 64
    )


def test_thumbnail_created(agent_session, s3, tmp_path):
    s3.put_bytes("1/video/x.mp4", tiny_mp4(tmp_path / "in.mp4"), "video/mp4")
    seg = segment(agent_session, "1/video/x.mp4")
    make_video_thumb(seg.pk)
    seg.refresh_from_db()
    assert seg.thumb_key == "1/video/x.thumb.jpg"
    assert s3.object_size(seg.thumb_key) > 0


def test_thumbnail_skips_missing_or_done(agent_session, s3):
    make_video_thumb(999999)  # missing row: no error
    seg = segment(agent_session, "1/video/y.mp4")
    VideoSegment.objects.filter(pk=seg.pk).update(thumb_key="already.jpg")
    make_video_thumb(seg.pk)  # already done: no download attempted
    seg.refresh_from_db()
    assert seg.thumb_key == "already.jpg"
```

- [ ] **Step 2: Run them to verify they fail**

Run: RUN-TESTS `capture/tests/test_thumbs.py`
Expected: FAIL with `NotImplementedError`

- [ ] **Step 3: Implement**

Replace `server/capture/tasks.py`:
```python
import os
import subprocess
import tempfile

from celery import shared_task

from capture import storage
from capture.models import VideoSegment


@shared_task(name="capture.tasks.make_video_thumb", autoretry_for=(Exception,), retry_backoff=True, max_retries=3)
def make_video_thumb(segment_id):
    seg = VideoSegment.objects.filter(pk=segment_id).first()
    if seg is None or seg.thumb_key:
        return
    thumb_key = seg.object_key.rsplit(".", 1)[0] + ".thumb.jpg"
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "segment.mp4")
        dst = os.path.join(tmp, "thumb.jpg")
        storage.download_to(seg.object_key, src)
        subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-y", "-i", src, "-frames:v", "1", "-vf", "scale=320:-2", dst],
            check=True,
            timeout=60,
        )
        with open(dst, "rb") as fh:
            storage.put_bytes(thumb_key, fh.read(), "image/jpeg")
    VideoSegment.objects.filter(pk=seg.pk).update(thumb_key=thumb_key)
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: RUN-TESTS
Expected: all pass (`99 passed`).

- [ ] **Step 5: Commit**

```bash
cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm && git add server && git commit -m "feat(server): ffmpeg video thumbnail Celery task"
```

---

### Task 6: Productivity rules and classifier

**Files:**
- Create: `server/analytics/__init__.py`, `server/analytics/apps.py`, `server/analytics/models.py`, `server/analytics/classify.py`, `server/analytics/admin.py`, `server/analytics/migrations/__init__.py`, `server/analytics/tests/__init__.py`
- Modify: `server/argus/settings.py` (INSTALLED_APPS)
- Test: `server/analytics/tests/test_classify.py`

- [ ] **Step 1: Write the failing tests**

`server/analytics/tests/test_classify.py`:
```python
import pytest
from django.db import IntegrityError

from analytics.classify import Classifier
from analytics.models import ProductivityRule as R
from companies.models import Department

pytestmark = pytest.mark.django_db


def rule(company, match_type, pattern, category, department=None):
    return R.objects.create(company=company, department=department, match_type=match_type, pattern=pattern, category=category)


def test_unknown_is_neutral(company):
    assert Classifier(company.id, None).classify("notepad.exe", "") == "neutral"


def test_app_rule_case_insensitive(company):
    rule(company, "app", "EXCEL.EXE", "productive")
    assert Classifier(company.id, None).classify("excel.exe", "") == "productive"


def test_domain_rule_matches_subdomains(company):
    rule(company, "domain", "youtube.com", "unproductive")
    c = Classifier(company.id, None)
    assert c.classify("chrome.exe", "www.youtube.com") == "unproductive"
    assert c.classify("chrome.exe", "youtube.com") == "unproductive"
    assert c.classify("chrome.exe", "notyoutube.com") == "neutral"


def test_most_specific_domain_wins(company):
    rule(company, "domain", "google.com", "neutral")
    rule(company, "domain", "docs.google.com", "productive")
    assert Classifier(company.id, None).classify("chrome.exe", "docs.google.com") == "productive"


def test_domain_beats_app(company):
    rule(company, "app", "chrome.exe", "productive")
    rule(company, "domain", "facebook.com", "unproductive")
    assert Classifier(company.id, None).classify("chrome.exe", "www.facebook.com") == "unproductive"


def test_department_rule_overrides_company_rule(company):
    sales = Department.objects.create(company=company, name="Sales")
    rule(company, "domain", "facebook.com", "unproductive")
    rule(company, "domain", "facebook.com", "productive", department=sales)
    assert Classifier(company.id, sales.id).classify("chrome.exe", "facebook.com") == "productive"
    assert Classifier(company.id, None).classify("chrome.exe", "facebook.com") == "unproductive"


def test_other_company_rules_ignored(company, other_company):
    rule(other_company, "app", "excel.exe", "productive")
    assert Classifier(company.id, None).classify("excel.exe", "") == "neutral"


def test_pattern_normalized_and_unique(company):
    rule(company, "domain", " YouTube.com ", "unproductive")
    assert R.objects.get().pattern == "youtube.com"
    with pytest.raises(IntegrityError):
        rule(company, "domain", "youtube.com", "productive")
```

- [ ] **Step 2: Run them to verify they fail**

Run: RUN-TESTS `analytics`
Expected: `ModuleNotFoundError: No module named 'analytics'`

- [ ] **Step 3: Implement**

`server/analytics/__init__.py`, `server/analytics/migrations/__init__.py`, `server/analytics/tests/__init__.py`: empty files.

`server/analytics/apps.py`:
```python
from django.apps import AppConfig


class AnalyticsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "analytics"
```

`server/analytics/models.py`:
```python
from django.db import models

from companies.tenancy import TenantModel


class Category(models.TextChoices):
    PRODUCTIVE = "productive", "Productive"
    UNPRODUCTIVE = "unproductive", "Unproductive"
    NEUTRAL = "neutral", "Neutral"


class ProductivityRule(TenantModel):
    class MatchType(models.TextChoices):
        APP = "app", "Application (exe name)"
        DOMAIN = "domain", "Website domain"

    department = models.ForeignKey(
        "companies.Department", null=True, blank=True, on_delete=models.CASCADE, related_name="productivity_rules"
    )
    match_type = models.CharField(max_length=8, choices=MatchType.choices)
    pattern = models.CharField(max_length=255)
    category = models.CharField(max_length=16, choices=Category.choices)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["company", "department", "match_type", "pattern"],
                name="uniq_productivity_rule",
                nulls_distinct=False,
            )
        ]

    def save(self, *args, **kwargs):
        self.pattern = self.pattern.strip().lower()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.match_type}:{self.pattern} → {self.category}"
```

`server/analytics/classify.py`:
```python
from django.db.models import Q

from analytics.models import Category, ProductivityRule


class Classifier:
    """Classify (app, domain) pairs for one employee's department.

    Precedence: department rules before company rules; within each, the most specific domain suffix,
    then the app name. Anything unmatched is neutral.
    """

    def __init__(self, company_id, department_id):
        rules = ProductivityRule.objects.filter(company_id=company_id).filter(
            Q(department__isnull=True) | Q(department_id=department_id)
        )
        self._department = {}
        self._company = {}
        for r in rules:
            target = self._department if r.department_id else self._company
            target[(r.match_type, r.pattern)] = r.category

    def classify(self, app, domain):
        domain = (domain or "").lower()
        app = (app or "").lower()
        labels = domain.split(".") if domain else []
        for table in (self._department, self._company):
            for i in range(len(labels)):
                category = table.get(("domain", ".".join(labels[i:])))
                if category:
                    return category
            if app:
                category = table.get(("app", app))
                if category:
                    return category
        return Category.NEUTRAL
```

`server/analytics/admin.py`:
```python
from django.contrib import admin

from analytics.models import ProductivityRule


@admin.register(ProductivityRule)
class ProductivityRuleAdmin(admin.ModelAdmin):
    list_display = ("company", "department", "match_type", "pattern", "category")
    list_filter = ("company", "match_type", "category")
```

Modify `server/argus/settings.py`: append `"analytics",` after `"capture",` in `INSTALLED_APPS`.

- [ ] **Step 4: Make migrations and run tests**

Run: MAKEMIGRATIONS `analytics`
Then: RUN-TESTS. Expect all pass (`107 passed`).

- [ ] **Step 5: Commit**

```bash
cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm && git add server && git commit -m "feat(server): productivity rules with department-over-company precedence"
```

---

### Task 7: DailySummary and rollups

**Files:**
- Modify: `server/analytics/models.py`, `server/analytics/admin.py`
- Create: `server/analytics/rollup.py`, `server/analytics/tasks.py`
- Test: `server/analytics/tests/test_rollup.py`

- [ ] **Step 1: Write the failing tests**

`server/analytics/tests/test_rollup.py`:
```python
import uuid
from datetime import date, datetime, timezone as dt_tz

import pytest

from analytics.models import DailySummary, ProductivityRule
from analytics.rollup import rollup_employee_day, rollup_recent
from monitoring.models import ActivityEvent, Employee, Session, WindowsAccount

pytestmark = pytest.mark.django_db
UTC = dt_tz.utc


@pytest.fixture
def rahim(company, device):
    emp = Employee.objects.create(company=company, name="Rahim")
    wa = WindowsAccount.objects.create(company=company, sid="S-1", username="rahim", employee=emp)
    emp._session = Session.objects.create(
        company=company, device=device, windows_account=wa, client_session_id=uuid.uuid4(),
        started_at=datetime(2026, 11, 23, 0, 0, tzinfo=UTC),
    )
    return emp


def ev(emp, start, end, app="excel.exe", domain="", idle=False):
    return ActivityEvent.objects.create(
        company=emp.company, session=emp._session, employee=emp, event_id=uuid.uuid4(),
        start=start, end=end, app=app, domain=domain, idle=idle,
    )


def utc(h, m=0, d=24):
    return datetime(2026, 11, d, h, m, tzinfo=UTC)


def test_rollup_totals_by_category(rahim, company):
    ProductivityRule.objects.create(company=company, match_type="app", pattern="excel.exe", category="productive")
    ProductivityRule.objects.create(company=company, match_type="domain", pattern="youtube.com", category="unproductive")
    # Asia/Dhaka is UTC+6, so 2026-11-24 local = 2026-11-23 18:00 UTC .. 2026-11-24 18:00 UTC
    ev(rahim, utc(3), utc(4))                                            # 3600 productive
    ev(rahim, utc(4), utc(4, 30), app="chrome.exe", domain="www.youtube.com")  # 1800 unproductive
    ev(rahim, utc(4, 30), utc(4, 40), app="notepad.exe")                 # 600 neutral
    ev(rahim, utc(4, 40), utc(5), idle=True)                             # 1200 idle
    s = rollup_employee_day(rahim, date(2026, 11, 24))
    assert (s.productive_s, s.unproductive_s, s.neutral_s, s.idle_s) == (3600, 1800, 600, 1200)
    assert s.first_activity == utc(3)
    assert s.last_activity == utc(4, 40)
    assert s.top_apps[0] == {"app": "excel.exe", "seconds": 3600}


def test_events_clipped_to_local_day(rahim):
    # 17:00-19:00 UTC straddles local midnight (18:00 UTC) between Nov 24 and Nov 25
    ev(rahim, utc(17), utc(19))
    assert rollup_employee_day(rahim, date(2026, 11, 24)).neutral_s == 3600
    assert rollup_employee_day(rahim, date(2026, 11, 25)).neutral_s == 3600


def test_rollup_is_upsert(rahim):
    ev(rahim, utc(3), utc(4))
    rollup_employee_day(rahim, date(2026, 11, 24))
    ev(rahim, utc(5), utc(6))
    rollup_employee_day(rahim, date(2026, 11, 24))
    assert DailySummary.objects.count() == 1
    assert DailySummary.objects.get().neutral_s == 7200


def test_empty_day_gives_zero_summary(rahim):
    s = rollup_employee_day(rahim, date(2026, 11, 20))
    assert (s.productive_s, s.neutral_s, s.first_activity) == (0, 0, None)


def test_rollup_recent_covers_today_and_yesterday(rahim):
    ev(rahim, utc(3, d=23), utc(4, d=23))   # local Nov 23
    ev(rahim, utc(3), utc(4))               # local Nov 24
    count = rollup_recent(now=utc(10))      # local Nov 24 16:00
    assert count == 2
    assert set(DailySummary.objects.values_list("date", flat=True)) == {date(2026, 11, 23), date(2026, 11, 24)}
```

- [ ] **Step 2: Run them to verify they fail**

Run: RUN-TESTS `analytics/tests/test_rollup.py`
Expected: `ImportError: cannot import name 'DailySummary'`

- [ ] **Step 3: Implement**

Append to `server/analytics/models.py`:
```python


class DailySummary(TenantModel):
    EMPLOYEE_PATH = "employee"

    employee = models.ForeignKey("monitoring.Employee", on_delete=models.CASCADE, related_name="daily_summaries")
    date = models.DateField()
    productive_s = models.PositiveIntegerField(default=0)
    unproductive_s = models.PositiveIntegerField(default=0)
    neutral_s = models.PositiveIntegerField(default=0)
    idle_s = models.PositiveIntegerField(default=0)
    first_activity = models.DateTimeField(null=True, blank=True)
    last_activity = models.DateTimeField(null=True, blank=True)
    top_apps = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["employee", "date"], name="uniq_summary_per_employee_day")]
        indexes = [models.Index(fields=["company", "date"], name="summary_company_date")]
```

`server/analytics/rollup.py`:
```python
from collections import Counter
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone

from analytics.classify import Classifier
from analytics.models import DailySummary
from companies.models import Company
from monitoring.models import ActivityEvent, Employee

TOP_APPS = 10


def day_bounds(day, tz_name):
    start = datetime.combine(day, time.min, tzinfo=ZoneInfo(tz_name))
    return start, start + timedelta(days=1)


def rollup_employee_day(employee, day):
    """Recompute one employee's summary for one local calendar day (company time zone). Idempotent."""
    start, end = day_bounds(day, employee.company.timezone)
    classifier = Classifier(employee.company_id, employee.department_id)
    totals = {"productive": 0, "unproductive": 0, "neutral": 0, "idle": 0}
    apps = Counter()
    first = last = None
    events = ActivityEvent.objects.filter(employee=employee, start__lt=end, end__gt=start).only(
        "start", "end", "app", "domain", "idle"
    )
    for e in events.iterator():
        s, f = max(e.start, start), min(e.end, end)
        seconds = int((f - s).total_seconds())
        if seconds <= 0:
            continue
        if e.idle:
            totals["idle"] += seconds
            continue
        totals[classifier.classify(e.app, e.domain)] += seconds
        apps[e.app] += seconds
        first = s if first is None or s < first else first
        last = f if last is None or f > last else last
    summary, _ = DailySummary.objects.update_or_create(
        employee=employee,
        date=day,
        defaults={
            "company_id": employee.company_id,
            "productive_s": totals["productive"],
            "unproductive_s": totals["unproductive"],
            "neutral_s": totals["neutral"],
            "idle_s": totals["idle"],
            "first_activity": first,
            "last_activity": last,
            "top_apps": [{"app": a, "seconds": n} for a, n in apps.most_common(TOP_APPS)],
        },
    )
    return summary


def rollup_recent(now=None):
    """Recompute yesterday and today (local time) for every employee with activity. Returns summaries written."""
    now = now or timezone.now()
    written = 0
    for company in Company.objects.all():
        today = now.astimezone(ZoneInfo(company.timezone)).date()
        for day in (today - timedelta(days=1), today):
            start, end = day_bounds(day, company.timezone)
            employee_ids = (
                ActivityEvent.objects.filter(company=company, employee__isnull=False, start__lt=end, end__gt=start)
                .values_list("employee_id", flat=True)
                .distinct()
            )
            for employee in Employee.objects.filter(pk__in=list(employee_ids)).select_related("company"):
                rollup_employee_day(employee, day)
                written += 1
    return written
```

`server/analytics/tasks.py`:
```python
from celery import shared_task

from analytics import rollup


@shared_task(name="analytics.tasks.rollup_recent")
def rollup_recent():
    return rollup.rollup_recent()
```

Replace `server/analytics/admin.py`:
```python
from django.contrib import admin

from analytics.models import DailySummary, ProductivityRule


@admin.register(ProductivityRule)
class ProductivityRuleAdmin(admin.ModelAdmin):
    list_display = ("company", "department", "match_type", "pattern", "category")
    list_filter = ("company", "match_type", "category")


@admin.register(DailySummary)
class DailySummaryAdmin(admin.ModelAdmin):
    list_display = ("employee", "date", "productive_s", "unproductive_s", "neutral_s", "idle_s")
    list_filter = ("company", "date")
```

- [ ] **Step 4: Make migrations and run tests**

Run: MAKEMIGRATIONS `analytics`
Then: RUN-TESTS. Expect all pass (`112 passed`).

- [ ] **Step 5: Commit**

```bash
cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm && git add server && git commit -m "feat(server): per-employee daily summaries with time-zone-aware rollups"
```

---

### Task 8: Retention purge

**Files:**
- Create: `server/ops/__init__.py`, `server/ops/apps.py`, `server/ops/retention.py`, `server/ops/tasks.py`, `server/ops/migrations/__init__.py`, `server/ops/tests/__init__.py`
- Modify: `server/argus/settings.py` (INSTALLED_APPS)
- Test: `server/ops/tests/test_retention.py`

- [ ] **Step 1: Write the failing tests**

`server/ops/tests/test_retention.py`:
```python
import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from analytics.models import DailySummary
from capture.models import Screenshot, VideoSegment
from monitoring.models import ActivityEvent, Employee, KeystrokeBlock, ScreenText, Session
from ops.retention import purge_company

pytestmark = pytest.mark.django_db
NOW = timezone.now()


def media(session, s3, model, age_days, key, **extra):
    s3.put_bytes(key, b"x", "application/octet-stream")
    when = NOW - timedelta(days=age_days)
    fields = {"taken_at": when} if model is Screenshot else {"start": when, "end": when}
    return model.objects.create(
        company=session.company, session=session, object_key=key, size=1, sha256=uuid.uuid4().hex * 2, **fields, **extra
    )


def captured(session, age_days):
    when = NOW - timedelta(days=age_days)
    common = {"company": session.company, "session": session}
    ActivityEvent.objects.create(**common, event_id=uuid.uuid4(), start=when, end=when, app="a")
    KeystrokeBlock.objects.create(**common, event_id=uuid.uuid4(), start=when, end=when, app="a", text="t")
    ScreenText.objects.create(**common, event_id=uuid.uuid4(), captured_at=when, source="screenshot", text="t")


def test_video_older_than_30_days_purged_with_objects(agent_session, s3):
    old = media(agent_session, s3, VideoSegment, 31, "v/old.mp4")
    VideoSegment.objects.filter(pk=old.pk).update(thumb_key="v/old.thumb.jpg")
    s3.put_bytes("v/old.thumb.jpg", b"t", "image/jpeg")
    keep = media(agent_session, s3, VideoSegment, 29, "v/new.mp4")
    result = purge_company(agent_session.company, now=NOW)
    assert result["video"] == 1
    assert list(VideoSegment.objects.values_list("pk", flat=True)) == [keep.pk]
    assert s3.object_size("v/old.mp4") is None
    assert s3.object_size("v/old.thumb.jpg") is None
    assert s3.object_size("v/new.mp4") == 1


def test_screenshots_kept_for_data_retention(agent_session, s3):
    media(agent_session, s3, Screenshot, 200, "s/keep.webp")
    media(agent_session, s3, Screenshot, 400, "s/drop.webp")
    purge_company(agent_session.company, now=NOW)
    assert list(Screenshot.objects.values_list("object_key", flat=True)) == ["s/keep.webp"]
    assert s3.object_size("s/drop.webp") is None


def test_rows_older_than_data_retention_purged(agent_session, s3):
    captured(agent_session, 400)
    captured(agent_session, 10)
    result = purge_company(agent_session.company, now=NOW)
    assert (result["activity"], result["keystrokes"], result["screen_text"]) == (1, 1, 1)
    assert ActivityEvent.objects.count() == KeystrokeBlock.objects.count() == ScreenText.objects.count() == 1


def test_old_summaries_and_closed_sessions_purged(agent_session, company, s3):
    emp = Employee.objects.create(company=company, name="Rahim")
    DailySummary.objects.create(company=company, employee=emp, date=(NOW - timedelta(days=400)).date())
    DailySummary.objects.create(company=company, employee=emp, date=NOW.date())
    Session.objects.filter(pk=agent_session.pk).update(ended_at=NOW - timedelta(days=400))
    result = purge_company(company, now=NOW)
    assert result["daily_summaries"] == 1
    assert result["sessions"] == 1
    assert DailySummary.objects.count() == 1


def test_other_company_untouched(agent_session, other_company, s3):
    other_company.video_retention_days = 1
    other_company.save()
    media(agent_session, s3, VideoSegment, 5, "v/mine.mp4")
    purge_company(other_company, now=NOW)
    assert VideoSegment.objects.count() == 1


def test_custom_retention_respected(agent_session, s3):
    company = agent_session.company
    company.video_retention_days = 7
    company.save()
    media(agent_session, s3, VideoSegment, 8, "v/8d.mp4")
    assert purge_company(company, now=NOW)["video"] == 1
```

- [ ] **Step 2: Run them to verify they fail**

Run: RUN-TESTS `ops`
Expected: `ModuleNotFoundError: No module named 'ops'`

- [ ] **Step 3: Implement**

`server/ops/__init__.py`, `server/ops/migrations/__init__.py`, `server/ops/tests/__init__.py`: empty files.

`server/ops/apps.py`:
```python
from django.apps import AppConfig


class OpsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "ops"
```

`server/ops/retention.py`:
```python
from datetime import timedelta

from django.utils import timezone

from analytics.models import DailySummary
from capture import storage
from capture.models import Screenshot, VideoSegment
from monitoring.models import ActivityEvent, KeystrokeBlock, ScreenText, Session

BATCH = 1000


def _purge_with_objects(queryset, key_fields):
    """Delete rows in batches, removing their S3 objects first so nothing is orphaned."""
    deleted = 0
    while True:
        rows = list(queryset.values("pk", *key_fields)[:BATCH])
        if not rows:
            return deleted
        storage.delete_keys([r[f] for r in rows for f in key_fields if r[f]])
        queryset.model.objects.filter(pk__in=[r["pk"] for r in rows]).delete()
        deleted += len(rows)


def _purge_rows(queryset):
    deleted = 0
    while True:
        pks = list(queryset.values_list("pk", flat=True)[:BATCH])
        if not pks:
            return deleted
        queryset.model.objects.filter(pk__in=pks).delete()
        deleted += len(pks)


def purge_company(company, now=None):
    """Apply the company's retention settings. Order matters: media before sessions (sessions cascade)."""
    now = now or timezone.now()
    video_cutoff = now - timedelta(days=company.video_retention_days)
    data_cutoff = now - timedelta(days=company.data_retention_days)
    c = {"company": company}
    return {
        "video": _purge_with_objects(VideoSegment.objects.filter(**c, end__lt=video_cutoff), ["object_key", "thumb_key"]),
        "screenshots": _purge_with_objects(Screenshot.objects.filter(**c, taken_at__lt=data_cutoff), ["object_key"]),
        "activity": _purge_rows(ActivityEvent.objects.filter(**c, end__lt=data_cutoff)),
        "keystrokes": _purge_rows(KeystrokeBlock.objects.filter(**c, end__lt=data_cutoff)),
        "screen_text": _purge_rows(ScreenText.objects.filter(**c, captured_at__lt=data_cutoff)),
        "daily_summaries": _purge_rows(DailySummary.objects.filter(**c, date__lt=data_cutoff.date())),
        "sessions": _purge_rows(Session.objects.filter(**c, ended_at__lt=data_cutoff)),
    }
```

Note: deleting a Session cascades to its VideoSegments. Any segment in a session that ended before `data_cutoff` is also older than `video_cutoff`, because video retention is shorter. So those segments were already removed in the first step, along with their objects.

`server/ops/tasks.py`:
```python
import logging

from celery import shared_task

from companies.models import Company
from ops.retention import purge_company

log = logging.getLogger(__name__)


@shared_task(name="ops.tasks.retention_purge")
def retention_purge():
    results = {}
    for company in Company.objects.all():
        results[company.pk] = purge_company(company)
        log.info("retention purge company=%s result=%s", company.pk, results[company.pk])
    return results
```

Modify `server/argus/settings.py`: append `"ops",` after `"analytics",` in `INSTALLED_APPS`.

- [ ] **Step 4: Run the tests**

Run: RUN-TESTS
Expected: all pass (`118 passed`).

- [ ] **Step 5: Commit**

```bash
cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm && git add server && git commit -m "feat(server): nightly retention purge for video, media and captured rows"
```

---

### Task 9: Storage watch

**Files:**
- Create: `server/ops/storage_watch.py`
- Modify: `server/ops/tasks.py`
- Test: `server/ops/tests/test_storage_watch.py`

- [ ] **Step 1: Write the failing tests**

`server/ops/tests/test_storage_watch.py`:
```python
import uuid

import pytest
from django.core import mail
from django.core.cache import cache
from django.utils import timezone

from accounts.models import User
from capture.models import Screenshot
from ops.storage_watch import check_storage, storage_used_bytes

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def clean_cache():
    cache.clear()
    yield
    cache.clear()


def add_shot(session, size):
    Screenshot.objects.create(
        company=session.company, session=session, taken_at=timezone.now(), object_key=uuid.uuid4().hex,
        size=size, sha256=uuid.uuid4().hex * 2,
    )


def test_used_bytes_sums_media(agent_session):
    assert storage_used_bytes() == 0
    add_shot(agent_session, 100)
    add_shot(agent_session, 50)
    assert storage_used_bytes() == 150


def test_alert_emails_super_admins_once(agent_session, settings):
    settings.ARGUS_STORAGE_CAPACITY_BYTES = 1000
    User.objects.create_superuser("root@nexity.test", "pw-1234567!")
    add_shot(agent_session, 900)
    assert check_storage() == pytest.approx(0.9)
    assert check_storage() == pytest.approx(0.9)
    assert len(mail.outbox) == 1
    assert "90%" in mail.outbox[0].subject
    assert mail.outbox[0].to == ["root@nexity.test"]


def test_no_alert_below_threshold(agent_session, settings):
    settings.ARGUS_STORAGE_CAPACITY_BYTES = 1000
    User.objects.create_superuser("root@nexity.test", "pw-1234567!")
    add_shot(agent_session, 100)
    check_storage()
    assert mail.outbox == []
```

- [ ] **Step 2: Run them to verify they fail**

Run: RUN-TESTS `ops/tests/test_storage_watch.py`
Expected: `ModuleNotFoundError: No module named 'ops.storage_watch'`

- [ ] **Step 3: Implement**

`server/ops/storage_watch.py`:
```python
from django.conf import settings
from django.core.cache import cache
from django.core.mail import send_mail
from django.db.models import Sum

from accounts.models import Role, User
from capture.models import Screenshot, VideoSegment

ALERT_CACHE_KEY = "argus:storage-alert-sent"
ALERT_REPEAT_SECONDS = 6 * 3600


def storage_used_bytes():
    return sum(m.objects.aggregate(total=Sum("size"))["total"] or 0 for m in (Screenshot, VideoSegment))


def check_storage():
    """Email super admins (at most every 6 h) when media usage passes the alert ratio. Returns the usage ratio."""
    used = storage_used_bytes()
    ratio = used / settings.ARGUS_STORAGE_CAPACITY_BYTES
    if ratio >= settings.ARGUS_STORAGE_ALERT_RATIO and cache.add(ALERT_CACHE_KEY, 1, ALERT_REPEAT_SECONDS):
        recipients = list(
            User.objects.filter(role=Role.SUPER_ADMIN, is_active=True).values_list("email", flat=True)
        )
        if recipients:
            send_mail(
                subject=f"[Argus] Storage {ratio:.0%} full",
                message=(
                    f"Media storage is at {used / 1024**3:.1f} GB of "
                    f"{settings.ARGUS_STORAGE_CAPACITY_BYTES / 1024**3:.0f} GB ({ratio:.0%}).\n"
                    "Add disk space or shorten video retention."
                ),
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=recipients,
            )
    return ratio
```

Append to `server/ops/tasks.py`:
```python


from ops.storage_watch import check_storage


@shared_task(name="ops.tasks.storage_watch")
def storage_watch():
    return check_storage()
```
(Move the import to the top of the file with the other imports.)

- [ ] **Step 4: Run the tests**

Run: RUN-TESTS
Expected: all pass (`121 passed`).

- [ ] **Step 5: Commit**

```bash
cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm && git add server && git commit -m "feat(server): hourly storage watch emails super admins near capacity"
```

---

### Task 10: Worker smoke check, spec sync and wrap-up

**Files:**
- Modify: `docs/superpowers/specs/2026-11-24-argus-phase1-design.md`

- [ ] **Step 1: Check that every beat task name resolves**

Run: `cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm/server && docker compose -f docker-compose.dev.yml run --rm web celery -A argus inspect registered --timeout 1 || docker compose -f docker-compose.dev.yml run --rm web python -c "import django;django.setup();from argus.celery import app;app.loader.import_default_modules();print(sorted(t for t in app.tasks if not t.startswith('celery.')))"`

Expected: the printed list includes:
- `analytics.tasks.rollup_recent`
- `capture.tasks.make_video_thumb`
- `ops.tasks.retention_purge`
- `ops.tasks.storage_watch`

The first command may fail because no worker is running. The fallback prints the list.

- [ ] **Step 2: Start the worker and beat briefly and confirm they boot**

Run: `cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm/server && docker compose -f docker-compose.dev.yml up -d worker beat && sleep 15 && docker compose -f docker-compose.dev.yml logs --tail 20 worker beat && docker compose -f docker-compose.dev.yml down`

Expected:
- The worker log shows `celery@... ready.`
- The beat log shows `beat: Starting...`
- There are no tracebacks.

- [ ] **Step 3: Sync the spec**

In `docs/superpowers/specs/2026-11-24-argus-phase1-design.md`, replace every occurrence of `MinIO` with `SeaweedFS (S3 API)`. Then make these line edits:
- **§5.2 ActivityEvent:** replace `(monthly partitioning added in Plan 2 together with retention)` with `(no partitioning: unique event_id must stay global; retention uses batched deletes)`.
- **§7:** replace the sentence beginning `MinIO server-side encryption` (now `SeaweedFS (S3 API) server-side encryption`) with: `SeaweedFS stores volume data encrypted (-filer.encryptVolumeData); the bucket is private and objects are served only through 5-min presigned URLs.`
- **§5.4:** replace the `rollup_today` / `rollup_final` bullet with: `rollup_recent every 10 min: recompute today and yesterday (company-local days) for employees with activity.`

- [ ] **Step 4: Run the full suite one last time and commit**

Run: RUN-TESTS
Expected: all pass (`121 passed`).

```bash
cd /Users/sttrinity/Desktop/Matteit/Nexity/hrm && git add server docs && git commit -m "docs: sync spec with Plan 2 storage/partitioning decisions"
```

---

## Self-review notes

- **Spec coverage (§5.4 and the storage parts of §5.2, §5.3, §7):**
  - Uploads: Tasks 3–4
  - Thumbnails: Task 5
  - Productivity rules: Task 6
  - Rollups: Task 7
  - Retention: Task 8
  - Storage watch: Task 9
- **Deferred:**
  - Alert rules / `evaluate_alerts` / `check_offline` → Plan 3
  - Serving media to the dashboard (`presign_get` exists) → Plan 4
- **Names used consistently across tasks:**
  - `storage.presign_put`, `presign_get`, `object_size`, `put_bytes`, `download_to`, `delete_keys`, `ensure_bucket`, `bucket_name`, `internal_client`
  - `make_video_thumb`, `Classifier.classify`, `rollup_employee_day`, `rollup_recent`, `purge_company`, `check_storage`, `storage_used_bytes`
  - Fixtures `s3` and `agent_session` in the root `conftest.py`
- **Test totals:** 72 → 75 → 82 → 85 → 97 → 99 → 107 → 112 → 118 → 121. If a count is off by a parametrize expansion, what matters is that nothing fails.
