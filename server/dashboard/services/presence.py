from dataclasses import dataclass
from datetime import timedelta

from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from devices.models import Device
from monitoring.activity import max_activity
from monitoring.models import ActivityEvent, Session

RECENT = timedelta(minutes=5)
ONLINE, IDLE, AWAY, OFFLINE = "online", "idle", "away", "offline"
STATUS_LABELS = {ONLINE: _("Online"), IDLE: _("Idle"), AWAY: _("Away"), OFFLINE: _("Offline")}


@dataclass(frozen=True)
class Presence:
    employee: object
    status: str
    app: str = ""
    title: str = ""

    @property
    def status_label(self):
        return STATUS_LABELS[self.status]


def presence_for(employees, now=None):
    """Presence for each employee, in the order given. `employees` must already be scoped.

    Anything but offline needs an open Windows session on a device the server currently sees as online
    (devices.auth marks it online on every request, alerts.engine marks it offline after
    ARGUS_DEVICE_OFFLINE_SECONDS). The latest activity event that ended in the last 5 minutes decides
    online or idle and gives the current app and window title. Connected with no such event is away:
    the agent is talking to us but has sent no activity.
    """
    now = now or timezone.now()
    employees = list(employees)
    ids = [e.pk for e in employees]
    connected = set(
        Session.objects.filter(
            windows_account__employee_id__in=ids,
            ended_at__isnull=True,
            device__status=Device.Status.ONLINE,
            device__revoked=False,
        ).values_list("windows_account__employee_id", flat=True)
    )
    latest = {
        e.employee_id: e
        for e in ActivityEvent.objects.filter(
            employee_id__in=ids, end__gte=now - RECENT, start__lte=now, start__gte=now - RECENT - max_activity()
        )
        .order_by("employee_id", "-end")
        .distinct("employee_id")
        .only("employee", "app", "title", "idle", "end")
    }
    result = []
    for employee in employees:
        event = latest.get(employee.pk)
        if employee.pk not in connected:
            result.append(Presence(employee, OFFLINE))
            continue
        if event is None:
            result.append(Presence(employee, AWAY))
            continue
        result.append(Presence(employee, IDLE if event.idle else ONLINE, event.app, event.title))
    return result
