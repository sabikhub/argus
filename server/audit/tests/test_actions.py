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


PLAN_4C_ACTIONS = {
    "report_export": "Exported a report",
    "settings_change": "Changed company settings",
    "user_invite": "Invited a user",
    "user_change": "Changed a user",
    "otp_reset": "Reset a user's two-factor sign-in",
    "device_revoke": "Revoked or restored a PC",
    "token_issue": "Issued an enrolment token",
    "token_revoke": "Revoked an enrolment token",
    "windows_account_map": "Mapped a Windows account",
    "password_change": "Changed own password",
    "password_reset_request": "Asked for a password link",
    "password_set": "Set a password from an emailed link",
    "company_change": "Created or changed a company",
}


def test_plan_4c_actions_exist_with_labels():
    choices = dict(AuditLog.Action.choices)
    for value, label in PLAN_4C_ACTIONS.items():
        assert choices[value] == label
