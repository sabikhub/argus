import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone
from django_otp import DEVICE_ID_SESSION_KEY
from django_otp.plugins.otp_totp.models import TOTPDevice

from analytics.models import DailySummary
from capture.models import Screenshot
from dashboard.services.twofactor import otp_required
from devices.models import Device
from monitoring.models import ActivityEvent, Employee, Session, WindowsAccount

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
