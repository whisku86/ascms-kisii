"""Views for the sign-in page, three portals and public certificate verification."""
import csv
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_vary_headers
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from . import services, totp
from .forms import (
    ApplicationForm, CSVUploadForm, DecisionForm, LoginForm, NotificationPreferencesForm,
    PaymentReferenceForm, TOTPForm,
)
from .models import (
    ClearanceApplication, CSVBatch, ImmutableAuditLog, Role, UnitClearance,
)
from .pdf import build_certificate, qr_svg
from .permissions import management_required, staff_required, student_required
from .reports import executive_summary, safe_cell, verified_graduates
from .signing import load_signer, sign_pdf

Status = UnitClearance.Status


def _too_many(key, limit, seconds):
    cache.add(key, 0, seconds)
    return cache.get(key, 0) >= limit


def _count(key):
    try:
        cache.incr(key)
    except ValueError:  # expired between add and incr
        cache.set(key, 1, 600)


def _local_stamp(value):
    return timezone.localtime(value).strftime("%d %b %Y, %H:%M EAT") if value else ""


def _csv_response(filename, header, rows):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    writer = csv.writer(response)
    writer.writerow(header)
    for row in rows:
        writer.writerow([safe_cell(cell) for cell in row])
    return response


# --------------------------------------------------------------------------- sign in

def _home_url(user):
    if user.role == Role.STUDENT:
        return reverse("clearance:student_overview")
    if user.role == Role.STAFF:
        return reverse("clearance:staff_queue" if user.totp_confirmed else "clearance:staff_2fa")
    if user.role == Role.MANAGEMENT:
        return reverse("clearance:management_overview")
    return reverse("admin:index")


@login_required
def home(request):
    return redirect(_home_url(request.user))


@never_cache
def login_view(request):
    if request.user.is_authenticated:
        return redirect(_home_url(request.user))
    form = LoginForm(request.POST or None)
    error = ""
    if request.method == "POST" and form.is_valid():
        identifier = form.cleaned_data["identifier"].strip()
        key = f"login:{request.META.get('REMOTE_ADDR')}:{identifier.lower()}"[:200].replace(" ", "_")
        if _too_many(key, 8, 600):
            error = "Too many attempts. Please wait ten minutes and try again."
        else:
            user = authenticate(request, username=identifier, password=form.cleaned_data["password"])
            if user is None:
                _count(key)
                error = "Those details did not match an active account."
            else:
                cache.delete(key)
                login(request, user)
                request.session.set_expiry(60 * 60 * 24 * 14 if form.cleaned_data["remember"] else 0)
                target = request.POST.get("next", "")
                if target and url_has_allowed_host_and_scheme(
                        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
                    return redirect(target)
                return redirect(_home_url(user))
    return render(request, "clearance/login.html",
                  {"form": form, "error": error, "next": request.GET.get("next", request.POST.get("next", ""))})


@require_POST
def logout_view(request):
    logout(request)
    return redirect("clearance:login")


@login_required
def help_view(request):
    return render(request, "clearance/help.html", {"nav": "help"})


# --------------------------------------------------------------------------- student

def _applications(user):
    return (ClearanceApplication.objects.filter(student=user)
            .prefetch_related("units__reviewed_by").order_by("-submitted_at"))


@student_required
def student_overview(request):
    application = _applications(request.user).first()
    rows = sorted(application.units.all(), key=lambda r: r.sort_order) if application else []
    for row in rows:
        row.application = application
    return render(request, "clearance/student/overview.html", {
        "nav": "overview",
        "application": application,
        "rows": rows,
        "holds": [r for r in rows if r.status == Status.HOLD],
        "academic_year": settings.CURRENT_ACADEMIC_YEAR,
        "latest_notifications": request.user.notifications.all()[:3],
    })


@student_required
def student_apply(request):
    form = ApplicationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            application = services.create_application(
                request.user, form.cleaned_data["clearance_type"], settings.CURRENT_ACADEMIC_YEAR)
        except services.ClearanceError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, f"Request {application.application_ref} submitted to all six units.")
            return redirect("clearance:student_overview")
    return render(request, "clearance/student/apply.html",
                  {"nav": "apply", "form": form, "academic_year": settings.CURRENT_ACADEMIC_YEAR})


