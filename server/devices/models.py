import secrets
import uuid
from datetime import timedelta

from django.db import models
from django.utils import timezone

from companies.tenancy import TenantModel
from devices.crypto import sha256_hex


class EnrollmentToken(TenantModel):
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    max_uses = models.PositiveIntegerField(default=50)
    uses = models.PositiveIntegerField(default=0)
    revoked = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    @classmethod
    def issue(cls, company, days=7, max_uses=50):
        """Create a token. Returns (token, raw_value); the raw value is shown once and never stored."""
        raw = secrets.token_urlsafe(32)
        token = cls.objects.create(
            company=company,
            token_hash=sha256_hex(raw),
            expires_at=timezone.now() + timedelta(days=days),
            max_uses=max_uses,
        )
        return token, raw

    def is_usable(self):
        return not self.revoked and self.uses < self.max_uses and self.expires_at > timezone.now()


class Device(TenantModel):
    class Status(models.TextChoices):
        ONLINE = "online", "Online"
        OFFLINE = "offline", "Offline"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    hostname = models.CharField(max_length=255)
    os_version = models.CharField(max_length=100)
    agent_version = models.CharField(max_length=32)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OFFLINE)
    last_seen = models.DateTimeField(null=True, blank=True)
    last_graceful_shutdown_at = models.DateTimeField(null=True, blank=True)
    health = models.JSONField(default=dict, blank=True)
    revoked = models.BooleanField(default=False)
    enrolled_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.hostname
