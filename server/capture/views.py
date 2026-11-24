import logging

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
from capture.tasks import make_screenshot_thumb, make_video_thumb
from devices.auth import DeviceAuthentication, IsDevice
from monitoring.models import Session, WindowsAccount

log = logging.getLogger(__name__)

TOKEN_SALT = "argus.upload"
KINDS = {
    "screenshot": {"model": Screenshot, "content_type": "image/webp", "ext": "webp", "time_field": "taken_at"},
    "video": {"model": VideoSegment, "content_type": "video/mp4", "ext": "mp4", "time_field": "start"},
}


def object_key(company_id, kind, start, device_id, session_pk, monitor):
    """One object per capture. Identical bytes captured twice are stored twice, so no object is ever shared."""
    ms = int(start.timestamp() * 1000)
    return f"{company_id}/{kind}/{start:%Y/%m/%d}/{device_id}/{session_pk}-{ms}-{monitor}.{KINDS[kind]['ext']}"


def capture_identity(kind, session, start, monitor):
    """Lookup kwargs for the row that represents one capture (matches the model's unique constraint)."""
    return {"session": session, KINDS[kind]["time_field"]: start, "monitor": monitor}


def _enqueue_thumb(task, pk):
    try:
        task.delay(pk)
    except Exception:  # broker down: the hourly sweep_missing_thumbs task picks it up later
        log.exception("could not enqueue thumbnail task=%s pk=%s", task.name, pk)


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
    if kind["model"].objects.filter(**capture_identity(data["kind"], session, data["start"], data["monitor"])).exists():
        return Response({"already_uploaded": True})

    key = object_key(device.company_id, data["kind"], data["start"], device.pk, session.pk, data["monitor"])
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


def _is_referenced(key):
    return Screenshot.objects.filter(object_key=key).exists() or VideoSegment.objects.filter(object_key=key).exists()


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
        if not _is_referenced(t["key"]):
            storage.delete_keys([t["key"]])
        return Response({"detail": "Uploaded size does not match."}, status=status.HTTP_409_CONFLICT)

    start = parse_datetime(t["start"])
    session = None
    wa_id = Session.objects.filter(pk=t["session"]).values_list("windows_account_id", flat=True).first()
    with transaction.atomic():
        if wa_id is not None:
            # Same lock order as ingest_batch (Windows account, then session) to avoid deadlocks.
            # The account lock stops a concurrent map_windows_account() changing employee_id under us;
            # the session lock stops a concurrent purge deleting the session before the insert.
            wa = WindowsAccount.objects.select_for_update().filter(pk=wa_id).first()
            session = Session.objects.select_for_update().filter(pk=t["session"]).first()
        if session is not None:
            defaults = {
                "company_id": device.company_id,
                "employee_id": wa.employee_id,
                "object_key": t["key"],
                "size": t["size"],
                "sha256": t["sha256"],
            }
            identity = capture_identity(t["kind"], session, start, t["monitor"])
            if t["kind"] == "screenshot":
                obj, created = Screenshot.objects.get_or_create(
                    **identity, defaults={**defaults, "trigger": t["trigger"]}
                )
                thumb_task = make_screenshot_thumb
            else:
                obj, created = VideoSegment.objects.get_or_create(
                    **identity, defaults={**defaults, "end": parse_datetime(t["end"])}
                )
                thumb_task = make_video_thumb
            if created or not obj.thumb_key:
                pk = obj.pk
                transaction.on_commit(lambda: _enqueue_thumb(thumb_task, pk), robust=True)
    if session is None:
        storage.delete_keys([t["key"]])
        return Response({"detail": "Session no longer exists."}, status=status.HTTP_409_CONFLICT)
    return Response(
        {"id": obj.pk, "created": created}, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK
    )
