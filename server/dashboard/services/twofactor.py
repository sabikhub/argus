from base64 import b32encode

import qrcode
from django.db import transaction
from django_otp.plugins.otp_static.models import StaticDevice, StaticToken
from django_otp.plugins.otp_totp.models import TOTPDevice
from qrcode.image.svg import SvgPathImage

from accounts.models import Role, User

BACKUP_CODE_COUNT = 10
OTP_REQUIRED_ROLES = (Role.SUPER_ADMIN, Role.COMPANY_ADMIN)


def otp_required(user):
    return user.role in OTP_REQUIRED_ROLES


PENDING_TOTP_SESSION_KEY = "argus_pending_totp"


def pending_totp_device(request):
    """The unconfirmed TOTP device bound to this session, so the QR code stays stable across reloads.

    Its pk lives in the session: another session (or anyone else holding the password) never sees the
    same secret. With no device in the session, or one that has gone, the user's other unconfirmed
    devices are deleted and a fresh one is created.
    """
    user = request.user
    pk = request.session.get(PENDING_TOTP_SESSION_KEY)
    device = TOTPDevice.objects.filter(pk=pk, user=user, confirmed=False).first() if pk else None
    if device is None:
        TOTPDevice.objects.filter(user=user, confirmed=False).delete()
        device = TOTPDevice.objects.create(user=user, name="Authenticator", confirmed=False)
        request.session[PENDING_TOTP_SESSION_KEY] = device.pk
    return device


def forget_pending_totp(request):
    request.session.pop(PENDING_TOTP_SESSION_KEY, None)


def manual_key(device):
    """Base32 secret in groups of four, for typing into an authenticator app."""
    key = b32encode(device.bin_key).decode()
    return " ".join(key[i : i + 4] for i in range(0, len(key), 4))


def qr_svg(device):
    """Inline SVG of the otpauth:// URL. qrcode's SVG factory needs no Pillow."""
    return qrcode.make(device.config_url, image_factory=SvgPathImage).to_string(encoding="unicode")


def issue_backup_codes(user):
    """Replace the user's backup codes with BACKUP_CODE_COUNT new single-use ones. Returns the codes."""
    StaticDevice.objects.filter(user=user).delete()
    static = StaticDevice.objects.create(user=user, name="Backup codes")
    codes = [StaticToken.random_token() for _ in range(BACKUP_CODE_COUNT)]
    StaticToken.objects.bulk_create([StaticToken(device=static, token=c) for c in codes])
    return codes


@transaction.atomic
def confirm_totp(device, token):
    """Confirm a pending device with a code from the app. Returns the new backup codes, or None if the code is wrong."""
    if not device.verify_token(token):
        return None
    device.confirmed = True
    device.save(update_fields=["confirmed"])
    TOTPDevice.objects.filter(user_id=device.user_id, confirmed=False).delete()
    return issue_backup_codes(device.user)


def verify_second_factor(user, token):
    """The confirmed device that accepts `token`, or None.

    Six digits are checked against TOTP devices, anything else against backup codes. Each device
    applies its own throttling and replay protection.
    """
    token = "".join((token or "").split()).lower()
    if not token:
        return None
    model = TOTPDevice if len(token) == 6 and token.isdigit() else StaticDevice
    with transaction.atomic():
        for device in model.objects.filter(user=user, confirmed=True).select_for_update():
            if device.verify_token(token):
                return device
    return None


def sync_otp_enabled(user_id):
    """Keep User.otp_enabled equal to "has a confirmed TOTP device" (wired up in dashboard.signals)."""
    enabled = TOTPDevice.objects.filter(user_id=user_id, confirmed=True).exists()
    User.objects.filter(pk=user_id).exclude(otp_enabled=enabled).update(otp_enabled=enabled)
