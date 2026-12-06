from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from clearance.signing import create_signer


class Command(BaseCommand):
    help = "Create a self-signed certificate-signing key (for development and pilots)."

    def handle(self, *args, **options):
        if settings.SIGNING_KEY_PATH.exists():
            raise CommandError(f"{settings.SIGNING_KEY_PATH} already exists; not overwriting it.")
        create_signer(settings.SIGNING_KEY_PATH, settings.SIGNING_CERT_PATH, settings.SIGNING_KEY_PASSWORD)
        self.stdout.write(self.style.SUCCESS(f"Key written to {settings.SIGNING_KEY_PATH}"))
