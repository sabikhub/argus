from django.urls import path

from devices import views

urlpatterns = [
    path("enroll", views.enroll, name="agent-enroll"),
]
