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
