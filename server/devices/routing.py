from django.urls import path

from devices.consumers import AgentConsumer

websocket_urlpatterns = [path("ws/agent", AgentConsumer.as_asgi())]
