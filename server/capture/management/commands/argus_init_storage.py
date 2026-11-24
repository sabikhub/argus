from django.core.management.base import BaseCommand

from capture import storage


class Command(BaseCommand):
    help = "Create the Argus media bucket if it does not exist (waits for the S3 service to come up)."

    def handle(self, *args, **options):
        storage.ensure_bucket()
        self.stdout.write(self.style.SUCCESS(f"Bucket ready: {storage.bucket_name()}"))
