from django.contrib import admin

from devices.models import Device, EnrollmentToken


@admin.register(Device)
class DeviceAdmin(admin.ModelAdmin):
    list_display = ("hostname", "company", "agent_version", "status", "last_seen", "revoked")
    list_filter = ("company", "status", "revoked")


@admin.register(EnrollmentToken)
class EnrollmentTokenAdmin(admin.ModelAdmin):
    list_display = ("company", "expires_at", "uses", "max_uses", "revoked")
    readonly_fields = ("token_hash",)
