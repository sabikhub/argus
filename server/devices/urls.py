from django.urls import path

from capture.views import upload_done, upload_url
from devices import views
from monitoring.views import ingest_events

urlpatterns = [
    path("enroll", views.enroll, name="agent-enroll"),
    path("config", views.agent_config, name="agent-config"),
    path("events", ingest_events, name="agent-events"),
    path("upload-url", upload_url, name="agent-upload-url"),
    path("upload-done", upload_done, name="agent-upload-done"),
]
