from django.conf import settings
from rest_framework import serializers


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
        if attrs["kind"] == "video":
            if "end" not in attrs:
                raise serializers.ValidationError({"end": "Required for video."})
            if attrs["end"] < attrs["start"]:
                raise serializers.ValidationError({"end": "end must not be before start."})
        limit = settings.ARGUS_UPLOAD_MAX_BYTES[attrs["kind"]]
        if attrs["size"] > limit:
            raise serializers.ValidationError({"size": f"Exceeds {limit} bytes for {attrs['kind']}."})
        return attrs


class UploadDoneSerializer(serializers.Serializer):
    upload_token = serializers.CharField(max_length=4096)
