import logging

from celery import shared_task

from companies.models import Company
from ops.orphans import sweep_orphans as _sweep_orphans
from ops.retention import purge_company
from ops.storage_watch import check_storage

log = logging.getLogger(__name__)


@shared_task(name="ops.tasks.retention_purge")
def retention_purge():
    """Purge every company; one company's failure is logged and does not stop the others."""
    results = {}
    for company in Company.objects.all():
        try:
            results[company.pk] = purge_company(company)
        except Exception:
            log.exception("retention purge failed company=%s", company.pk)
            continue
        log.info("retention purge company=%s result=%s", company.pk, results[company.pk])
    return results


@shared_task(name="ops.tasks.storage_watch")
def storage_watch():
    return check_storage()


@shared_task(name="ops.tasks.sweep_orphans")
def sweep_orphans():
    deleted = _sweep_orphans()
    log.info("orphan sweep deleted=%s", deleted)
    return deleted
