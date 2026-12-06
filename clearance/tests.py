"""Run with:  USE_SQLITE=True python manage.py test clearance"""
import tempfile
from decimal import Decimal
from pathlib import Path

import pyotp
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from . import services
from .models import (
    AuditLogImmutableError, ClearanceType, ImmutableAuditLog, Role, Unit, UnitClearance, User,
)
from .signing import create_signer
from .totp import verify_code

Status = UnitClearance.Status
PASSWORD = "Test-Password-2026"
HOLD = {"hold_category": "Outstanding fees", "hold_reason": "Balance due",
        "resolution_instructions": "Pay it", "internal_note": "secret note", "amount_due": Decimal("4500")}


def make_user(ident, role=Role.STUDENT, unit="", **extra):
    slug = ident.lower().replace("/", "-")
    return User.objects.create_user(
        username=slug, password=PASSWORD, email=f"{slug}@kisiiuniversity.ac.ke", reg_or_staff_id=ident,
        role=role, assigned_unit=unit, first_name="Test", last_name=slug, **extra)


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.student = make_user("IN16/00019/23")
        self.staff = {u: make_user(f"STF/{u}", Role.STAFF, u, totp_secret=pyotp.random_base32(),
                                   totp_confirmed=True) for u in Unit.values}
        self.app = services.create_application(self.student, ClearanceType.GRADUATION, "2025/26")

    def row(self, unit):
        return self.app.units.get(unit=unit)

    def decide(self, unit, decision="clear", data=None):
        row = self.row(unit)
        return services.record_decision(actor=self.staff[unit], row_id=row.pk, decision=decision,
                                        expected_version=row.version, hold_data=data)

    def clear_all(self):
        for unit in Unit.values:
            self.decide(unit)
        self.app.refresh_from_db()


class WorkflowTests(Base):
    def test_application_has_six_pending_units(self):
        self.assertEqual(self.app.units.count(), 6)
        self.assertEqual(self.app.cleared_count, 0)

    def test_certificate_issued_only_at_six_of_six(self):
        for unit in Unit.values[:-1]:
            self.decide(unit)
        self.app.refresh_from_db()
        self.assertIsNone(self.app.certificate_id)
        self.decide(Unit.values[-1])
        self.app.refresh_from_db()
        self.assertTrue(self.app.is_fully_cleared)
        self.assertRegex(self.app.certificate_id, r"^KSU-CLR-\d{4}-[2-9A-Z]{5}$")

    def test_balance_blocks_sign_off(self):
        self.decide(Unit.FINANCE, "hold", HOLD)
        with self.assertRaises(services.ClearanceError):
            self.decide(Unit.FINANCE)

    def test_balance_cannot_be_lowered_by_hand(self):
        self.decide(Unit.FINANCE, "hold", HOLD)
        with self.assertRaises(services.ClearanceError):
            self.decide(Unit.FINANCE, "hold", {**HOLD, "amount_due": Decimal("0")})

    def test_stale_version_rejected(self):
        row = self.row(Unit.LIBRARY)
        with self.assertRaises(services.ClearanceError):
            services.record_decision(actor=self.staff[Unit.LIBRARY], row_id=row.pk, decision="clear",
                                     expected_version=row.version + 1)

    def test_other_unit_cannot_decide(self):
        row = self.row(Unit.LIBRARY)
        with self.assertRaises(services.ClearanceError):
            services.record_decision(actor=self.staff[Unit.LABS], row_id=row.pk, decision="clear",
                                     expected_version=row.version)


class AuditTests(Base):
    def test_updates_and_deletes_are_blocked(self):
        entry = ImmutableAuditLog.objects.first()
        entry.action = "tampered"
        for attempt in (entry.save, entry.delete,
                        lambda: ImmutableAuditLog.objects.all().update(action="x"),
                        lambda: ImmutableAuditLog.objects.all().delete(),
                        lambda: self.app.audit_entries.all().delete()):
            with self.assertRaises(AuditLogImmutableError):
                attempt()


