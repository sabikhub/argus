from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from analytics.rollup import day_bounds
from dashboard.services.keystrokes import day_blocks, group_by_window
from dashboard.tests.helpers import add_keys, local
from monitoring.models import KeystrokeBlock

DHAKA = ZoneInfo("Asia/Dhaka")
PAST = date(2026, 11, 20)


def block(app, title="", url="", minute=0):
    moment = datetime(2026, 11, 20, 9, minute, tzinfo=DHAKA)
    return SimpleNamespace(app=app, title=title, url=url, start=moment, end=moment)


def test_consecutive_blocks_in_one_window_form_a_group():
    groups = group_by_window([block("a", "x", minute=0), block("a", "x", minute=1), block("a", "y", minute=2),
                              block("a", "x", minute=3)])
    assert [(g.title, len(g.blocks)) for g in groups] == [("x", 2), ("y", 1), ("x", 1)]
    assert groups[0].start == block("a", minute=0).start and groups[0].end == block("a", minute=1).end


def test_the_url_is_part_of_the_window():
    groups = group_by_window([block("chrome.exe", "Mail", "https://a.test/"), block("chrome.exe", "Mail", "https://b.test/")])
    assert len(groups) == 2


@pytest.mark.django_db
def test_day_blocks_caps_the_day_and_says_so(world, monkeypatch):
    monkeypatch.setattr("dashboard.services.keystrokes.MAX_BLOCKS", 2)
    for minute in range(3):
        add_keys(world.rahim, local(PAST, 9, minute), f"text {minute}")
    start, end = day_bounds(PAST, "Asia/Dhaka")
    blocks, truncated = day_blocks(KeystrokeBlock.objects.filter(employee=world.rahim), start, end)
    assert [b.text for b in blocks] == ["text 0", "text 1"] and truncated is True
