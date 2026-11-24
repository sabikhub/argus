from django.db import models

from companies.tenancy import TenantModel


class Category(models.TextChoices):
    PRODUCTIVE = "productive", "Productive"
    UNPRODUCTIVE = "unproductive", "Unproductive"
    NEUTRAL = "neutral", "Neutral"


class ProductivityRule(TenantModel):
    class MatchType(models.TextChoices):
        APP = "app", "Application (exe name)"
        DOMAIN = "domain", "Website domain"

    department = models.ForeignKey(
        "companies.Department", null=True, blank=True, on_delete=models.CASCADE, related_name="productivity_rules"
    )
    match_type = models.CharField(max_length=8, choices=MatchType.choices)
    pattern = models.CharField(max_length=255)
    category = models.CharField(max_length=16, choices=Category.choices)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["company", "department", "match_type", "pattern"],
                name="uniq_productivity_rule",
                nulls_distinct=False,
            )
        ]

    def save(self, *args, **kwargs):
        self.pattern = self.pattern.strip().lower()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.match_type}:{self.pattern} → {self.category}"


class DailySummary(TenantModel):
    EMPLOYEE_PATH = "employee"

    employee = models.ForeignKey("monitoring.Employee", on_delete=models.CASCADE, related_name="daily_summaries")
    date = models.DateField()
    productive_s = models.PositiveIntegerField(default=0)
    unproductive_s = models.PositiveIntegerField(default=0)
    neutral_s = models.PositiveIntegerField(default=0)
    idle_s = models.PositiveIntegerField(default=0)
    first_activity = models.DateTimeField(null=True, blank=True)
    last_activity = models.DateTimeField(null=True, blank=True)
    top_apps = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["employee", "date"], name="uniq_summary_per_employee_day")]
        indexes = [models.Index(fields=["company", "date"], name="summary_company_date")]
