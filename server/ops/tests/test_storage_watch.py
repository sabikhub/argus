import uuid
from smtplib import SMTPException
from unittest import mock

import pytest
from django.core import mail
from django.core.cache import cache
from django.utils import timezone

from accounts.models import User
from capture.models import Screenshot
from ops.storage_watch import check_storage, storage_used_bytes

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def clean_cache(settings):
    # A private in-memory cache: clearing it must never touch the shared dev Redis.
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "watch"}}
    cache.clear()
    yield
    cache.clear()


def test_tests_use_private_cache():
    from django.core.cache import caches
    from django.core.cache.backends.locmem import LocMemCache

    assert isinstance(caches["default"], LocMemCache)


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


def test_failed_send_is_retried_next_run(agent_session, settings):
    settings.ARGUS_STORAGE_CAPACITY_BYTES = 1000
    User.objects.create_superuser("root@nexity.test", "pw-1234567!")
    add_shot(agent_session, 900)
    with mock.patch("ops.storage_watch.send_mail", side_effect=SMTPException("smtp down")):
        with pytest.raises(SMTPException):
            check_storage()
    check_storage()
    assert len(mail.outbox) == 1


def test_no_recipients_does_not_suppress_later_alert(agent_session, settings):
    settings.ARGUS_STORAGE_CAPACITY_BYTES = 1000
    add_shot(agent_session, 900)
    check_storage()
    assert mail.outbox == []
    User.objects.create_superuser("root@nexity.test", "pw-1234567!")
    check_storage()
    assert len(mail.outbox) == 1


def test_check_storage_keeps_the_measured_usage_for_the_health_page(agent_session, settings):
    from ops.storage_watch import USAGE_CACHE_KEY

    settings.ARGUS_STORAGE_CAPACITY_BYTES = 1000
    add_shot(agent_session, 250)
    before = timezone.now()
    check_storage()
    usage = cache.get(USAGE_CACHE_KEY)
    assert usage["used_bytes"] == 250 and usage["ratio"] == 0.25 and usage["at"] >= before
