"""Object deletion follows row deletion: whenever a media row goes (directly, in a batch, or via a
session/device/company cascade), its S3 objects are removed once the transaction commits."""
import logging

from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver

from capture import storage
from capture.models import Screenshot, VideoSegment

log = logging.getLogger(__name__)


def _keys(instance):
    return [k for k in (instance.object_key, getattr(instance, "thumb_key", "")) if k]


@receiver(post_delete, sender=Screenshot, dispatch_uid="capture.delete_screenshot_objects")
@receiver(post_delete, sender=VideoSegment, dispatch_uid="capture.delete_video_objects")
def delete_media_objects(sender, instance, using, **kwargs):
    keys = _keys(instance)
    if keys:
        # robust: an S3 failure is logged, never raised after the commit; sweep_orphans catches leftovers.
        transaction.on_commit(lambda: storage.delete_keys(keys), using=using, robust=True)
