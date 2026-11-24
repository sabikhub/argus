from django.contrib import admin

from analytics.models import ProductivityRule


@admin.register(ProductivityRule)
class ProductivityRuleAdmin(admin.ModelAdmin):
    list_display = ("company", "department", "match_type", "pattern", "category")
    list_filter = ("company", "match_type", "category")
