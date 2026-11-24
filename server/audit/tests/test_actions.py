from audit.models import AuditLog

NEW_ACTIONS = {
    "video_view": "Viewed a recording",
    "keystrokes_view": "Viewed keystrokes",
    "search": "Searched captured text",
    "alert_ack": "Acknowledged an alert",
    "alert_rule_change": "Changed an alert rule",
}


def test_plan_4b_actions_exist_with_labels():
    choices = dict(AuditLog.Action.choices)
    for value, label in NEW_ACTIONS.items():
        assert choices[value] == label


def test_action_values_fit_the_column():
    limit = AuditLog._meta.get_field("action").max_length
    assert all(len(value) <= limit for value in AuditLog.Action.values)
