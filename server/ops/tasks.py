import logging

from celery import shared_task

from companies.models import Company
from ops.retention import purge_company
from ops.storage_watch import check_storage

log = logging.getLogger(__name__)


@shared_task(name="ops.tasks.retention_purge")
def retention_purge():
    results = {}
    for company in Company.objects.all():
        results[company.pk] = purge_company(company)
        log.info("retention purge company=%s result=%s", company.pk, results[company.pk])
    return results


@shared_task(name="ops.tasks.storage_watch")
def storage_watch():
    return check_storage()
