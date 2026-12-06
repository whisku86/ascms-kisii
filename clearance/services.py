"""Every state change goes through here so it is locked, audited and notified."""
import csv
import hashlib
import io
import secrets
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import (
    UNIT_COUNT, ClearanceApplication, CSVBatch, ImmutableAuditLog, PaymentSubmission,
    ReferenceSequence, Role, Unit, UnitClearance,
)
from .notifications import notify

Status = UnitClearance.Status
Source = UnitClearance.Source

CERT_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # no 0/O or 1/I confusion
CSV_UNITS = (Unit.FINANCE, Unit.LIBRARY)
CSV_COLUMNS = ["reg_no", "amount_due", "reason", "reference"]
CSV_MAX_ROWS = 5000
MAX_AMOUNT = Decimal("99999999.99")


class ClearanceError(Exception):
    """A rule was broken; the message is safe to show to the user."""


def audit(application, actor, action, unit="", source_check=""):
    return ImmutableAuditLog.objects.create(
        application=application, actor=actor, unit=unit, action=action[:160], source_check=source_check[:200]
    )


def default_source(unit):
    return {Unit.FINANCE: Source.ERP_LIVE, Unit.LIBRARY: Source.LIBRARY_SYSTEM}.get(unit, Source.UNIT_REGISTER)


def _next_application_ref(year):
    key = f"application-{year}"
    ReferenceSequence.objects.get_or_create(key=key)
    row = ReferenceSequence.objects.select_for_update().get(key=key)
    row.last_value += 1
    row.save(update_fields=["last_value"])
    return f"CL-{year}-{row.last_value:04d}"


def create_application(student, clearance_type, academic_year):
    if student.role != Role.STUDENT:
        raise ClearanceError("Only students can apply for clearance.")
    try:
        with transaction.atomic():
            now = timezone.now()
            application = ClearanceApplication.objects.create(
                application_ref=_next_application_ref(timezone.localtime(now).year),
                student=student, clearance_type=clearance_type,
                academic_year=academic_year, submitted_at=now,
            )
            UnitClearance.objects.bulk_create(
                [UnitClearance(application=application, unit=u, verification_source=default_source(u))
                 for u in Unit.values]
            )
            audit(application, student, "Clearance request submitted to all six units")
            notify(student, f"Your clearance request {application.application_ref} was sent to all six units.")
    except IntegrityError as exc:
        raise ClearanceError("You already have an application of this type for this academic year.") from exc
    return application


def check_unit_access(actor, row):
    if actor.role != Role.STAFF or actor.assigned_unit != row.unit:
        raise ClearanceError("You can only act on records for your assigned unit.")


def _issue_certificate_if_complete(application):
    cleared = application.units.filter(status=Status.CLEARED).count()
    if cleared != UNIT_COUNT or application.certificate_id:
        return
    now = timezone.now()
    year = timezone.localtime(now).year
    while True:
        suffix = "".join(secrets.choice(CERT_ALPHABET) for _ in range(5))
        certificate_id = f"{settings.CERTIFICATE_PREFIX}-{year}-{suffix}"
        if not ClearanceApplication.objects.filter(certificate_id=certificate_id).exists():
            break
    application.completed_at = now
    application.certificate_issued_at = now
    application.certificate_id = certificate_id
    application.save(update_fields=["completed_at", "certificate_issued_at", "certificate_id"])
    audit(application, None, f"Certificate {certificate_id} issued after 6 of 6 approvals")
    notify(application.student, f"You are fully cleared. Certificate {certificate_id} is ready to download.")


