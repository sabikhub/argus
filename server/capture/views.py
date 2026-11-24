from django.conf import settings
from django.core import signing
from django.db import transaction
from django.utils.dateparse import parse_datetime
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.response import Response

from capture import storage
from capture.models import Screenshot, VideoSegment
from capture.serializers import UploadDoneSerializer, UploadUrlSerializer
from capture.tasks import make_video_thumb
from devices.auth import DeviceAuthentication, IsDevice
from monitoring.models import Session

TOKEN_SALT = "argus.upload"
KINDS = {
    "screenshot": {"model": Screenshot, "content_type": "image/webp", "ext": "webp"},
    "video": {"model": VideoSegment, "content_type": "video/mp4", "ext": "mp4"},
}


def object_key(company_id, kind, start, device_id, sha256):
    return f"{company_id}/{kind}/{start:%Y/%m/%d}/{device_id}/{sha256}.{KINDS[kind]['ext']}"


@api_view(["POST"])
@authentication_classes([DeviceAuthentication])
@permission_classes([IsDevice])
def upload_url(request):
    device = request.auth
    s = UploadUrlSerializer(data=request.data)
    s.is_valid(raise_exception=True)
    data = s.validated_data
    kind = KINDS[data["kind"]]

    session = Session.objects.filter(device=device, client_session_id=data["client_session_id"]).first()
    if session is None:
        return Response({"detail": "Unknown session; send its events first."}, status=status.HTTP_409_CONFLICT)
    if kind["model"].objects.filter(company_id=device.company_id, sha256=data["sha256"]).exists():
        return Response({"already_uploaded": True})

    key = object_key(device.company_id, data["kind"], data["start"], device.pk, data["sha256"])
    token = signing.dumps(
        {
            "device": str(device.pk),
            "session": session.pk,
            "kind": data["kind"],
            "key": key,
            "size": data["size"],
            "sha256": data["sha256"],
            "start": data["start"].isoformat(),
            "end": data["end"].isoformat() if data.get("end") else None,
            "monitor": data["monitor"],
            "trigger": data["trigger"],
        },
        salt=TOKEN_SALT,
    )
    return Response(
        {
            "already_uploaded": False,
            "url": storage.presign_put(
                key, kind["content_type"], data["size"], settings.ARGUS_UPLOAD_URL_TTL_SECONDS
            ),
            "method": "PUT",
            "headers": {"Content-Type": kind["content_type"], "Content-Length": str(data["size"])},
            "upload_token": token,
        }
    )


@api_view(["POST"])
@authentication_classes([DeviceAuthentication])
@permission_classes([IsDevice])
def upload_done(request):
    device = request.auth
    s = UploadDoneSerializer(data=request.data)
    s.is_valid(raise_exception=True)
    try:
        t = signing.loads(
            s.validated_data["upload_token"], salt=TOKEN_SALT, max_age=settings.ARGUS_UPLOAD_TOKEN_MAX_AGE_SECONDS
        )
    except signing.BadSignature:  # includes SignatureExpired
        return Response({"detail": "Invalid or expired upload token."}, status=status.HTTP_400_BAD_REQUEST)
    if t["device"] != str(device.pk):
        return Response({"detail": "Upload token belongs to another device."}, status=status.HTTP_403_FORBIDDEN)

    actual = storage.object_size(t["key"])
    if actual is None:
        return Response({"detail": "Object has not been uploaded."}, status=status.HTTP_409_CONFLICT)
    if actual != t["size"]:
        storage.delete_keys([t["key"]])
        return Response({"detail": "Uploaded size does not match."}, status=status.HTTP_409_CONFLICT)

    session = Session.objects.select_related("windows_account").get(pk=t["session"])
    common = {
        "session": session,
        "employee_id": session.windows_account.employee_id,
        "monitor": t["monitor"],
        "object_key": t["key"],
        "size": t["size"],
    }
    with transaction.atomic():
        if t["kind"] == "screenshot":
            obj, created = Screenshot.objects.get_or_create(
                company_id=device.company_id,
                sha256=t["sha256"],
                defaults={**common, "taken_at": parse_datetime(t["start"]), "trigger": t["trigger"]},
            )
        else:
            obj, created = VideoSegment.objects.get_or_create(
                company_id=device.company_id,
                sha256=t["sha256"],
                defaults={**common, "start": parse_datetime(t["start"]), "end": parse_datetime(t["end"])},
            )
            if created:
                transaction.on_commit(lambda: make_video_thumb.delay(obj.pk))
    return Response(
        {"id": obj.pk, "created": created}, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK
    )
