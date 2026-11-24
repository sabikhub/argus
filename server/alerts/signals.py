from django.db.models.signals import post_save
from django.dispatch import receiver

from alerts.defaults import ensure_default_rules
from companies.models import Company


@receiver(post_save, sender=Company, dispatch_uid="alerts-default-rules")
def create_default_rules(sender, instance, created, raw=False, **kwargs):
    if created and not raw:
        ensure_default_rules(instance)
