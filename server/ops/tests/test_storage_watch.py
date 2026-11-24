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
