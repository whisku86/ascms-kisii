"""Populate fictional Kisii University sample data for demonstrations and testing."""
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from clearance import services, totp
from clearance.models import (
    ClearanceApplication, ClearanceType, CSVBatch, ImmutableAuditLog, Role, Unit, UnitClearance, User,
)

Status = UnitClearance.Status
DOMAIN = "kisiiuniversity.ac.ke"

# (staff id, first, last, unit)
STAFF = [
    ("KSU/STF/001", "Mary", "Kwamboka", Unit.LIBRARY),
    ("KSU/STF/002", "Peter", "Ombati", Unit.FINANCE),
    ("KSU/STF/003", "Jane", "Moraa", Unit.HOSTELS),
    ("KSU/STF/004", "David", "Kiprono", Unit.LABS),
    ("KSU/STF/005", "Helen", "Nyaboke", Unit.ACADEMIC),
    ("KSU/STF/006", "Joseph", "Mogaka", Unit.EXAMS),
]

ALL = list(Unit.values)


def without(*units):
    return [u for u in ALL if u not in units]


# (reg no, first, last, programme, department, hours since submission, cleared units, holds)
STUDENTS = [
    ("IN16/00019/23", "Brian", "Nyakundi", "BSc Computer Science", "Computing Sciences", 8,
     without(Unit.FINANCE, Unit.EXAMS), {Unit.FINANCE: ("Outstanding fees", "Outstanding tuition balance of KES 4,500 for 2025/26.", Decimal("4500"))}),
    ("IN16/00021/23", "Faith", "Kerubo", "BSc Computer Science", "Computing Sciences", 30, ALL, {}),
    ("IN16/00024/23", "Daniel", "Mutua", "BSc Software Engineering", "Computing Sciences", 26, [Unit.LIBRARY, Unit.HOSTELS], {}),
    ("IN16/00031/23", "Leila", "Hassan", "BSc Information Technology", "Computing Sciences", 25, [Unit.LABS], {}),
    ("BC12/00102/23", "Mercy", "Achieng", "Bachelor of Commerce", "Business Studies", 5, [Unit.LIBRARY],
     {Unit.HOSTELS: ("Unreturned item", "Room 14 key has not been returned.", None)}),
    ("BC12/00117/23", "Kevin", "Ochieng", "Bachelor of Commerce", "Business Studies", 20, ALL, {}),
    ("HS14/00045/23", "Sharon", "Chebet", "BSc Nursing", "Health Sciences", 3, [],
     {Unit.LIBRARY: ("Unreturned item", "One library book is overdue.", Decimal("600"))}),
    ("HS14/00052/23", "Isaac", "Kamau", "BSc Public Health", "Health Sciences", 14, ALL, {}),
    ("ED11/00208/23", "Naomi", "Wanjiru", "Bachelor of Education (Arts)", "Education", 1, [], {}),
    ("ED11/00233/23", "Samuel", "Onyango", "Bachelor of Education (Science)", "Education", 11,
     without(Unit.ACADEMIC), {Unit.ACADEMIC: ("Pending project or requirement", "Teaching practice report not yet submitted.", None)}),
]


