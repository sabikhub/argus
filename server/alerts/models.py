from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import models
from django.utils import timezone

from alerts.params import normalize_params
from companies.tenancy import TenantModel


class Severity(models.TextChoices):
    LOW = "low", "Low"
    MEDIUM = "medium", "Medium"
    HIGH = "high", "High"


class AlertRule(TenantModel):
    class Type(models.TextChoices):
        DEVICE_OFFLINE = "device_offline", "PC went offline"
        TAMPER = "tamper", "Agent tampering"
        UNPRODUCTIVE_OVER = "unproductive_over", "Unproductive time over limit"
        KEYWORD_SCREEN = "keyword_screen", "Keyword on screen"
        KEYWORD_KEYS = "keyword_keys", "Keyword typed"

    name = models.CharField(max_length=120)
    type = models.CharField(max_length=32, choices=Type.choices)
    params = models.JSONField(default=dict, blank=True)
    severity = models.CharField(max_length=8, choices=Severity.choices, default=Severity.MEDIUM)
    # Empty list: send to every active company admin.
    notify_emails = models.JSONField(default=list, blank=True)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["company", "type", "active"], name="alertrule_lookup")]

    def save(self, *args, **kwargs):
        self.params = normalize_params(self.type, self.params)
        self.notify_emails = self._clean_emails(self.notify_emails)
        super().save(*args, **kwargs)

    @staticmethod
    def _clean_emails(emails):
        if not isinstance(emails, list):
            raise ValidationError({"notify_emails": "Must be a list."})
        out = []
        for email in emails:
            email = email.strip().lower() if isinstance(email, str) else ""
            validate_email(email)
            if email not in out:
                out.append(email)
        return out

    def __str__(self):
        return f"{self.name} ({self.type})"


class Alert(TenantModel):
    EMPLOYEE_PATH = "employee"  # managers see alerts for their departments' employees only

    rule = models.ForeignKey(AlertRule, null=True, blank=True, on_delete=models.SET_NULL, related_name="alerts")
    type = models.CharField(max_length=32, choices=AlertRule.Type.choices)
    severity = models.CharField(max_length=8, choices=Severity.choices)
    employee = models.ForeignKey("monitoring.Employee", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    device = models.ForeignKey("devices.Device", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # The Windows session the alert came from, so map_windows_account() can re-attribute `employee`.
    session = models.ForeignKey("monitoring.Session", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    # When the triggering thing happened (capture time); created_at is when we noticed.
    occurred_at = models.DateTimeField(default=timezone.now)
    details = models.JSONField(default=dict, blank=True)
    evidence_screenshot = models.ForeignKey(
        "capture.Screenshot", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    # Identifies the triggering condition, so evaluating it again never makes a second alert.
    dedupe_key = models.CharField(max_length=255)
    acknowledged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    notified_at = models.DateTimeField(null=True, blank=True)
    notify_attempts = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "dedupe_key"], name="uniq_alert_dedupe")]
        indexes = [
            models.Index(fields=["company", "-created_at"], name="alert_company_recent"),
            models.Index(fields=["notified_at", "created_at"], name="alert_unsent"),
            # The sidebar's open-alert count, on every dashboard page.
            models.Index(
                fields=["company"], condition=models.Q(acknowledged_at__isnull=True), name="alert_open_by_company"
            ),
        ]