def record_decision(*, actor, row_id, decision, expected_version, hold_data=None, send_update=True):
    """Clear a student or flag a hold. The caller must verify the 2FA code first."""
    with transaction.atomic():
        # Lock the application first so two units finishing together cannot both miss 6/6.
        app_id = UnitClearance.objects.values_list("application_id", flat=True).get(pk=row_id)
        application = ClearanceApplication.objects.select_for_update().get(pk=app_id)
        row = UnitClearance.objects.select_for_update().get(pk=row_id)
        check_unit_access(actor, row)

        if row.version != expected_version:
            raise ClearanceError("This record changed while you were reviewing it. Review it again.")
        if row.status == Status.CLEARED:
            raise ClearanceError("This record is already signed off and cannot be changed.")

        previous = row.get_status_display()
        now = timezone.now()
        if decision == "clear":
            if row.has_balance:
                raise ClearanceError(
                    f"A verified balance of KES {row.amount_due:,.2f} must be settled before sign-off."
                )
            row.status = Status.CLEARED
            action = f"Signed off with 2FA ({previous} to Cleared)"
            message = f"{row.get_unit_display()} has cleared you ({application.application_ref})."
        elif decision == "hold":
            data = hold_data or {}
            amount = data.get("amount_due")
            if row.unit in CSV_UNITS and row.has_balance and amount is not None and amount < row.amount_due:
                raise ClearanceError("A verified balance can only be lowered by a source sync (CSV upload).")
            row.status = Status.HOLD
            row.hold_category = data["hold_category"]
            row.hold_reason = data["hold_reason"]
            row.resolution_instructions = data["resolution_instructions"]
            row.internal_note = data.get("internal_note", "")
            if data.get("amount_due") is not None:
                row.amount_due = data["amount_due"]
            row.flagged_at = now
            if not row.hold_reference:
                prefix = {"FINANCE": "FIN", "LIBRARY": "LIB", "HOSTELS": "HST",
                          "LABS": "LAB", "ACADEMIC": "ACD", "EXAMS": "EXM"}[row.unit]
                row.hold_reference = f"{prefix}-{timezone.localtime(now).year}-{row.pk:05d}"
            action = f"Hold flagged with 2FA ({previous} to Hold): {row.hold_category}"
            message = (f"{row.get_unit_display()} flagged a hold ({row.hold_reference}). "
                       "Sign in to ASCMS to see the next steps.")
        else:
            raise ClearanceError("Choose to clear the student or flag a hold.")

        row.reviewed_by = actor
        row.reviewed_at = now
        row.version += 1
        row.save()
        audit(application, actor, action, row.unit,
              f"{row.get_verification_source_display()}; record version {expected_version}")
        if send_update:
            notify(application.student, message)
        _issue_certificate_if_complete(application)
    return row


def submit_payment_reference(*, student, row, reference, note=""):
    if row.application.student_id != student.pk or row.status != Status.HOLD:
        raise ClearanceError("There is no active hold to respond to.")
    try:
        with transaction.atomic():
            submission = PaymentSubmission.objects.create(unit_clearance=row, reference=reference, note=note)
            audit(row.application, student, f"Student submitted reference {reference} for review", row.unit)
    except IntegrityError as exc:
        raise ClearanceError("You have already submitted that reference.") from exc
    return submission


# --------------------------------------------------------------------------- CSV fallback

def _validate_rows(unit, raw_rows):
    """Split parsed rows into (valid, errors). Run at preview and again at import."""
    seen = {}
    for item in raw_rows:
        key = item["reg_no"].upper()
        seen[key] = seen.get(key, 0) + 1

    reg_nos = [r["reg_no"].upper() for r in raw_rows]
    open_rows = {}
    queryset = (UnitClearance.objects
                .filter(unit=unit, application__student__reg_or_staff_id__in=reg_nos)
                .select_related("application__student")
                .order_by("application__submitted_at"))
    for row in queryset:  # the newest application wins
        open_rows[row.application.student.reg_or_staff_id.upper()] = row

    valid, errors = [], []
    for item in raw_rows:
        key, problem = item["reg_no"].upper(), ""
        try:
            amount = Decimal(item["amount_due"].replace(",", ""))
            if not amount.is_finite() or amount < 0 or amount > MAX_AMOUNT:
                raise InvalidOperation
            amount = amount.quantize(Decimal("0.01"))
        except InvalidOperation:
            amount, problem = None, "Amount must be a number of 0 or more"
        row = open_rows.get(key)
        if not problem:
            if not key:
                problem = "Missing registration number"
            elif seen[key] > 1:
                problem = "Duplicate source record"
            elif row is None:
                problem = "Unknown student or no clearance application"
            elif row.status == Status.CLEARED and amount > 0:
                problem = "Conflicts with an existing sign-off"
            elif amount > 0 and not item["reason"]:
                problem = "A reason is required when an amount is owed"
        if problem:
            errors.append({"line": item["line"], "reg_no": item["reg_no"], "problem": problem})
        else:
            valid.append({**item, "amount_due": str(amount), "row_id": row.pk})
    return valid, errors


