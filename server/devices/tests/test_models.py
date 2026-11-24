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
