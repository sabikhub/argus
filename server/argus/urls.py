from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/agent/", include("devices.urls")),
    path("app/", include("dashboard.urls")),
]
