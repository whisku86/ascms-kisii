"""ASCMS database schema."""
import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import AbstractUser, UserManager
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class Role(models.TextChoices):
    STUDENT = "STUDENT", "Student"
    STAFF = "STAFF", "Departmental staff"
    MANAGEMENT = "MANAGEMENT", "Registrar / Management"
    ICT_ADMIN = "ICT_ADMIN", "ICT administrator"


class Unit(models.TextChoices):
    LIBRARY = "LIBRARY", "Library"
    FINANCE = "FINANCE", "Finance Office"
    HOSTELS = "HOSTELS", "Halls of Residence"
    LABS = "LABS", "Science & Computer Laboratories"
    ACADEMIC = "ACADEMIC", "Academic Department"
    EXAMS = "EXAMS", "Examinations Office"


UNIT_COUNT = len(Unit.values)


class ASCMSUserManager(UserManager):
    def create_superuser(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault("role", Role.ICT_ADMIN)
        extra_fields.setdefault("reg_or_staff_id", username)
        return super().create_superuser(username, email, password, **extra_fields)


class User(AbstractUser):
    email = models.EmailField("university email", unique=True)
    role = models.CharField(max_length=12, choices=Role.choices, default=Role.STUDENT)
    assigned_unit = models.CharField(max_length=10, choices=Unit.choices, blank=True)
    reg_or_staff_id = models.CharField("Reg. No. / Staff ID", max_length=30, unique=True)
    programme = models.CharField(max_length=120, blank=True)
    department = models.CharField(max_length=120, blank=True)
    phone_number = models.CharField(max_length=20, blank=True)
    notify_email = models.BooleanField(default=True)
    notify_sms = models.BooleanField(default=True)

    # Two-factor authentication (TOTP)
    totp_secret = models.CharField(max_length=64, blank=True, editable=False)
    totp_confirmed = models.BooleanField(default=False)
    totp_last_step = models.BigIntegerField(default=0, editable=False)
    totp_failed_attempts = models.PositiveSmallIntegerField(default=0, editable=False)
    totp_locked_until = models.DateTimeField(null=True, blank=True, editable=False)

    objects = ASCMSUserManager()
    REQUIRED_FIELDS = ["email"]

    def __str__(self):
        return f"{self.get_full_name() or self.username} ({self.reg_or_staff_id})"

    def clean(self):
        super().clean()
        if self.role == Role.STAFF and not self.assigned_unit:
            raise ValidationError({"assigned_unit": "Departmental staff need an assigned unit."})
        if self.role != Role.STAFF and self.assigned_unit:
            raise ValidationError({"assigned_unit": "Only departmental staff have an assigned unit."})

    @property
    def display_name(self):
        return self.get_full_name() or self.username

    @property
    def masked_phone(self):
        digits = self.phone_number.replace(" ", "")
        return f"{digits[:4]} ••• •• {digits[-4:]}" if len(digits) >= 8 else "Not provided"


class ReferenceSequence(models.Model):
    """Row-locked counter used to number applications without collisions."""

    key = models.CharField(max_length=30, primary_key=True)
    last_value = models.PositiveIntegerField(default=0)

    def __str__(self):
        return f"{self.key}: {self.last_value}"


class ClearanceType(models.TextChoices):
    GRADUATION = "GRADUATION", "Graduation"
    TRANSFER = "TRANSFER", "Transfer"
    DEFERRAL = "DEFERRAL", "Deferral"


class ClearanceApplication(models.Model):
    application_ref = models.CharField(max_length=20, unique=True)
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="applications")
    clearance_type = models.CharField(max_length=12, choices=ClearanceType.choices, default=ClearanceType.GRADUATION)
    academic_year = models.CharField(max_length=9)
    submitted_at = models.DateTimeField(default=timezone.now, db_index=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    certificate_id = models.CharField(max_length=24, unique=True, null=True, blank=True, editable=False)
    certificate_issued_at = models.DateTimeField(null=True, blank=True, editable=False)
    certificate_revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-submitted_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["student", "clearance_type", "academic_year"], name="one_application_per_type_per_year"
            )
        ]

    def __str__(self):
        return self.application_ref

    @property
    def cleared_count(self):
        # Uses the prefetch cache when available, so lists do not run N+1 queries.
        return len({u.unit for u in self.units.all() if u.status == UnitClearance.Status.CLEARED})

    @property
    def is_fully_cleared(self):
        return self.cleared_count == UNIT_COUNT

    @property
    def hold_count(self):
        return sum(1 for u in self.units.all() if u.status == UnitClearance.Status.HOLD)

    @property
    def progress_percent(self):
        return round(self.cleared_count * 100 / UNIT_COUNT)

    @property
    def sla_deadline(self):
        return self.submitted_at + timedelta(hours=settings.CLEARANCE_SLA_HOURS)

    @property
    def certificate_is_valid(self):
        return bool(self.certificate_id) and not self.certificate_revoked_at and self.is_fully_cleared

    @property
    def turnaround_display(self):
        if not self.completed_at:
            return ""
        minutes = int((self.completed_at - self.submitted_at).total_seconds() // 60)
        return f"{minutes // 60}h {minutes % 60:02d}m"


class UnitClearance(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        HOLD = "HOLD", "Hold flagged"
        CLEARED = "CLEARED", "Cleared"

    class Source(models.TextChoices):
        ERP_LIVE = "ERP_LIVE", "Finance ERP · Live connection"
        LIBRARY_SYSTEM = "LIBRARY_SYSTEM", "Library system"
        CSV_BATCH = "CSV_BATCH", "CSV batch sync"
        UNIT_REGISTER = "UNIT_REGISTER", "Unit-managed register"

    application = models.ForeignKey(ClearanceApplication, on_delete=models.CASCADE, related_name="units")
    unit = models.CharField(max_length=10, choices=Unit.choices)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING)

    hold_reference = models.CharField(max_length=30, blank=True)
    hold_category = models.CharField(max_length=60, blank=True)
    hold_reason = models.TextField(blank=True, help_text="Shown to the student.")
    resolution_instructions = models.TextField(blank=True)
    internal_note = models.TextField(blank=True, help_text="Never shown to the student.")
    amount_due = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    flagged_at = models.DateTimeField(null=True, blank=True)

    verification_source = models.CharField(max_length=20, choices=Source.choices, default=Source.UNIT_REGISTER)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="reviews"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    version = models.PositiveIntegerField(default=1, help_text="Rejects sign-off on stale data.")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["application", "unit"], name="one_row_per_unit")]
        indexes = [models.Index(fields=["unit", "status"])]

    def __str__(self):
        return f"{self.application} · {self.get_unit_display()} · {self.get_status_display()}"

    @property
    def sort_order(self):
        return Unit.values.index(self.unit)

    @property
    def has_balance(self):
        return self.amount_due is not None and self.amount_due > 0

    @property
    def is_over_sla(self):
        return self.status == self.Status.PENDING and timezone.now() > self.application.sla_deadline

    @property
    def waiting_display(self):
        end = self.reviewed_at if self.status == self.Status.CLEARED and self.reviewed_at else timezone.now()
        minutes = max(0, int((end - self.application.submitted_at).total_seconds() // 60))
        if minutes < 60:
            return f"{minutes}m"
        if minutes < 48 * 60:
            return f"{minutes // 60}h {minutes % 60:02d}m"
        return f"{minutes // 1440}d"

    @property
    def summary(self):
        if self.status == self.Status.HOLD:
            return self.hold_reason
        if self.status == self.Status.PENDING:
            return "Awaiting unit review"
        return {
            Unit.LIBRARY: "No outstanding loans or fines",
            Unit.FINANCE: "Fee account verified",
            Unit.HOSTELS: "Room and key return verified",
            Unit.LABS: "Equipment return verified",
            Unit.ACADEMIC: "Programme requirements verified",
            Unit.EXAMS: "Final academic record verified",
        }[self.unit]


class PaymentSubmission(models.Model):
    """A reference the student submits when a hold looks wrong or already paid."""

    unit_clearance = models.ForeignKey(UnitClearance, on_delete=models.CASCADE, related_name="submissions")
    reference = models.CharField(max_length=40)
    note = models.CharField(max_length=300, blank=True)
    submitted_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-submitted_at"]
        constraints = [
            models.UniqueConstraint(fields=["unit_clearance", "reference"], name="unique_reference_per_hold")
        ]

    def __str__(self):
        return self.reference


class Notification(models.Model):
    class Channel(models.TextChoices):
        EMAIL = "EMAIL", "Email"
        SMS = "SMS", "SMS"

    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    channel = models.CharField(max_length=5, choices=Channel.choices)
    message = models.CharField(max_length=400)
    created_at = models.DateTimeField(default=timezone.now)
    delivered = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.channel} to {self.recipient_id}"


class CSVBatch(models.Model):
    class State(models.TextChoices):
        PREVIEW = "PREVIEW", "Awaiting confirmation"
        APPLIED = "APPLIED", "Imported"

    unit = models.CharField(max_length=10, choices=Unit.choices)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    filename = models.CharField(max_length=120)
    sha256 = models.CharField(max_length=64, db_index=True)
    state = models.CharField(max_length=7, choices=State.choices, default=State.PREVIEW)
    rows = models.JSONField(default=list)
    errors = models.JSONField(default=list)
    rows_received = models.PositiveIntegerField(default=0)
    rows_applied = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(default=timezone.now)
    applied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.unit} {self.filename}"

    @property
    def quarantined(self):
        return len(self.errors)


