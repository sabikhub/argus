"""Per-rule-type parameter schemas. normalize_params() is the only place params are validated."""

from django.core.exceptions import ValidationError

from monitoring.models import TamperEvent

MAX_KEYWORDS = 200
MAX_KEYWORD_LENGTH = 100


def _int(params, key, default, lo, hi):
    value = params.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise ValidationError({key: f"Must be a whole number from {lo} to {hi}."})
    return value


def _bool(params, key, default):
    value = params.get(key, default)
    if not isinstance(value, bool):
        raise ValidationError({key: "Must be true or false."})
    return value


def _keywords(params):
    value = params.get("keywords")
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_KEYWORDS:
        raise ValidationError({"keywords": f"Give 1 to {MAX_KEYWORDS} keywords."})
    seen, out = set(), []
    for item in value:
        word = item.strip() if isinstance(item, str) else ""
        if not word or len(word) > MAX_KEYWORD_LENGTH:
            raise ValidationError({"keywords": f"Each keyword must be 1 to {MAX_KEYWORD_LENGTH} characters."})
        if word.casefold() not in seen:
            seen.add(word.casefold())
            out.append(word)
    return out


def _kinds(params):
    value = params.get("kinds", [])
    valid = set(TamperEvent.Kind.values)
    if not isinstance(value, list) or any(k not in valid for k in value):
        raise ValidationError({"kinds": f"Allowed: {', '.join(sorted(valid))}. Empty means all."})
    return sorted(set(value))


SCHEMAS = {
    "device_offline": lambda p: {"minutes": _int(p, "minutes", 10, 2, 1440), "only_open_session": _bool(p, "only_open_session", True)},
    "tamper": lambda p: {"kinds": _kinds(p)},
    "unproductive_over": lambda p: {"minutes": _int(p, "minutes", 60, 5, 1440)},
    "keyword_screen": lambda p: {"keywords": _keywords(p)},
    "keyword_keys": lambda p: {"keywords": _keywords(p)},
}


def normalize_params(rule_type, params):
    """Return a canonical params dict for `rule_type`, or raise ValidationError. Unknown keys are rejected."""
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise ValidationError({"params": "Must be an object."})
    schema = SCHEMAS.get(rule_type)
    if schema is None:
        raise ValidationError({"type": "Unknown rule type."})
    out = schema(params)
    unknown = set(params) - set(out)
    if unknown:
        raise ValidationError({"params": f"Unknown keys: {', '.join(sorted(unknown))}."})
    return out
