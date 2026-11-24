from django.conf import settings
from django.db import connection


def test_settings_loaded():
    assert settings.TIME_ZONE == "UTC"
    assert settings.USE_TZ is True


def test_database_reachable(db):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
        assert cursor.fetchone() == (1,)
