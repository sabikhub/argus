from django.db import models

from companies.tenancy import TenantModel


class MediaRow(TenantModel):
    EMPLOYEE_PATH = "employee"

    session = models.ForeignKey("monitoring.Session", on_delete=models.CASCADE, related_name="+")
    employee = models.ForeignKey("monitoring.Employee", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    monitor = models.PositiveSmallIntegerField(default=0)
    object_key = models.CharField(max_length=512)
    size = models.PositiveBigIntegerField()
    # Content hash for integrity/forensics only. Rows are identified by capture (session, time, monitor):
    # two captures with identical pixels are still two captures.
    sha256 = models.CharField(max_length=64, db_index=True)

    class Meta:
        abstract = True


class Screenshot(MediaRow):
    class Trigger(models.TextChoices):
        INTERVAL = "interval", "Interval"
        ALERT = "alert", "Alert"
        MANUAL = "manual", "Manual"

    taken_at = models.DateTimeField()
    trigger = models.CharField(max_length=16, choices=Trigger.choices, default=Trigger.INTERVAL)
    # 320 px wide WebP for the gallery, made by capture.tasks.make_screenshot_thumb. Blank until then.
    thumb_key = models.CharField(max_length=512, blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["session", "taken_at", "monitor"], name="uniq_screenshot_capture")
        ]
        indexes = [models.Index(fields=["employee", "taken_at"], name="shot_employee_time")]


class VideoSegment(MediaRow):
    start = models.DateTimeField()
    end = models.DateTimeField()
    thumb_key = models.CharField(max_length=512, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["session", "start", "monitor"], name="uniq_video_capture")]
        indexes = [models.Index(fields=["employee", "start"], name="video_employee_start")]