class TwoFactorTests(Base):
    def test_code_cannot_be_replayed(self):
        user = self.staff[Unit.LIBRARY]
        code = pyotp.TOTP(user.totp_secret).now()
        self.assertTrue(verify_code(user, code)[0])
        self.assertFalse(verify_code(user, code)[0])

    def test_wrong_code_saves_nothing(self):
        user = self.staff[Unit.LIBRARY]
        self.client.force_login(user)
        row = self.row(Unit.LIBRARY)
        valid = {pyotp.TOTP(user.totp_secret).at(__import__("time").time() + o) for o in (-30, 0, 30)}
        wrong = next(c for c in ("000000", "111111", "222222", "333333") if c not in valid)
        response = self.client.post(reverse("clearance:staff_review", args=[row.pk]),
                                    {"decision": "clear", "version": row.version, "totp_code": wrong})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.row(Unit.LIBRARY).status, Status.PENDING)

    def test_correct_code_clears(self):
        user = self.staff[Unit.LIBRARY]
        self.client.force_login(user)
        row = self.row(Unit.LIBRARY)
        response = self.client.post(
            reverse("clearance:staff_review", args=[row.pk]),
            {"decision": "clear", "version": row.version, "totp_code": pyotp.TOTP(user.totp_secret).now()})
        self.assertRedirects(response, reverse("clearance:staff_queue"))
        self.assertEqual(self.row(Unit.LIBRARY).status, Status.CLEARED)


class AccessTests(Base):
    def test_login_by_reg_number_routes_to_student_portal(self):
        response = self.client.post(reverse("clearance:login"),
                                    {"identifier": "in16/00019/23", "password": PASSWORD})
        self.assertRedirects(response, reverse("clearance:student_overview"))

    def test_unit_isolation_returns_404(self):
        self.client.force_login(self.staff[Unit.LABS])
        url = reverse("clearance:staff_review", args=[self.row(Unit.FINANCE).pk])
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_student_cannot_open_other_students_hold(self):
        self.decide(Unit.FINANCE, "hold", HOLD)
        self.client.force_login(make_user("IN16/00020/23"))
        url = reverse("clearance:student_hold", args=[self.row(Unit.FINANCE).pk])
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_internal_note_hidden_from_student(self):
        self.decide(Unit.FINANCE, "hold", HOLD)
        self.client.force_login(self.student)
        response = self.client.get(reverse("clearance:student_hold", args=[self.row(Unit.FINANCE).pk]))
        self.assertContains(response, "Balance due")
        self.assertNotContains(response, "secret note")

    def test_role_walls(self):
        self.client.force_login(self.student)
        for name in ("staff_queue", "management_overview", "staff_csv_sync"):
            self.assertEqual(self.client.get(reverse(f"clearance:{name}")).status_code, 403)

    def test_htmx_returns_partial(self):
        self.client.force_login(self.staff[Unit.FINANCE])
        response = self.client.get(reverse("clearance:staff_queue"), {"q": "IN16"}, HTTP_HX_REQUEST="true")
        self.assertContains(response, "IN16/00019/23")
        self.assertNotContains(response, "<html")

    def test_pages_render(self):
        self.decide(Unit.FINANCE, "hold", HOLD)
        pages = {
            self.student: ["student_overview", "student_apply", "student_certificate",
                           "student_notifications", "help"],
            self.staff[Unit.FINANCE]: ["staff_queue", "staff_activity", "staff_csv_sync", "staff_2fa"],
            make_user("MGT/1", Role.MANAGEMENT): ["management_overview", "management_graduates"],
        }
        for user, names in pages.items():
            self.client.force_login(user)
            for name in names:
                with self.subTest(page=name):
                    self.assertEqual(self.client.get(reverse(f"clearance:{name}")).status_code, 200)


class CertificateTests(Base):
    def test_download_and_public_verification(self):
        self.clear_all()
        with tempfile.TemporaryDirectory() as folder:
            key, cert = Path(folder) / "k.pem", Path(folder) / "c.pem"
            create_signer(key, cert)
            with override_settings(SIGNING_KEY_PATH=key, SIGNING_CERT_PATH=cert, SIGNING_KEY_PASSWORD=""):
                self.client.force_login(self.student)
                response = self.client.get(reverse("clearance:certificate_download"))
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertIn(b"/adbe.pkcs7.detached", response.content)
        self.client.logout()
        response = self.client.get(reverse("clearance:verify"), {"id": self.app.certificate_id.lower()})
        self.assertContains(response, "Valid certificate")
        self.assertNotContains(response, self.student.reg_or_staff_id)


class CSVTests(Base):
    def test_import_quarantines_and_never_auto_clears(self):
        officer = self.staff[Unit.FINANCE]
        self.decide(Unit.FINANCE, "hold", HOLD)
        content = b"reg_no,amount_due,reason,reference\nIN16/00019/23,0,,\nNOPE,5,x,\n"
        batch = services.preview_csv(officer, SimpleUploadedFile("f.csv", content))
        self.assertEqual(batch.quarantined, 1)
        batch = services.apply_csv_batch(officer, batch.pk)
        self.assertEqual(batch.rows_applied, 1)
        self.assertEqual(self.row(Unit.FINANCE).status, Status.PENDING)
        with self.assertRaises(services.ClearanceError):
            services.preview_csv(officer, SimpleUploadedFile("f.csv", content))