@student_required
def student_hold(request, pk):
    row = get_object_or_404(
        UnitClearance.objects.select_related("application", "reviewed_by"),
        pk=pk, application__student=request.user,
    )
    form = PaymentReferenceForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            services.submit_payment_reference(student=request.user, row=row, **form.cleaned_data)
        except services.ClearanceError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Reference received. The unit will review it; your hold stays until then.")
            return redirect("clearance:student_hold", pk=row.pk)
    if row.has_balance:
        steps = [
            ("Pay the outstanding balance", f"Use {request.user.reg_or_staff_id} as your payment reference."),
            ("Wait for verification", "The unit updates your balance from its records."),
            ("Get notified", "You receive an SMS and email when your status changes."),
        ]
    else:
        steps = [
            ("Follow the unit's instructions", row.resolution_instructions or "Contact the unit."),
            ("Send your evidence reference", "Use the form on this page once you have complied."),
            ("Get notified", "You receive an SMS and email after the unit signs off."),
        ]
    return render(request, "clearance/student/hold.html", {
        "nav": "overview", "row": row, "form": form, "steps": steps,
        "trail": ImmutableAuditLog.objects.filter(application=row.application, unit=row.unit)[:15],
        "submissions": row.submissions.all(),
    })


def _certificate_application(user):
    for application in _applications(user):
        if application.certificate_is_valid:
            return application
    return None


@student_required
def student_certificate(request):
    application = _certificate_application(request.user)
    rows = sorted(application.units.all(), key=lambda r: r.sort_order) if application else []
    return render(request, "clearance/student/certificate.html", {
        "nav": "documents", "application": application, "rows": rows,
        "latest": application or _applications(request.user).first(),
    })


