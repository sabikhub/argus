from celery import shared_task

from analytics import rollup


@shared_task(name="analytics.tasks.rollup_recent")
def rollup_recent():
    return rollup.rollup_recent()
