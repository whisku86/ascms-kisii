"""Queries behind the management overview and exports."""
from django.conf import settings
from django.db.models import Count, Q, Sum

from .models import (
    UNIT_COUNT, ClearanceApplication, ClearanceType, CSVBatch, Unit, UnitClearance,
)

Status = UnitClearance.Status


def safe_cell(value):
    """Stop spreadsheet programs treating exported text as a formula."""
    text = str(value)
    return f"'{text}" if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


def verified_graduates(academic_year):
    return (ClearanceApplication.objects
            .filter(clearance_type=ClearanceType.GRADUATION, academic_year=academic_year,
                    certificate_id__isnull=False, certificate_revoked_at__isnull=True)
            .annotate(approved=Count("units", filter=Q(units__status=Status.CLEARED)))
            .filter(approved=UNIT_COUNT)
            .select_related("student")
            .order_by("student__reg_or_staff_id"))


def executive_summary(academic_year):
    applications = list(
        ClearanceApplication.objects.filter(academic_year=academic_year)
        .select_related("student").prefetch_related("units")
    )
    total = len(applications)
    completed = [a for a in applications if a.is_fully_cleared and a.completed_at]
    hours = [(a.completed_at - a.submitted_at).total_seconds() / 3600 for a in completed]

    imports = CSVBatch.objects.filter(state=CSVBatch.State.APPLIED).aggregate(
        received=Sum("rows_received"), applied=Sum("rows_applied"))
    quarantined = sum(b.quarantined for b in CSVBatch.objects.filter(state=CSVBatch.State.APPLIED))
    received = imports["received"] or 0
    discrepancy = round(quarantined * 100 / received, 1) if received else None

    outstanding = {u: {"pending": 0, "hold": 0} for u in Unit.values}
    departments = {}
    over_sla, students_with_holds = set(), set()
    for app in applications:
        name = app.student.department or "Unassigned"
        dept = departments.setdefault(name, {"name": name, "students": 0, "done": 0, "waiting": {}})
        dept["students"] += 1
        dept["done"] += app.is_fully_cleared
        for row in app.units.all():
            if row.status == Status.CLEARED:
                continue
            row.application = app  # avoid a query per row
            outstanding[row.unit]["hold" if row.status == Status.HOLD else "pending"] += 1
            dept["waiting"][row.unit] = dept["waiting"].get(row.unit, 0) + 1
            if row.status == Status.HOLD:
                students_with_holds.add(app.pk)
            if row.is_over_sla:
                over_sla.add(app.pk)

    peak = max([v["pending"] + v["hold"] for v in outstanding.values()] + [1])
    bottlenecks = sorted(
        [{"label": Unit(u).label, "pending": v["pending"], "hold": v["hold"],
          "total": v["pending"] + v["hold"], "width": round((v["pending"] + v["hold"]) * 100 / peak)}
         for u, v in outstanding.items()],
        key=lambda item: -item["total"],
    )
    for dept in departments.values():
        dept["percent"] = round(dept["done"] * 100 / dept["students"], 1)
        worst = max(dept["waiting"], key=dept["waiting"].get, default=None)
        dept["bottleneck"] = f"{Unit(worst).label} · {dept['waiting'][worst]} waiting" if worst else "None"

    average = round(sum(hours) / len(hours), 1) if hours else None
    within = round(sum(h <= settings.CLEARANCE_SLA_HOURS for h in hours) * 100 / len(hours)) if hours else None
    return {
        "total": total,
        "completed": len(completed),
        "awaiting": total - len(completed),
        "completion_percent": round(len(completed) * 100 / total, 1) if total else 0,
        "average_hours": average,
        "average_ok": average is not None and average < settings.CLEARANCE_SLA_HOURS,
        "within_sla_percent": within,
        "discrepancy": discrepancy,
        "discrepancy_ok": discrepancy is not None and discrepancy < settings.DISCREPANCY_TARGET_PERCENT,
        "quarantined": quarantined,
        "rows_received": received,
        "sla_hours": settings.CLEARANCE_SLA_HOURS,
        "discrepancy_target": settings.DISCREPANCY_TARGET_PERCENT,
        "bottlenecks": bottlenecks,
        "departments": sorted(departments.values(), key=lambda d: d["name"]),
        "over_sla": len(over_sla),
        "students_with_holds": len(students_with_holds),
    }