class AuditLogImmutableError(PermissionError):
    pass


class AppendOnlyQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise AuditLogImmutableError("Audit records cannot be updated.")

    def delete(self):
        raise AuditLogImmutableError("Audit records cannot be deleted.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise AuditLogImmutableError("Audit records cannot be updated.")

    def bulk_create(self, objs, *args, **kwargs):
        if kwargs.get("update_conflicts"):
            raise AuditLogImmutableError("Audit records cannot be overwritten.")
        return super().bulk_create(objs, *args, **kwargs)


class ImmutableAuditLog(models.Model):
    """Append-only. The ORM refuses changes; `install_audit_triggers` makes MySQL refuse them too."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    application = models.ForeignKey(
        ClearanceApplication, null=True, blank=True, on_delete=models.PROTECT, related_name="audit_entries"
    )
    unit = models.CharField(max_length=10, choices=Unit.choices, blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="audit_actions"
    )
    action = models.CharField(max_length=160)
    source_check = models.CharField(max_length=200, blank=True)
    timestamp = models.DateTimeField(default=timezone.now, editable=False, db_index=True)

    objects = AppendOnlyQuerySet.as_manager()

    class Meta:
        ordering = ["-timestamp"]
        base_manager_name = "objects"
        verbose_name = "audit log entry"
        verbose_name_plural = "audit log"

    def __str__(self):
        return f"{self.timestamp:%Y-%m-%d %H:%M} {self.action}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise AuditLogImmutableError("Audit records cannot be updated.")
        kwargs["force_insert"] = True  # an existing UUID raises instead of overwriting
        kwargs.pop("force_update", None)
        kwargs.pop("update_fields", None)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise AuditLogImmutableError("Audit records cannot be deleted.")
