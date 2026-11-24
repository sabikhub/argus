from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from django_otp.plugins.otp_totp.models import TOTPDevice

from dashboard.services.twofactor import sync_otp_enabled


@receiver(post_save, sender=TOTPDevice, dispatch_uid="dashboard-otp-enabled-save")
@receiver(post_delete, sender=TOTPDevice, dispatch_uid="dashboard-otp-enabled-delete")
def keep_otp_enabled_in_sync(sender, instance, **kwargs):
    sync_otp_enabled(instance.user_id)
