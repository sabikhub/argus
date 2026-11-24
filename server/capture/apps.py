from django.apps import AppConfig


class CaptureConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "capture"

    def ready(self):
        from capture import signals  # noqa: F401  (connects post_delete handlers)