class Command(BaseCommand):
    help = "Seed sample students, six unit approvers, a registrar, an ICT admin and clearance records."

    def add_arguments(self, parser):
        parser.add_argument("--password", default="KsuDemo#2026")
        parser.add_argument("--force", action="store_true", help="Allow seeding when DEBUG is off.")

    def handle(self, *args, **options):
        if not (settings.DEBUG or options["force"]):
            raise CommandError("Refusing to create demo accounts with DEBUG off.")
        if ClearanceApplication.objects.exists() or User.objects.filter(reg_or_staff_id="KSU/STF/001").exists():
            raise CommandError("Data already exists. To reseed, drop and recreate the database.")
        with transaction.atomic():
            officers = self._seed(options["password"])
        self._report(options["password"], officers)

    def _user(self, ident, first, last, role, password, **extra):
        user = User(
            username=ident.lower().replace("/", "-"), reg_or_staff_id=ident, first_name=first, last_name=last,
            email=f"{first}.{last}@{DOMAIN}".lower(), role=role, **extra)
        user.set_password(password)
        user.full_clean(exclude=["password"])
        user.save()
        return user

    def _seed(self, password):
        now = timezone.now()
        year = settings.CURRENT_ACADEMIC_YEAR

        officers = {}
        for ident, first, last, unit in STAFF:
            officers[unit] = self._user(
                ident, first, last, Role.STAFF, password, assigned_unit=unit,
                totp_secret=totp.new_secret(), totp_confirmed=True)
        self._user("KSU/MGT/001", "Ruth", "Bosibori", Role.MANAGEMENT, password)
        self._user("KSU/ICT/001", "Eric", "Mokaya", Role.ICT_ADMIN, password, is_staff=True, is_superuser=True)

        for number, (reg, first, last, programme, department, hours, cleared, holds) in enumerate(STUDENTS):
            student = self._user(reg, first, last, Role.STUDENT, password, programme=programme,
                                 department=department, phone_number=f"+254700000{number:03d}")
            submitted = now - timedelta(hours=hours)
            application = services.create_application(student, ClearanceType.GRADUATION, year)
            ClearanceApplication.objects.filter(pk=application.pk).update(submitted_at=submitted)
            application.submitted_at = submitted

            for index, unit in enumerate(ALL):
                row = application.units.get(unit=unit)
                if unit in (Unit.FINANCE, Unit.LIBRARY):
                    row.last_synced_at = now - timedelta(minutes=15)
                    row.amount_due = Decimal("0")
                when = submitted + (now - submitted) * (index + 1) / 8
                if unit in cleared:
                    row.status, row.reviewed_by, row.reviewed_at = Status.CLEARED, officers[unit], when
                    row.save()
                    self._log(application, officers[unit], unit, "Signed off (sample data)", row, when)
                elif unit in holds:
                    category, reason, amount = holds[unit]
                    row.status, row.reviewed_by, row.reviewed_at = Status.HOLD, officers[unit], when
                    row.hold_category, row.hold_reason, row.amount_due = category, reason, amount
                    row.hold_reference = f"{unit[:3]}-2026-{1182 + number}"
                    row.resolution_instructions = (
                        "Pay through the university payment portal using your Reg. No. as the reference."
                        if amount else "Visit the unit or send an evidence reference once resolved.")
                    row.flagged_at = when
                    row.save()
                    self._log(application, officers[unit], unit, f"Hold flagged: {category} (sample data)", row, when)
                else:
                    row.save()

            if len(cleared) == len(ALL):
                services._issue_certificate_if_complete(application)

        # A past import, so the discrepancy-rate card has something to show.
        CSVBatch.objects.create(
            unit=Unit.LIBRARY, uploaded_by=officers[Unit.LIBRARY], filename="sample_library_register.csv",
            sha256="0" * 64, state=CSVBatch.State.APPLIED, rows_received=250, rows_applied=247,
            errors=[{"line": n, "reg_no": "UNKNOWN", "problem": "Unknown student or no clearance application"}
                    for n in (18, 96, 201)],
            applied_at=now - timedelta(hours=4))

        return officers

    def _report(self, password, officers):
        self.stdout.write(self.style.SUCCESS("\nSample data created. Password for every account: " + password))
        self.stdout.write("Students:   IN16/00019/23 (finance hold), IN16/00021/23 (certificate ready)")
        self.stdout.write("Registrar:  KSU/MGT/001      ICT admin: KSU/ICT/001")
        self.stdout.write("\nStaff: add each secret to an authenticator app, "
                          "or run: python manage.py totp_code <staff id>")
        for unit, officer in officers.items():
            self.stdout.write(f"  {officer.reg_or_staff_id}  {Unit(unit).label:<32} secret {officer.totp_secret}")
        certificate = ClearanceApplication.objects.filter(certificate_id__isnull=False).order_by("pk").first()
        self.stdout.write(f"\nCertificate to try on /verify/: {certificate.certificate_id}")

    def _log(self, application, actor, unit, action, row, when):
        ImmutableAuditLog.objects.create(
            application=application, actor=actor, unit=unit, action=action,
            source_check=row.get_verification_source_display(), timestamp=when)