@student_required
@never_cache
def student_certificate_download(request):
    application = _certificate_application(request.user)
    if application is None:
        messages.error(request, "Your certificate unlocks when all six units have cleared you.")
        return redirect("clearance:student_certificate")
    student = application.student
    units = [{
        "name": row.get_unit_display(),
        "officer": row.reviewed_by.display_name if row.reviewed_by else "Unit officer",
        "date": _local_stamp(row.reviewed_at),
    } for row in sorted(application.units.all(), key=lambda r: r.sort_order)]
    pdf = build_certificate({
        "student_name": student.display_name,
        "reg_no": student.reg_or_staff_id,
        "programme": student.programme,
        "clearance_type": application.get_clearance_type_display(),
        "academic_year": application.academic_year,
        "application_ref": application.application_ref,
        "certificate_id": application.certificate_id,
        "issued_at": _local_stamp(application.certificate_issued_at),
        "verify_url": f"{settings.SITE_URL}{reverse('clearance:verify')}?id={application.certificate_id}",
        "units": units,
        "specimen": settings.CERTIFICATE_SPECIMEN,
    })
    key, cert = load_signer(settings.SIGNING_KEY_PATH, settings.SIGNING_CERT_PATH,
                            settings.SIGNING_KEY_PASSWORD, allow_create=settings.DEBUG)
    signed = sign_pdf(pdf, key, cert, reason=f"Clearance certificate {application.certificate_id}")
    response = HttpResponse(signed, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{application.certificate_id}.pdf"'
    return response


@student_required
def student_notifications(request):
    form = NotificationPreferencesForm(request.POST or None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Notification preferences saved.")
        return redirect("clearance:student_notifications")
    return render(request, "clearance/student/notifications.html", {
        "nav": "notifications", "form": form, "items": request.user.notifications.all()[:30],
    })


# --------------------------------------------------------------------------- departmental staff

def _unit_rows(user):
    """The only source of records for staff views: always limited to their unit."""
    return UnitClearance.objects.filter(unit=user.assigned_unit).select_related("application__student")


def _filtered_queue(request):
    tab = request.GET.get("tab", "all")
    query = request.GET.get("q", "").strip()[:80]
    sort = request.GET.get("sort", "oldest")
    rows = _unit_rows(request.user)
    if tab == "pending":
        rows = rows.filter(status=Status.PENDING)
    elif tab == "holds":
        rows = rows.filter(status=Status.HOLD)
    else:
        tab = "all"
        rows = rows.exclude(status=Status.CLEARED)
    if query:
        # Searching also reaches signed-off records of this unit.
        rows = _unit_rows(request.user) if tab == "all" else rows
        for word in query.split():
            rows = rows.filter(
                Q(application__student__first_name__icontains=word)
                | Q(application__student__last_name__icontains=word)
                | Q(application__student__reg_or_staff_id__icontains=word)
                | Q(application__application_ref__icontains=word)
            )
    order = "-application__submitted_at" if sort == "newest" else "application__submitted_at"
    return rows.order_by(order, "pk"), tab, query, sort


@staff_required
def staff_queue(request):
    rows, tab, query, sort = _filtered_queue(request)
    unit_rows = _unit_rows(request.user)
    now = timezone.now()
    today = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
    pending = unit_rows.filter(status=Status.PENDING)
    stats = {
        "pending": pending.count(),
        "holds": unit_rows.filter(status=Status.HOLD).count(),
        "cleared_today": unit_rows.filter(status=Status.CLEARED, reviewed_at__gte=today).count(),
        "over_sla": pending.filter(
            application__submitted_at__lt=now - timedelta(hours=settings.CLEARANCE_SLA_HOURS)).count(),
    }
    stats["open"] = stats["pending"] + stats["holds"]
    context = {
        "nav": "queue", "stats": stats, "tab": tab, "q": query, "sort": sort,
        "page": Paginator(rows, 10).get_page(request.GET.get("page")),
        "unit_label": request.user.get_assigned_unit_display(),
        "shows_balance": request.user.assigned_unit in services.CSV_UNITS,
        "last_sync": unit_rows.filter(last_synced_at__isnull=False).order_by("-last_synced_at").first(),
    }
    partial = (request.headers.get("HX-Request")
               and not request.headers.get("HX-History-Restore-Request"))
    template = "partials/queue_results.html" if partial else "clearance/staff/queue.html"
    response = render(request, template, context)
    patch_vary_headers(response, ["HX-Request"])
    return response


@staff_required
def staff_export(request):
    rows, *_ = _filtered_queue(request)
    services.audit(None, request.user, "Exported unit queue", request.user.assigned_unit)
    return _csv_response(
        f"{request.user.assigned_unit.lower()}-queue.csv",
        ["Application", "Reg No", "Student", "Programme", "Status", "Amount due", "Submitted"],
        [[r.application.application_ref, r.application.student.reg_or_staff_id,
          r.application.student.display_name, r.application.student.programme, r.get_status_display(),
          "" if r.amount_due is None else r.amount_due, _local_stamp(r.application.submitted_at)]
         for r in rows],
    )


@staff_required
@never_cache
def staff_review(request, pk):
    row = get_object_or_404(_unit_rows(request.user), pk=pk)  # other units get a 404
    form = DecisionForm(request.POST or None, row=row,
                        initial={"version": row.version, "send_update": True,
                                 "decision": "hold" if row.has_balance else "clear"})
    if request.method == "POST":
        if not request.user.totp_confirmed:
            messages.error(request, "Set up two-factor authentication before signing off.")
            return redirect("clearance:staff_2fa")
        if form.is_valid():
            data = form.cleaned_data
            ok, error = totp.verify_code(request.user, data["totp_code"])
            if not ok:
                form.add_error("totp_code", error)
            else:
                try:
                    services.record_decision(
                        actor=request.user, row_id=row.pk, decision=data["decision"],
                        expected_version=data["version"], hold_data=data, send_update=data["send_update"])
                except services.ClearanceError as exc:
                    messages.error(request, str(exc))
                    return redirect("clearance:staff_review", pk=row.pk)
                done = "cleared" if data["decision"] == "clear" else "flagged with a hold"
                messages.success(request, f"{row.application.student.display_name} was {done}. Signed and logged.")
                return redirect("clearance:staff_queue")
    return render(request, "clearance/staff/review.html", {
        "nav": "queue", "row": row, "form": form,
        "submissions": row.submissions.all(),
        "trail": ImmutableAuditLog.objects.filter(application=row.application, unit=row.unit)[:10],
    })


@staff_required
@never_cache
def staff_2fa(request):
    user = request.user
    if user.totp_confirmed:
        return render(request, "clearance/staff/two_factor.html", {"nav": "2fa", "enrolled": True})
    if not user.totp_secret:
        user.totp_secret = totp.new_secret()
        user.save(update_fields=["totp_secret"])
    form = TOTPForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        ok, error = totp.verify_code(user, form.cleaned_data["totp_code"])
        if ok:
            user.totp_confirmed = True
            user.save(update_fields=["totp_confirmed"])
            services.audit(None, user, "Enrolled two-factor authentication", user.assigned_unit)
            messages.success(request, "Two-factor authentication is on.")
            return redirect("clearance:staff_queue")
        form.add_error("totp_code", error)
    return render(request, "clearance/staff/two_factor.html", {
        "nav": "2fa", "enrolled": False, "form": form, "secret": user.totp_secret,
        "qr": qr_svg(totp.provisioning_uri(user)),
    })


@staff_required
def staff_activity(request):
    entries = (ImmutableAuditLog.objects.filter(unit=request.user.assigned_unit)
               .select_related("application", "actor"))
    return render(request, "clearance/staff/activity.html",
                  {"nav": "activity", "page": Paginator(entries, 25).get_page(request.GET.get("page"))})


@staff_required
def staff_csv_sync(request):
    if request.user.assigned_unit not in services.CSV_UNITS:
        return render(request, "clearance/staff/csv_sync.html", {"nav": "csv", "allowed": False}, status=403)
    form = CSVUploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            batch = services.preview_csv(request.user, form.cleaned_data["file"])
        except services.ClearanceError as exc:
            form.add_error("file", str(exc))
        else:
            return redirect("clearance:staff_csv_batch", pk=batch.pk)
    return render(request, "clearance/staff/csv_sync.html", {
        "nav": "csv", "allowed": True, "form": form,
        "history": CSVBatch.objects.filter(unit=request.user.assigned_unit).select_related("uploaded_by")[:10],
    })


@staff_required
def staff_csv_batch(request, pk):
    batch = get_object_or_404(CSVBatch, pk=pk, unit=request.user.assigned_unit)
    form = TOTPForm(request.POST or None)
    if request.method == "POST" and batch.state == CSVBatch.State.PREVIEW:
        if not request.user.totp_confirmed:
            return redirect("clearance:staff_2fa")
        if form.is_valid():
            ok, error = totp.verify_code(request.user, form.cleaned_data["totp_code"])
            if not ok:
                form.add_error("totp_code", error)
            else:
                try:
                    batch = services.apply_csv_batch(request.user, batch.pk)
                except services.ClearanceError as exc:
                    messages.error(request, str(exc))
                else:
                    messages.success(request, f"{batch.rows_applied} records updated; "
                                              f"{batch.quarantined} quarantined.")
                return redirect("clearance:staff_csv_batch", pk=batch.pk)
    return render(request, "clearance/staff/csv_batch.html", {
        "nav": "csv", "batch": batch, "form": form,
        "valid_count": batch.rows_received - batch.quarantined,
    })


@staff_required
def staff_csv_errors(request, pk):
    batch = get_object_or_404(CSVBatch, pk=pk, unit=request.user.assigned_unit)
    return _csv_response(f"batch-{batch.pk}-errors.csv", ["Line", "Reg No", "Problem"],
                         [[e["line"], e["reg_no"], e["problem"]] for e in batch.errors])


@staff_required
def staff_csv_template(request):
    return _csv_response("register-template.csv", services.CSV_COLUMNS,
                         [["IN16/00019/23", "4500.00", "Outstanding tuition balance", "FIN-2026-1182"]])


# --------------------------------------------------------------------------- management

@management_required
def management_overview(request):
    year = settings.CURRENT_ACADEMIC_YEAR
    graduates = verified_graduates(year)
    return render(request, "clearance/management/overview.html", {
        "nav": "executive", "year": year, "summary": executive_summary(year),
        "graduate_count": graduates.count(), "graduates": graduates[:10], "now": timezone.now(),
    })


@management_required
def management_graduates(request):
    year = settings.CURRENT_ACADEMIC_YEAR
    return render(request, "clearance/management/graduates.html", {
        "nav": "graduates", "year": year,
        "page": Paginator(verified_graduates(year), 25).get_page(request.GET.get("page")),
    })


@management_required
@require_POST
def management_graduates_export(request):
    year = settings.CURRENT_ACADEMIC_YEAR
    graduates = list(verified_graduates(year))
    services.audit(None, request.user, f"Exported verified graduation list ({len(graduates)} students)",
                   source_check=f"Academic year {year}")
    return _csv_response(
        f"ksu-verified-graduation-list-{year.replace('/', '-')}.csv",
        ["Reg No", "Name", "Programme", "Department", "Application", "Certificate ID", "Issued"],
        [[a.student.reg_or_staff_id, a.student.display_name, a.student.programme, a.student.department,
          a.application_ref, a.certificate_id, _local_stamp(a.certificate_issued_at)] for a in graduates],
    )


@management_required
@require_POST
def management_report_export(request):
    year = settings.CURRENT_ACADEMIC_YEAR
    summary = executive_summary(year)
    services.audit(None, request.user, "Exported unit performance report", source_check=f"Academic year {year}")
    return _csv_response(
        "ksu-unit-performance.csv", ["Unit", "Pending", "Holds", "Outstanding"],
        [[b["label"], b["pending"], b["hold"], b["total"]] for b in summary["bottlenecks"]],
    )


# --------------------------------------------------------------------------- public verification

@never_cache
def verify(request):
    """Unauthenticated. Reveals holder, purpose, issue date and validity only."""
    certificate_id = request.GET.get("id", "").strip().upper()[:24]
    context = {"certificate_id": certificate_id, "searched": bool(certificate_id)}
    if certificate_id:
        key = f"verify:{request.META.get('REMOTE_ADDR')}"
        if _too_many(key, 30, 600):
            context["throttled"] = True
            return render(request, "clearance/public/verify.html", context, status=429)
        _count(key)
        application = (ClearanceApplication.objects.filter(certificate_id=certificate_id)
                       .select_related("student").prefetch_related("units").first())
        if application:
            context["result"] = {
                "valid": application.certificate_is_valid,
                "name": application.student.display_name,
                "purpose": application.get_clearance_type_display(),
                "academic_year": application.academic_year,
                "issued_at": application.certificate_issued_at,
                "certificate_id": application.certificate_id,
            }
            context["specimen"] = settings.CERTIFICATE_SPECIMEN
    return render(request, "clearance/public/verify.html", context)
