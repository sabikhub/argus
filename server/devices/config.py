import copy

DEFAULT_CAPTURE_CONFIG = {
    "poll_interval_s": 1,
    "idle_threshold_s": 180,
    "screenshot_interval_s": 300,
    "heartbeat_s": 30,
    "video": {"enabled": True, "fps": 1, "width": 1280, "segment_s": 300},
    "ocr": {"enabled": True, "video_frame_interval_s": 30},
    "keystrokes": {"enabled": True},
    "privacy": {"apps": [], "url_patterns": []},
    "upload": {"batch_interval_s": 30},
}


def deep_merge(base: dict, override: dict) -> dict:
    """`base` with `override` laid over it; nested dicts are merged key by key. Neither input is changed."""
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def build_agent_config(company) -> dict:
    config = deep_merge(DEFAULT_CAPTURE_CONFIG, company.capture_config or {})
    config["stealth"] = company.stealth
    config["timezone"] = company.timezone
    # Django's PBKDF2 hash ("pbkdf2_sha256$<iterations>$<salt>$<base64 sha256>"), so the agent can check an
    # uninstall password offline. Blank when none is set. Every PC holds it, so the password must be strong.
    config["uninstall_password_hash"] = company.uninstall_password_hash
    return config
