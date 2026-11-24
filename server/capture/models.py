from django.db import models

from companies.tenancy import TenantModel


class MediaRow(TenantModel):
    EMPLOYEE_PATH = "employee"

    session = models.ForeignKey("monitoring.Session", on_delete=models.CASCADE, related_name="+")
    employee = models.ForeignKey("monitoring.Employee", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    monitor = models.PositiveSmallIntegerField(default=0)
    object_key = models.CharField(max_length=512)
    size = models.PositiveBigIntegerField()
    sha256 = models.CharField(max_length=64)

    class Meta:
        abstract = True


class Screenshot(MediaRow):
    class Trigger(models.TextChoices):
        INTERVAL = "interval", "Interval"
        ALERT = "alert", "Alert"
        MANUAL = "manual", "Manual"

    taken_at = models.DateTimeField()
    trigger = models.CharField(max_length=16, choices=Trigger.choices, default=Trigger.INTERVAL)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "sha256"], name="uniq_screenshot_sha_per_company")]
        indexes = [models.Index(fields=["employee", "taken_at"], name="shot_employee_time")]


class VideoSegment(MediaRow):
    start = models.DateTimeField()
    end = models.DateTimeField()
    thumb_key = models.CharField(max_length=512, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "sha256"], name="uniq_video_sha_per_company")]
        indexes = [models.Index(fields=["employee", "start"], name="video_employee_start")]
