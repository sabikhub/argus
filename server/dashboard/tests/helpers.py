import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone
from django_otp import DEVICE_ID_SESSION_KEY
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.models import Role, User
from alerts.models import Alert, AlertRule, Severity
from analytics.models import Category, DailySummary, ProductivityRule
from capture.models import Screenshot, VideoSegment
from companies.models import Department
from dashboard.services.twofactor import otp_required
from devices.models import Device, EnrollmentToken
from monitoring.models import ActivityEvent, Employee, KeystrokeBlock, ScreenText, Session, WindowsAccount

PASSWORD = "Correct-Horse-Battery-9"
DHAKA = ZoneInfo("Asia/Dhaka")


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


def local(day, hour, minute=0):
    """An aware datetime at hour:minute on `day` in Asia/Dhaka."""
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=DHAKA)


def make_employee(company, name, department=None, online=True):
    """An employee with a PC, a mapped Windows account and an open session (as .device and .session)."""
    employee = Employee.objects.create(company=company, name=name, department=department)
    employee.device = Device.objects.create(
        company=company,
        hostname=f"{name}-PC",
        os_version="Windows 11",
        agent_version="0.1.0",
        status=Device.Status.ONLINE if online else Device.Status.OFFLINE,
    )
    account = WindowsAccount.objects.create(
        company=company, sid=f"S-1-5-21-{uuid.uuid4().int % 10**9}", username=name.lower(), employee=employee
    )
    employee.session = Session.objects.create(
        company=company,
        device=employee.device,
        windows_account=account,
        client_session_id=uuid.uuid4(),
        started_at=timezone.now() - timedelta(days=30),
    )
    return employee


def add_event(employee, start, end, app="chrome.exe", domain="", title="", idle=False):
    return ActivityEvent.objects.create(
        company=employee.company, session=employee.session, employee=employee, event_id=uuid.uuid4(),
        start=start, end=end, app=app, domain=domain, title=title, idle=idle,
    )


def add_summary(employee, day, **fields):
    return DailySummary.objects.create(company=employee.company, employee=employee, date=day, **fields)


def add_shot(employee, taken_at, monitor=0):
    return Screenshot.objects.create(
        company=employee.company, session=employee.session, employee=employee, taken_at=taken_at,
        monitor=monitor, object_key=f"{employee.company_id}/shots/{uuid.uuid4().hex}.webp", size=1000, sha256="0" * 64,
    )


def add_video(employee, start, end=None, monitor=0, thumb_key=""):
    """A 5-minute VideoSegment (unless `end` is given) in the employee's open session."""
    return VideoSegment.objects.create(
        company=employee.company, session=employee.session, employee=employee, start=start,
        end=end or start + timedelta(minutes=5), monitor=monitor,
        object_key=f"{employee.company_id}/video/{uuid.uuid4().hex}.mp4", size=1000, sha256="0" * 64,
        thumb_key=thumb_key,
    )


def add_keys(employee, start, text, end=None, app="chrome.exe", title="", url=""):
    return KeystrokeBlock.objects.create(
        company=employee.company, session=employee.session, employee=employee, event_id=uuid.uuid4(),
        start=start, end=end or start, app=app, title=title, url=url, text=text,
    )


def add_text(employee, captured_at, text):
    return ScreenText.objects.create(
        company=employee.company, session=employee.session, employee=employee, event_id=uuid.uuid4(),
        captured_at=captured_at, source=ScreenText.Source.SCREENSHOT, text=text,
    )


def add_alert(employee=None, company=None, type=AlertRule.Type.TAMPER, severity=Severity.HIGH, **fields):
    """An Alert for `employee` (in their open session), or an unmapped one for `company`."""
    fields.setdefault("session", employee.session if employee is not None else None)
    return Alert.objects.create(
        company=company or employee.company, employee=employee, type=type, severity=severity,
        dedupe_key=f"test:{uuid.uuid4().hex}", **fields,
    )


def add_rule(company, type=AlertRule.Type.KEYWORD_KEYS, name="Salary talk", **fields):
    keyword_types = (AlertRule.Type.KEYWORD_KEYS, AlertRule.Type.KEYWORD_SCREEN)
    fields.setdefault("params", {"keywords": ["salary"]} if type in keyword_types else {})
    return AlertRule.objects.create(company=company, name=name, type=type, **fields)


def make_staff(company, role=Role.MANAGER, email=None, departments=(), name=""):
    """A dashboard user of `company` with PASSWORD, for code that cannot use the make_user fixture."""
    user = User.objects.create_user(
        email or f"u{uuid.uuid4().hex[:10]}@este.test", PASSWORD, role=role, company=company, name=name
    )
    if departments:
        user.managed_departments.set(departments)
    return user


def add_device(company, hostname=None, **fields):
    return Device.objects.create(
        company=company, hostname=hostname or f"PC-{uuid.uuid4().hex[:6]}", os_version="Windows 11",
        agent_version="0.1.0", **fields,
    )


def add_windows_account(company, username=None, employee=None):
    return WindowsAccount.objects.create(
        company=company, sid=f"S-1-5-21-{uuid.uuid4().int % 10**9}", username=username or f"user{uuid.uuid4().hex[:6]}",
        employee=employee,
    )


def add_productivity_rule(company, pattern=None, match_type="app", category=Category.PRODUCTIVE, department=None):
    return ProductivityRule.objects.create(
        company=company, department=department, match_type=match_type,
        pattern=pattern or f"app{uuid.uuid4().hex[:6]}.exe", category=category,
    )


def add_token(company, days=7, max_uses=10):
    """An enrolment token (the raw value is thrown away)."""
    return EnrollmentToken.issue(company, days=days, max_uses=max_uses)[0]


def add_department(company, name=None):
    return Department.objects.create(company=company, name=name or f"Dept {uuid.uuid4().hex[:6]}")
