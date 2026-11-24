from django.db import models

from companies.tenancy import TenantModel


class Company(models.Model):
    name = models.CharField(max_length=200)
    timezone = models.CharField(max_length=64, default="Asia/Dhaka")
    plan = models.CharField(max_length=32, default="pro")
    seat_limit = models.PositiveIntegerField(default=10)
    stealth = models.BooleanField(default=True)
    video_retention_days = models.PositiveIntegerField(default=30)
    data_retention_days = models.PositiveIntegerField(default=365)
    capture_config = models.JSONField(default=dict, blank=True)
    uninstall_password_hash = models.CharField(max_length=256, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "companies"

    def __str__(self):
        return self.name


class Department(TenantModel):
    name = models.CharField(max_length=120)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "name"], name="uniq_department_per_company")]

    def __str__(self):
        return self.name
