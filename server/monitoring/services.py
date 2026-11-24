from django.db import transaction

from monitoring.models import ActivityEvent, KeystrokeBlock, ScreenText

CAPTURED_MODELS = (ActivityEvent, KeystrokeBlock, ScreenText)


def map_windows_account(windows_account, employee):
    """Link a Windows account to an employee (or unlink with None) and re-attribute all its captured rows."""
    if employee is not None and employee.company_id != windows_account.company_id:
        raise ValueError("Employee belongs to a different company.")
    with transaction.atomic():
        windows_account.employee = employee
        windows_account.save(update_fields=["employee"])
        for model in CAPTURED_MODELS:
            model.objects.filter(session__windows_account=windows_account).update(employee=employee)
