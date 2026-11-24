from datetime import timedelta

from django.conf import settings

import argus.settings as raw


def test_session_and_csrf_cookies_are_hardened():
    assert settings.SESSION_COOKIE_AGE == 12 * 60 * 60
    assert settings.SESSION_COOKIE_HTTPONLY is True
    assert settings.CSRF_COOKIE_HTTPONLY is True
    assert settings.SESSION_COOKIE_SAMESITE == "Lax"
    assert settings.CSRF_COOKIE_SAMESITE == "Lax"
    # pytest-django flips settings.DEBUG at runtime, so check the values as computed at import.
    assert raw.SESSION_COOKIE_SECURE is (not raw.DEBUG)
    assert raw.CSRF_COOKIE_SECURE is (not raw.DEBUG)
    assert settings.ARGUS_PUBLIC_BASE_URL in settings.CSRF_TRUSTED_ORIGINS


def test_login_throttling_uses_axes_by_username_and_ip():
    assert settings.AUTHENTICATION_BACKENDS == [
        "axes.backends.AxesStandaloneBackend",
        "django.contrib.auth.backends.ModelBackend",
    ]
    assert settings.AXES_FAILURE_LIMIT == 5
    assert settings.AXES_COOLOFF_TIME == timedelta(minutes=30)
    assert settings.AXES_LOCKOUT_PARAMETERS == [["username", "ip_address"]]
    assert settings.AXES_RESET_ON_SUCCESS is True
    assert settings.MIDDLEWARE[-1] == "axes.middleware.AxesMiddleware"


def test_otp_and_static_files_are_wired():
    for app in ("django_otp", "django_otp.plugins.otp_totp", "django_otp.plugins.otp_static", "axes"):
        assert app in settings.INSTALLED_APPS
    assert settings.INSTALLED_APPS.index("whitenoise.runserver_nostatic") < settings.INSTALLED_APPS.index(
        "django.contrib.staticfiles"
    )
    mw = settings.MIDDLEWARE
    assert mw[1] == "whitenoise.middleware.WhiteNoiseMiddleware"
    assert mw.index("django_otp.middleware.OTPMiddleware") == mw.index(
        "django.contrib.auth.middleware.AuthenticationMiddleware"
    ) + 1
    assert settings.OTP_TOTP_ISSUER == "Argus"
