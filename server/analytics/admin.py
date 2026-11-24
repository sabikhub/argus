from django.contrib import admin

from analytics.models import DailySummary, ProductivityRule


@admin.register(ProductivityRule)
class ProductivityRuleAdmin(admin.ModelAdmin):
    list_display = ("company", "department", "match_type", "pattern", "category")
    list_filter = ("company", "match_type", "category")


@admin.register(DailySummary)
class DailySummaryAdmin(admin.ModelAdmin):
    list_display = ("employee", "date", "productive_s", "unproductive_s", "neutral_s", "idle_s")
    list_filter = ("company", "date")
