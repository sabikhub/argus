from django.urls import path

from dashboard.views import alert_rules, alerts, auth, company, employees, media, overview, recordings, search, twofactor

app_name = "dashboard"

urlpatterns = [
    path("login", auth.login_view, name="login"),
    path("logout", auth.logout_view, name="logout"),
    path("2fa/setup", twofactor.otp_setup, name="otp_setup"),
    path("2fa/verify", twofactor.otp_verify, name="otp_verify"),
    path("switch-company", company.switch_company, name="switch_company"),
    path("", overview.overview, name="overview"),
    path("partials/overview", overview.overview_partial, name="overview_partial"),
    path("employees", employees.employee_list, name="employees"),
    path("search", search.search_page, name="search"),
    path("alerts", alerts.alert_list, name="alerts"),
    path("alerts/rules", alert_rules.rule_list, name="alert_rules"),
    path("alerts/rules/new", alert_rules.rule_new, name="alert_rule_new"),
    path("alerts/rules/<int:pk>", alert_rules.rule_edit, name="alert_rule_edit"),
    path("alerts/rules/<int:pk>/toggle", alert_rules.rule_toggle, name="alert_rule_toggle"),
    path("alerts/rules/<int:pk>/delete", alert_rules.rule_delete, name="alert_rule_delete"),
    path("alerts/ack", alerts.alerts_bulk_ack, name="alerts_bulk_ack"),
    path("alerts/<int:pk>", alerts.alert_detail, name="alert_detail"),
    path("alerts/<int:pk>/ack", alerts.alert_ack, name="alert_ack"),
    path("employees/<int:pk>/", employees.employee_timeline, name="employee_timeline"),
    path("employees/<int:pk>/activity", employees.employee_activity, name="employee_activity"),
    path("employees/<int:pk>/screenshots", employees.employee_screenshots, name="employee_screenshots"),
    path("employees/<int:pk>/recordings", recordings.employee_recordings, name="employee_recordings"),
    path("employees/<int:pk>/seek", recordings.employee_seek, name="employee_seek"),
    path("employees/<int:pk>/keystrokes", employees.employee_keystrokes, name="employee_keystrokes"),
    path("api/v1/employees/<int:pk>/recording-events", recordings.recording_events, name="recording_events"),
    path("media/screenshot/<int:pk>", media.screenshot, name="screenshot_media"),
    path("media/video/<int:pk>", media.video, name="video_media"),
    path("media/video/<int:pk>/thumb", media.video_thumb, name="video_thumb"),
]
