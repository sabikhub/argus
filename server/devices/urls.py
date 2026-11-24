from django.urls import path

from devices import views
from monitoring.views import ingest_events

urlpatterns = [
    path("enroll", views.enroll, name="agent-enroll"),
    path("config", views.agent_config, name="agent-config"),
    path("events", ingest_events, name="agent-events"),
]
