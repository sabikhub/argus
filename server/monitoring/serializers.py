import json

from django.conf import settings
from rest_framework import serializers

from capture.serializers import check_agent_time
from monitoring.models import TamperEvent


class SessionInSerializer(serializers.Serializer):
    client_session_id = serializers.UUIDField()
    sid = serializers.CharField(max_length=184)
    username = serializers.CharField(max_length=256)
    domain = serializers.CharField(max_length=256, allow_blank=True, default="")
    started_at = serializers.DateTimeField()
    ended_at = serializers.DateTimeField(required=False, allow_null=True)

    def validate(self, attrs):
        if attrs.get("ended_at") and attrs["ended_at"] < attrs["started_at"]:
            raise serializers.ValidationError({"ended_at": "ended_at must not be before started_at."})
        return attrs


class _TimeRangeMixin:
    def validate(self, attrs):
        if attrs["end"] < attrs["start"]:
            raise serializers.ValidationError({"end": "end must not be before start."})
        return attrs


class ActivityInSerializer(_TimeRangeMixin, serializers.Serializer):
    event_id = serializers.UUIDField()
    start = serializers.DateTimeField()
    end = serializers.DateTimeField()
    app = serializers.CharField(max_length=256)
    title = serializers.CharField(max_length=1024, allow_blank=True, default="")
    url = serializers.CharField(max_length=2048, allow_blank=True, default="")
    idle = serializers.BooleanField(default=False)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        # Every overlap query relies on this bound (monitoring.activity.overlapping); the agent must split.
        if (attrs["end"] - attrs["start"]).total_seconds() > settings.ARGUS_MAX_ACTIVITY_SECONDS:
            raise serializers.ValidationError(
                {"end": f"Activity events must not be longer than {settings.ARGUS_MAX_ACTIVITY_SECONDS} s; split them."}
            )
        return attrs


class KeystrokesInSerializer(_TimeRangeMixin, serializers.Serializer):
    event_id = serializers.UUIDField()
    start = serializers.DateTimeField()
    end = serializers.DateTimeField()
    app = serializers.CharField(max_length=256)
    title = serializers.CharField(max_length=1024, allow_blank=True, default="")
    url = serializers.CharField(max_length=2048, allow_blank=True, default="")
    text = serializers.CharField(max_length=20000, trim_whitespace=False)


class ScreenTextInSerializer(serializers.Serializer):
    event_id = serializers.UUIDField()
    captured_at = serializers.DateTimeField()
    source = serializers.ChoiceField(choices=["screenshot", "video_frame"])
    ref_id = serializers.CharField(max_length=128, allow_blank=True, default="")
    text = serializers.CharField(max_length=50000, trim_whitespace=False)


MAX_TAMPER_DETAILS_BYTES = 4096
MAX_HEALTH_BYTES = 16384


def _json_size(value):
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode())


class TamperInSerializer(serializers.Serializer):
    event_id = serializers.UUIDField()
    at = serializers.DateTimeField()
    kind = serializers.ChoiceField(choices=TamperEvent.Kind.choices)
    details = serializers.DictField(required=False, default=dict)

    def validate_details(self, value):
        if _json_size(value) > MAX_TAMPER_DETAILS_BYTES:
            raise serializers.ValidationError("details too large.")
        return value

    def validate(self, attrs):
        # Tamper rows are purged by received_at, but a wild `at` would still skew the alert's occurred_at,
        # its dedupe bucket and the timeline, so hold it to the same window as media uploads.
        check_agent_time(attrs["at"], "at")
        return attrs


EVENT_SERIALIZERS = {
    "activity": ActivityInSerializer,
    "keystrokes": KeystrokesInSerializer,
    "screen_text": ScreenTextInSerializer,
    "tamper": TamperInSerializer,
}


class BatchSerializer(serializers.Serializer):
    session = SessionInSerializer()
    events = serializers.ListField(
        child=serializers.DictField(), allow_empty=True, max_length=settings.ARGUS_MAX_EVENTS_PER_BATCH
    )

    health = serializers.DictField(required=False)

    def validate_health(self, value):
        if _json_size(value) > MAX_HEALTH_BYTES:
            raise serializers.ValidationError("health too large.")
        return value

    def validate_events(self, items):
        validated, errors = [], {}
        for index, item in enumerate(items):
            kind = item.get("type")
            serializer_cls = EVENT_SERIALIZERS.get(kind) if isinstance(kind, str) else None
            if serializer_cls is None:
                errors[index] = {"type": ["Unknown event type."]}
                continue
            s = serializer_cls(data=item)
            if s.is_valid():
                validated.append((item["type"], s.validated_data))
            else:
                errors[index] = s.errors
        if errors:
            raise serializers.ValidationError(errors)
        return validated
