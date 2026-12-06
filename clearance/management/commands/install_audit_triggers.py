from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from clearance.models import ImmutableAuditLog


class Command(BaseCommand):
    help = "Make MySQL/MariaDB itself reject UPDATE and DELETE on the audit table."

    def handle(self, *args, **options):
        if connection.vendor != "mysql":
            raise CommandError("These triggers are for MySQL/MariaDB only.")
        table = ImmutableAuditLog._meta.db_table
        with connection.cursor() as cursor:
            for verb in ("UPDATE", "DELETE"):
                name = f"ascms_audit_no_{verb.lower()}"
                cursor.execute(f"DROP TRIGGER IF EXISTS {name}")
                cursor.execute(
                    f"CREATE TRIGGER {name} BEFORE {verb} ON {table} FOR EACH ROW "
                    "SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'ASCMS audit log is append-only'"
                )
        self.stdout.write(self.style.SUCCESS("Audit triggers installed."))
