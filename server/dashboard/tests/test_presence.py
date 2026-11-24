from datetime import timedelta

import pytest
from django.utils import timezone

from dashboard.services.presence import AWAY, IDLE, OFFLINE, ONLINE, presence_for
from dashboard.tests.helpers import add_event, make_employee

pytestmark = pytest.mark.django_db


def test_status_and_current_app(world, company):
    now = timezone.now()
    add_event(world.rahim, now - timedelta(minutes=3), now - timedelta(seconds=20), app="excel.exe", title="Stock.xlsx")
    add_event(world.karim, now - timedelta(minutes=10), now - timedelta(minutes=4), app="chrome.exe")
    add_event(world.karim, now - timedelta(minutes=4), now - timedelta(seconds=30), app="chrome.exe", idle=True)
    asleep = make_employee(company, "Asleep", online=False)
    add_event(asleep, now - timedelta(minutes=2), now - timedelta(minutes=1), app="word.exe")
    quiet = make_employee(company, "Quiet")
    add_event(quiet, now - timedelta(hours=1), now - timedelta(minutes=30), app="old.exe")

    result = presence_for([world.rahim, world.karim, asleep, quiet], now)

    assert [(p.employee.name, p.status, p.app) for p in result] == [
        ("Rahim", ONLINE, "excel.exe"),
        ("Karim", IDLE, "chrome.exe"),
        ("Asleep", OFFLINE, ""),
        ("Quiet", AWAY, ""),
    ]
    assert result[0].title == "Stock.xlsx"
    assert str(result[2].status_label) == "Offline"


def test_ended_session_or_revoked_device_is_offline(world):
    now = timezone.now()
    add_event(world.rahim, now - timedelta(minutes=1), now, app="excel.exe")
    add_event(world.karim, now - timedelta(minutes=1), now, app="excel.exe")
    world.rahim.session.ended_at = now
    world.rahim.session.save()
    world.karim.device.revoked = True
    world.karim.device.save()
    assert [p.status for p in presence_for([world.rahim, world.karim], now)] == [OFFLINE, OFFLINE]
