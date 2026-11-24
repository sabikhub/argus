import pytest
from django.contrib.auth.hashers import check_password, make_password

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


def test_uninstall_hash_is_delivered_for_offline_checks(company):
    assert build_agent_config(company)["uninstall_password_hash"] == ""
    company.uninstall_password_hash = make_password("Jessore-mango-river-42", hasher="pbkdf2_sha256")
    cfg = build_agent_config(company)
    assert cfg["uninstall_password_hash"].startswith("pbkdf2_sha256$")
    assert check_password("Jessore-mango-river-42", cfg["uninstall_password_hash"])


def test_the_config_endpoint_sends_the_hash(agent, company):
    company.uninstall_password_hash = make_password("Jessore-mango-river-42", hasher="pbkdf2_sha256")
    company.save()
    r = agent.get("/api/agent/config")
    assert r.status_code == 200 and r.json()["uninstall_password_hash"] == company.uninstall_password_hash
