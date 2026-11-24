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


def test_enroll_rejects_used_up_token(company):
    _, raw = EnrollmentToken.issue(company, max_uses=1)
    assert APIClient().post(URL, payload(raw), format="json").status_code == 201
    assert APIClient().post(URL, payload(raw, hostname="PC-02"), format="json").status_code == 403
