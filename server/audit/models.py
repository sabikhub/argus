from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class AuditLog(models.Model):
    """Append-only record of security-relevant dashboard actions (spec §7).

    Not a TenantModel: company is empty for super-admin actions taken before a company is chosen.
    Rows outlive deleted users and companies (SET_NULL), so the trail is never silently cut.
    """

    class Action(models.TextChoices):
        LOGIN = "login", _("Signed in")
        PASSWORD_OK = "password_ok", _("Password accepted; second factor pending")
        LOGOUT = "logout", _("Signed out")
        OTP_SETUP = "otp_setup", _("Set up two-factor authentication")
        OTP_VERIFY_FAILED = "otp_verify_failed", _("Two-factor code rejected")
        SCREENSHOT_VIEW = "screenshot_view", _("Viewed a screenshot")
        SCREENSHOTS_VIEW_DAY = "screenshots_view_day", _("Viewed a day of screenshots")
        COMPANY_SWITCH = "company_switch", _("Switched company")
        VIDEO_VIEW = "video_view", _("Viewed a recording")
        KEYSTROKES_VIEW = "keystrokes_view", _("Viewed keystrokes")
        SEARCH = "search", _("Searched captured text")
        ALERT_ACK = "alert_ack", _("Acknowledged an alert")
        ALERT_VIEW = "alert_view", _("Viewed an alert with captured text")
        ALERT_RULE_CHANGE = "alert_rule_change", _("Changed an alert rule")
        REPORT_EXPORT = "report_export", _("Exported a report")
        SETTINGS_CHANGE = "settings_change", _("Changed company settings")
        USER_INVITE = "user_invite", _("Invited a user")
        USER_CHANGE = "user_change", _("Changed a user")
        OTP_RESET = "otp_reset", _("Reset a user's two-factor sign-in")
        DEVICE_REVOKE = "device_revoke", _("Revoked or restored a PC")
        TOKEN_ISSUE = "token_issue", _("Issued an enrolment token")
        TOKEN_REVOKE = "token_revoke", _("Revoked an enrolment token")
        WINDOWS_ACCOUNT_MAP = "windows_account_map", _("Mapped a Windows account")
        PASSWORD_CHANGE = "password_change", _("Changed own password")
        PASSWORD_RESET_REQUEST = "password_reset_request", _("Asked for a password link")
        PASSWORD_SET = "password_set", _("Set a password from an emailed link")
        COMPANY_CHANGE = "company_change", _("Created or changed a company")

    company = models.ForeignKey(
        "companies.Company", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    action = models.CharField(max_length=32, choices=Action.choices)
    target = models.CharField(max_length=255, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    at = models.DateTimeField(default=timezone.now, editable=False)
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-at"]
        indexes = [models.Index(fields=["company", "-at"], name="audit_company_recent")]

    def __str__(self):
        return f"{self.at:%Y-%m-%d %H:%M} {self.action} {self.target}"
