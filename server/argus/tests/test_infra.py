import shutil
import subprocess

import redis
from django.conf import settings

from argus.celery import app


def test_celery_app_configured():
    assert app.main == "argus"
    assert "rollup-recent" in app.conf.beat_schedule


def test_sweep_missing_thumbs_scheduled_hourly():
    entry = app.conf.beat_schedule["sweep-missing-thumbs"]
    assert entry["task"] == "capture.tasks.sweep_missing_thumbs"
    assert entry["schedule"].hour == set(range(24))
    assert len(entry["schedule"].minute) == 1


def test_sweep_orphans_scheduled_daily_at_22_utc():
    entry = app.conf.beat_schedule["sweep-orphans"]
    assert entry["task"] == "ops.tasks.sweep_orphans"
    assert entry["schedule"].hour == {22}
    assert entry["schedule"].minute == {0}


def test_beat_schedule_file_outside_source_tree():
    compose = (settings.BASE_DIR / "docker-compose.dev.yml").read_text()
    assert "celery -A argus beat -l info --schedule /tmp/celerybeat-schedule" in compose


def test_redis_reachable():
    assert redis.Redis.from_url(settings.CELERY_BROKER_URL).ping() is True


def test_ffmpeg_installed():
    assert shutil.which("ffmpeg")
    out = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, check=True)
    assert "ffmpeg version" in out.stdout
