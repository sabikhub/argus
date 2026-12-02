import os
from datetime import timedelta
from pathlib import Path

from argus.proxies import parse_trusted_proxies

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
DEBUG = os.environ.get("DJANGO_DEBUG", "0") == "1"
ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")

INSTALLED_APPS = [
    # Must precede staticfiles: daphne replaces `runserver` with an ASGI server so
    # /ws/agent is reachable. Without it `manage.py runserver` serves WSGI only and
    # every WebSocket upgrade returns 404.
    "daphne",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "whitenoise.runserver_nostatic",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    "rest_framework",
    "channels",
    "django_otp",
    "django_otp.plugins.otp_totp",
    "django_otp.plugins.otp_static",
    "axes",
    "companies",
    "accounts",
    "monitoring",
    "devices",
    "capture",
    "analytics",
    "ops",
    "alerts",
    "audit",
    "dashboard",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django_otp.middleware.OTPMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "dashboard.middleware.DashboardAccessMiddleware",
    # AxesMiddleware must stay last (django-axes docs).
    "axes.middleware.AxesMiddleware",
]

ROOT_URLCONF = "argus.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "dashboard.context_processors.nav",
            ],
        },
    },
]

WSGI_APPLICATION = "argus.wsgi.application"
ASGI_APPLICATION = "argus.asgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("POSTGRES_DB", "argus"),
        "USER": os.environ.get("POSTGRES_USER", "argus"),
        "PASSWORD": os.environ.get("POSTGRES_PASSWORD", ""),
        "HOST": os.environ.get("POSTGRES_HOST", "db"),
        "PORT": os.environ.get("POSTGRES_PORT", "5432"),
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]

# Invitation and "forgot password" links (Django's PasswordResetTokenGenerator) work for 3 days.
PASSWORD_RESET_TIMEOUT = 3 * 24 * 3600

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_USER_MODEL = "accounts.User"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
}

# Argus agent protocol
ARGUS_DEVICE_KEY_SECRET = os.environ["ARGUS_DEVICE_KEY_SECRET"]
ARGUS_AGENT_CLOCK_SKEW_SECONDS = 300
# Oldest capture an agent may still upload (matches the agent's offline queue horizon).
ARGUS_MAX_BACKLOG_DAYS = 14
ARGUS_MAX_EVENTS_PER_BATCH = 5000
# Longest activity event accepted. The agent splits events at every batch flush (about 30 s) and never
# sends one longer than this, so every "overlaps [A, B)" query can also bound start from below
# (start >= A - this), which keeps the start index scan two-sided.
ARGUS_MAX_ACTIVITY_SECONDS = 900
# Agent batches can be large after an offline backlog; agents must keep each request under this size.
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024

# Celery / Redis
REDIS_URL = os.environ.get("REDIS_URL", "redis://redis:6379/0")
CELERY_BROKER_URL = REDIS_URL
CELERY_TIMEZONE = "UTC"
CELERY_TASK_ACKS_LATE = True
# With acks_late, Redis redelivers any task unacked after visibility_timeout (default 1 h). The nightly
# purge can run longer than that, so allow 4 h before it is assumed lost and run a second time.
CELERY_BROKER_TRANSPORT_OPTIONS = {"visibility_timeout": 4 * 3600}

CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL}}
CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {"hosts": [REDIS_URL]},
    }
}

# S3-compatible object storage (SeaweedFS in dev/VPS; Spaces/B2 later)
ARGUS_S3 = {
    "endpoint_url": os.environ.get("S3_ENDPOINT_URL", "http://s3:8333"),
    # Host the *agent* uses for presigned URLs; must match what the agent connects to.
    "public_endpoint_url": os.environ.get("S3_PUBLIC_ENDPOINT_URL", os.environ.get("S3_ENDPOINT_URL", "http://s3:8333")),
    "access_key": os.environ.get("S3_ACCESS_KEY", ""),
    "secret_key": os.environ.get("S3_SECRET_KEY", ""),
    "bucket": os.environ.get("S3_BUCKET", "argus"),
    "region": os.environ.get("S3_REGION", "us-east-1"),
}
ARGUS_UPLOAD_URL_TTL_SECONDS = 600
ARGUS_UPLOAD_TOKEN_MAX_AGE_SECONDS = 3600
ARGUS_UPLOAD_MAX_BYTES = {"screenshot": 5 * 1024 * 1024, "video": 200 * 1024 * 1024}
ARGUS_VIDEO_MAX_SECONDS = 3600
ARGUS_STORAGE_CAPACITY_BYTES = int(os.environ.get("ARGUS_STORAGE_CAPACITY_BYTES", str(200 * 1024**3)))
ARGUS_STORAGE_ALERT_RATIO = 0.85

DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "argus@nexityservices.com")
EMAIL_BACKEND = os.environ.get("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = os.environ.get("EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "1") == "1"
EMAIL_TIMEOUT = 20

# Used to build links in emails.
ARGUS_PUBLIC_BASE_URL = os.environ.get("ARGUS_PUBLIC_BASE_URL", "https://argus.nexityservices.com").rstrip("/")
# The unsent-email sweep retries an alert until this many attempts, and only for 24 h after it was created.
ARGUS_ALERT_EMAIL_MAX_ATTEMPTS = 10

# A device that has made no authenticated request for this long is shown offline.
ARGUS_DEVICE_OFFLINE_SECONDS = 300
# Offline alerts only for devices seen within this window, so long-retired PCs do not alert.
ARGUS_OFFLINE_LOOKBACK_HOURS = 24

# Dashboard sessions and cookies (spec §7). Cookies are Secure whenever DEBUG is off.
SESSION_COOKIE_AGE = 12 * 60 * 60
SESSION_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
# Behind Caddy the request reaches Django as plain HTTP; the browser's Origin is the public https URL.
CSRF_TRUSTED_ORIGINS = [ARGUS_PUBLIC_BASE_URL]

# Login throttling (django-axes): lock a username+IP pair for 30 minutes after 5 failures.
AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]
AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = timedelta(minutes=30)
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]
AXES_RESET_ON_SUCCESS = True

# Two-factor authentication: label shown in authenticator apps.
OTP_TOTP_ISSUER = "Argus"

# Static files are served by whitenoise. Production runs collectstatic, which builds the hashed manifest.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        if DEBUG
        else "whitenoise.storage.CompressedManifestStaticFilesStorage"
    },
}

# Proxies (IPs or CIDRs, comma-separated) whose X-Forwarded-For is trusted: Caddy's address in production.
# Empty means X-Forwarded-For is never trusted and REMOTE_ADDR is the client.
# Parsed here, once: a malformed entry stops startup with ImproperlyConfigured.
ARGUS_TRUSTED_PROXIES = parse_trusted_proxies(os.environ.get("ARGUS_TRUSTED_PROXIES", ""))
AXES_CLIENT_IP_CALLABLE = "audit.ip.client_ip"

LOGIN_URL = "dashboard:login"
LOGIN_REDIRECT_URL = "dashboard:overview"
AXES_LOCKOUT_TEMPLATE = "dashboard/auth/lockout.html"
# The login form posts the email in a field named "username"; axes defaults to User.USERNAME_FIELD ("email") and would record no username.
AXES_USERNAME_FORM_FIELD = "username"
# Lockouts are keyed on the lower-cased email, so changing case does not reset the failure count.
AXES_USERNAME_CALLABLE = "accounts.usernames.axes_username"
