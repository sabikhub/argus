import pytest

from devices.config import build_agent_config

pytestmark = pytest.mark.django_db


def test_defaults(company):
    cfg = build_agent_config(company)
    assert cfg["screenshot_interval_s"] == 300
    assert cfg["idle_threshold_s"] == 180
    assert cfg["video"] == {"enabled": True, "fps": 1, "width": 1280, "segment_s": 300}
    assert cfg["ocr"]["video_frame_interval_s"] == 30
    assert cfg["keystrokes"]["enabled"] is True
    assert cfg["stealth"] is True
    assert cfg["timezone"] == "Asia/Dhaka"


def test_company_override_merges_nested_keys(company):
    company.capture_config = {"video": {"fps": 2}, "privacy": {"apps": ["bkash.exe"]}}
    company.stealth = False
    cfg = build_agent_config(company)
    assert cfg["video"] == {"enabled": True, "fps": 2, "width": 1280, "segment_s": 300}
    assert cfg["privacy"]["apps"] == ["bkash.exe"]
    assert cfg["privacy"]["url_patterns"] == []
    assert cfg["stealth"] is False


def test_override_does_not_mutate_defaults(company):
    company.capture_config = {"video": {"fps": 5}}
    build_agent_config(company)
    company.capture_config = {}
    assert build_agent_config(company)["video"]["fps"] == 1
