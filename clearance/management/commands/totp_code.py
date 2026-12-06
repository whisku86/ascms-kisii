"""Development helper: print the current 2FA code for a seeded staff account."""
import pyotp
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from clearance.models import User


class Command(BaseCommand):
    help = "Show the current authenticator code for a staff ID (DEBUG only)."

    def add_arguments(self, parser):
        parser.add_argument("staff_id")

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("Only available with DJANGO_DEBUG=True.")
        user = User.objects.filter(reg_or_staff_id__iexact=options["staff_id"]).first()
        if not user or not user.totp_secret:
            raise CommandError("No enrolled account with that ID.")
        self.stdout.write(pyotp.TOTP(user.totp_secret).now())
