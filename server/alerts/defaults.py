DEFAULT_RULES = [
    {"name": "PC went offline while in use", "type": "device_offline", "params": {"minutes": 10, "only_open_session": True}, "severity": "high"},
    {"name": "Agent tampering", "type": "tamper", "params": {"kinds": []}, "severity": "high"},
]


def ensure_default_rules(company, rule_model=None):
    """Create the default rules a new company starts with. Safe to call again: it adds none twice."""
    if rule_model is None:
        from alerts.models import AlertRule as rule_model
    for spec in DEFAULT_RULES:
        if not rule_model.objects.filter(company_id=company.pk, type=spec["type"], name=spec["name"]).exists():
            rule_model.objects.create(company_id=company.pk, **spec)
