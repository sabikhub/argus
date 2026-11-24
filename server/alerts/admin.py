from django.contrib import admin

from alerts.models import Alert, AlertRule


@admin.register(AlertRule)
class AlertRuleAdmin(admin.ModelAdmin):
    list_display = ("name", "company", "type", "severity", "active")
    list_filter = ("type", "active", "company")


@admin.register(Alert)
class AlertAdmin(admin.ModelAdmin):
    list_display = ("created_at", "company", "type", "severity", "employee", "device", "notified_at", "acknowledged_at")
    list_filter = ("type", "severity", "company")
    raw_id_fields = ("employee", "device", "evidence_screenshot", "rule", "acknowledged_by")
