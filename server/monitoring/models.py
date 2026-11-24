from django.conf import settings
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVector, SearchVectorField
from django.db import models
from django.utils import timezone

from companies.tenancy import TenantModel


class Employee(TenantModel):
    EMPLOYEE_PATH = ""

    name = models.CharField(max_length=200)
    department = models.ForeignKey(
        "companies.Department", null=True, blank=True, on_delete=models.SET_NULL, related_name="employees"
    )
    manager = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="direct_reports"
    )
    active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class WindowsAccount(TenantModel):
    EMPLOYEE_PATH = "employee"

    sid = models.CharField(max_length=184)
    username = models.CharField(max_length=256)
    domain = models.CharField(max_length=256, blank=True)
    employee = models.ForeignKey(
        Employee, null=True, blank=True, on_delete=models.SET_NULL, related_name="windows_accounts"
    )

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "sid"], name="uniq_windows_sid_per_company")]

    def __str__(self):
        return f"{self.domain}\\{self.username}" if self.domain else self.username


class Session(TenantModel):
    EMPLOYEE_PATH = "windows_account__employee"

    device = models.ForeignKey("devices.Device", on_delete=models.CASCADE, related_name="sessions")
    windows_account = models.ForeignKey(WindowsAccount, on_delete=models.CASCADE, related_name="sessions")
    client_session_id = models.UUIDField()
    started_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["device", "client_session_id"], name="uniq_client_session_per_device")
        ]


def search_vector_column():
    """Stored tsvector of `text`. The 'simple' config lowercases and splits on punctuation and spaces,
    with no stemming, so Bangla and English both tokenise (checked on postgres:16-alpine)."""
    return models.GeneratedField(
        expression=SearchVector("text", config="simple"),
        output_field=SearchVectorField(),
        db_persist=True,
    )


class CapturedRow(TenantModel):
    """Common fields for every row uploaded by the agent. event_id makes ingest idempotent."""

    EMPLOYEE_PATH = "employee"

    event_id = models.UUIDField(unique=True)
    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name="+")
    employee = models.ForeignKey(Employee, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # Server receive time. Lets the alert sweep re-check recently ingested rows whatever their capture time.
    received_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        abstract = True


class ActivityEvent(CapturedRow):
    start = models.DateTimeField()
    end = models.DateTimeField()
    app = models.CharField(max_length=256)
    title = models.CharField(max_length=1024, blank=True)
    url = models.CharField(max_length=2048, blank=True)
    domain = models.CharField(max_length=255, blank=True)
    idle = models.BooleanField(default=False)

    class Meta:
        indexes = [
            models.Index(fields=["employee", "start"], name="activity_employee_start"),
            models.Index(fields=["company", "start"], name="activity_company_start"),
        ]


class KeystrokeBlock(CapturedRow):
    start = models.DateTimeField()
    end = models.DateTimeField()
    app = models.CharField(max_length=256)
    title = models.CharField(max_length=1024, blank=True)
    url = models.CharField(max_length=2048, blank=True)
    text = models.TextField()
    tsv = search_vector_column()

    class Meta:
        indexes = [
            models.Index(fields=["employee", "start"], name="keys_employee_start"),
            models.Index(fields=["received_at"], name="keys_received"),
            GinIndex(fields=["tsv"], name="keys_tsv"),
        ]


class ScreenText(CapturedRow):
    class Source(models.TextChoices):
        SCREENSHOT = "screenshot", "Screenshot"
        VIDEO_FRAME = "video_frame", "Video frame"

    captured_at = models.DateTimeField()
    source = models.CharField(max_length=16, choices=Source.choices)
    ref_id = models.CharField(max_length=128, blank=True)
    text = models.TextField()
    tsv = search_vector_column()

    class Meta:
        indexes = [
            models.Index(fields=["employee", "captured_at"], name="screentext_employee_time"),
            models.Index(fields=["received_at"], name="screentext_received"),
            GinIndex(fields=["tsv"], name="screentext_tsv"),
        ]


class TamperEvent(CapturedRow):
    """Something tried to stop, blind or remove the agent. Reported by the agent itself."""

    class Kind(models.TextChoices):
        SERVICE_STOP_ATTEMPT = "service_stop_attempt", "Tried to stop the service"
        HELPER_KILLED = "helper_killed", "Capture helper was killed"
        UNINSTALL_ATTEMPT = "uninstall_attempt", "Uninstall attempt"
        CLOCK_CHANGED = "clock_changed", "System clock changed"
        CAPTURE_BLOCKED = "capture_blocked", "Screen capture blocked"
        CONFIG_TAMPERED = "config_tampered", "Agent files or config changed"
        OTHER = "other", "Other"

    at = models.DateTimeField()
    kind = models.CharField(max_length=32, choices=Kind.choices)
    details = models.JSONField(default=dict, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["employee", "at"], name="tamper_employee_at"),
            models.Index(fields=["received_at"], name="tamper_received"),
        ]
