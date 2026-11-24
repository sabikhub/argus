from django.contrib import admin

from audit.models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    """Read-only: audit rows are never added, edited or deleted by hand."""

    list_display = ("at", "action", "user", "company", "target", "ip")
    list_filter = ("action", "company")
    search_fields = ("target", "user__email")
    date_hierarchy = "at"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