def preview_csv(actor, uploaded_file):
    unit = actor.assigned_unit
    if actor.role != Role.STAFF or unit not in CSV_UNITS:
        raise ClearanceError("CSV sync is available to Finance and Library staff only.")
    content = uploaded_file.read()
    digest = hashlib.sha256(content).hexdigest()
    if CSVBatch.objects.filter(unit=unit, sha256=digest, state=CSVBatch.State.APPLIED).exists():
        raise ClearanceError("This exact file has already been imported.")
    try:
        reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig")))
        headers = [(h or "").strip().lower() for h in (reader.fieldnames or [])]
        if not set(CSV_COLUMNS) <= set(headers):
            raise ClearanceError("The file needs these columns: " + ", ".join(CSV_COLUMNS))
        reader.fieldnames = headers
        raw = []
        for record in reader:
            if len(raw) >= CSV_MAX_ROWS:
                raise ClearanceError(f"A batch can hold at most {CSV_MAX_ROWS} rows.")
            item = {column: (record.get(column) or "").strip() for column in CSV_COLUMNS}
            item["reg_no"] = item["reg_no"][:30]
            item["reason"] = item["reason"][:300]
            item["reference"] = item["reference"][:30]
            item["line"] = reader.line_num
            raw.append(item)
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ClearanceError("Upload a UTF-8 encoded CSV file.") from exc
    if not raw:
        raise ClearanceError("The file has no data rows.")

    valid, errors = _validate_rows(unit, raw)
    return CSVBatch.objects.create(
        unit=unit, uploaded_by=actor, filename=uploaded_file.name[:120], sha256=digest,
        rows=raw, errors=errors, rows_received=len(raw),
    )


def apply_csv_batch(actor, batch_id):
    """Import valid rows. Holds are set or lifted; nothing is ever auto-cleared."""
    with transaction.atomic():
        batch = CSVBatch.objects.select_for_update().get(pk=batch_id)
        if actor.role != Role.STAFF or actor.assigned_unit != batch.unit or batch.unit not in CSV_UNITS:
            raise ClearanceError("You cannot import this batch.")
        if batch.state != CSVBatch.State.PREVIEW:
            raise ClearanceError("This batch was already imported.")
        if CSVBatch.objects.filter(unit=batch.unit, sha256=batch.sha256, state=CSVBatch.State.APPLIED).exists():
            raise ClearanceError("This exact file has already been imported.")

        valid, errors = _validate_rows(batch.unit, batch.rows)
        now = timezone.now()
        applied = 0
        for item in valid:
            row = (UnitClearance.objects.select_for_update()
                   .select_related("application__student").get(pk=item["row_id"]))
            amount = Decimal(item["amount_due"])
            if row.status == Status.CLEARED:
                if amount > 0:
                    errors.append({"line": item["line"], "reg_no": item["reg_no"],
                                   "problem": "Signed off while the batch was awaiting import"})
                continue  # preserve existing sign-offs
            previous = row.status
            row.amount_due = amount
            row.verification_source = Source.CSV_BATCH
            row.last_synced_at = now
            if amount > 0:
                row.status = Status.HOLD
                row.hold_category = "Outstanding balance"
                row.hold_reason = f"{item['reason']} (KES {amount:,.2f})"
                row.hold_reference = item["reference"] or row.hold_reference or f"CSV-{batch.pk}-{row.pk}"
                row.resolution_instructions = "Settle the balance, then submit your payment reference."
                row.flagged_at = row.flagged_at or now
            elif previous == Status.HOLD:
                row.status = Status.PENDING  # still needs an officer's 2FA sign-off
            row.version += 1
            row.save()
            applied += 1
            audit(row.application, actor,
                  f"CSV sync: balance KES {amount:,.2f}, status {previous} to {row.status}",
                  row.unit, f"CSV batch {batch.pk}, line {item['line']}, sha256 {batch.sha256[:12]}")
            if previous != row.status:
                notify(row.application.student,
                       f"{row.get_unit_display()} updated your clearance status. Sign in to ASCMS for details.")

        batch.state = CSVBatch.State.APPLIED
        batch.applied_at = now
        batch.errors = errors
        batch.rows_applied = applied
        batch.save()
    return batch
