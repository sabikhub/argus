from datetime import timedelta

import pytest
from django.utils import timezone

from analytics.models import DailySummary
from dashboard.services.days import local_today
from dashboard.services.employees import employee_rows, productivity
from dashboard.tests.helpers import add_event, add_summary


def test_productivity_percent():
    assert productivity(0, 0, 0) is None
    assert productivity(1800, 900, 900) == 50.0
    assert productivity(0, 600, 0) == 0.0


@pytest.mark.django_db
def test_employee_rows_combine_presence_and_todays_summary(world):
    now = timezone.now()
    today = local_today(world.company, now)
    add_summary(world.rahim, today, productive_s=1800, unproductive_s=900, neutral_s=900, idle_s=600)
    add_event(world.rahim, now - timedelta(minutes=1), now)
    rows = employee_rows([world.karim, world.rahim], DailySummary.objects.filter(date=today), now)
    assert [(r.employee.name, r.presence.status, r.active_s, r.productivity) for r in rows] == [
        ("Karim", "online", 0, None),
        ("Rahim", "online", 3600, 50.0),
    ]
