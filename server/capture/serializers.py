from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from rest_framework import serializers


def agent_time_window(now=None):
    """(earliest, latest) acceptable agent-reported time: the offline backlog limit back, clock skew ahead."""
    now = now or timezone.now()
    return (
        now - timedelta(days=settings.ARGUS_MAX_BACKLOG_DAYS),
        now + timedelta(seconds=settings.ARGUS_AGENT_CLOCK_SKEW_SECONDS),
    )


def check_agent_time(value, field, window=None):
    """Raise ValidationError({field: ...}) unless `value` lies within agent_time_window()."""
    earliest, latest = window or agent_time_window()
    if value > latest:
        raise serializers.ValidationError({field: f"{field} is in the future."})
    if value < earliest:
        raise serializers.ValidationError({field: f"{field} is older than {settings.ARGUS_MAX_BACKLOG_DAYS} days."})


class UploadUrlSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=["screenshot", "video"])
    client_session_id = serializers.UUIDField()
    start = serializers.DateTimeField()
    end = serializers.DateTimeField(required=False)
    monitor = serializers.IntegerField(min_value=0, max_value=15, default=0)
    size = serializers.IntegerField(min_value=1)
    sha256 = serializers.RegexField(r"^[0-9a-f]{64}$")
    trigger = serializers.ChoiceField(choices=["interval", "alert", "manual"], default="interval")

    def validate(self, attrs):
        window = agent_time_window()
        _, latest = window
        check_agent_time(attrs["start"], "start", window)
        if attrs["kind"] == "video":
            if "end" not in attrs:
                raise serializers.ValidationError({"end": "Required for video."})
            if attrs["end"] < attrs["start"]:
                raise serializers.ValidationError({"end": "end must not be before start."})
            if attrs["end"] > latest:
                raise serializers.ValidationError({"end": "end is in the future."})
            if (attrs["end"] - attrs["start"]).total_seconds() > settings.ARGUS_VIDEO_MAX_SECONDS:
                raise serializers.ValidationError(
                    {"end": f"Segment is longer than {settings.ARGUS_VIDEO_MAX_SECONDS} seconds."}
                )
        limit = settings.ARGUS_UPLOAD_MAX_BYTES[attrs["kind"]]
        if attrs["size"] > limit:
            raise serializers.ValidationError({"size": f"Exceeds {limit} bytes for {attrs['kind']}."})
        return attrs


class UploadDoneSerializer(serializers.Serializer):
    upload_token = serializers.CharField(max_length=4096)
