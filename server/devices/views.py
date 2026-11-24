from django.db import transaction
from django.db.models import F
from rest_framework import serializers, status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from devices.auth import DeviceAuthentication, IsDevice
from devices.config import build_agent_config
from devices.crypto import derive_device_key, sha256_hex
from companies.models import Company
from devices.models import Device, EnrollmentToken


class EnrollSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=256)
    hostname = serializers.CharField(max_length=255)
    os_version = serializers.CharField(max_length=100)
    agent_version = serializers.CharField(max_length=32)


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def enroll(request):
    s = EnrollSerializer(data=request.data)
    s.is_valid(raise_exception=True)
    data = s.validated_data
    with transaction.atomic():
        token = (
            EnrollmentToken.objects.select_for_update()
            .filter(token_hash=sha256_hex(data["token"]))
            .first()
        )
        if token is None or not token.is_usable():
            return Response({"detail": "Invalid or expired enrollment token."}, status=status.HTTP_403_FORBIDDEN)
        # Lock the company row so parallel enrolments on *different* tokens cannot exceed the seat limit.
        company = Company.objects.select_for_update().get(pk=token.company_id)
        active_devices = Device.objects.filter(company=company, revoked=False).count()
        if active_devices >= company.seat_limit:
            return Response({"detail": "Seat limit reached for this company."}, status=status.HTTP_403_FORBIDDEN)
        EnrollmentToken.objects.filter(pk=token.pk).update(uses=F("uses") + 1)
        device = Device.objects.create(
            company=company,
            hostname=data["hostname"],
            os_version=data["os_version"],
            agent_version=data["agent_version"],
        )
    return Response(
        {
            "device_id": str(device.pk),
            "device_key": derive_device_key(str(device.pk)),
            "config": build_agent_config(company),
        },
        status=status.HTTP_201_CREATED,
    )



@api_view(["GET"])
@authentication_classes([DeviceAuthentication])
@permission_classes([IsDevice])
def agent_config(request):
    return Response(build_agent_config(request.auth.company))
