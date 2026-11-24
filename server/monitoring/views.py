from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.response import Response

from devices.auth import DeviceAuthentication, IsDevice
from monitoring.serializers import BatchSerializer
from monitoring.services import SessionConflict, ingest_batch


@api_view(["POST"])
@authentication_classes([DeviceAuthentication])
@permission_classes([IsDevice])
def ingest_events(request):
    s = BatchSerializer(data=request.data)
    s.is_valid(raise_exception=True)
    try:
        received = ingest_batch(
            request.auth, s.validated_data["session"], s.validated_data["events"], health=s.validated_data.get("health")
        )
    except SessionConflict:
        return Response(
            {"detail": "client_session_id already belongs to another Windows account."},
            status=status.HTTP_409_CONFLICT,
        )
    return Response({"received": received})
