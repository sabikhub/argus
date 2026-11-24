from django_otp import DEVICE_ID_SESSION_KEY
from django_otp.plugins.otp_totp.models import TOTPDevice

from dashboard.services.twofactor import otp_required

PASSWORD = "Correct-Horse-Battery-9"


def login_as(client, user, otp=None):
    """Sign `user` in as a completed dashboard login would.

    For roles that need 2FA (or with otp=True) it also stores a confirmed TOTP device in the session
    under DEVICE_ID_SESSION_KEY, exactly what django_otp.login() does. OTPMiddleware then marks the
    user verified on every request, so tests never depend on the current 30-second code.
    """
    client.force_login(user)
    if otp is None:
        otp = otp_required(user)
    if otp:
        device = TOTPDevice.objects.filter(user=user, confirmed=True).first() or TOTPDevice.objects.create(
            user=user, name="Test phone", confirmed=True
        )
        session = client.session
        session[DEVICE_ID_SESSION_KEY] = device.persistent_id
        session.save()
    return client
