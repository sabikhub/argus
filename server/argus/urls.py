from django.contrib import admin
from django.urls import include, path
from django_otp.admin import OTPAdminSite

# The admin is the super admins' tool, so it needs the same second factor as the dashboard (spec §7).
admin.site.__class__ = OTPAdminSite

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/agent/", include("devices.urls")),
    path("app/", include("dashboard.urls")),
]
