from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import ClearanceApplication, ImmutableAuditLog, Notification, UnitClearance, User


@admin.register(User)
class ASCMSUserAdmin(UserAdmin):
    list_display = ("reg_or_staff_id", "first_name", "last_name", "role", "assigned_unit", "totp_confirmed")
    list_filter = ("role", "assigned_unit", "is_active")
    search_fields = ("reg_or_staff_id", "first_name", "last_name", "email")
    ordering = ("reg_or_staff_id",)
    ASCMS_FIELDS = ("role", "assigned_unit", "reg_or_staff_id", "programme", "department", "phone_number")
    fieldsets = UserAdmin.fieldsets + (
        ("ASCMS", {"fields": ASCMS_FIELDS + ("notify_email", "notify_sms", "totp_confirmed")}),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (
        ("ASCMS", {"fields": ("email", "first_name", "last_name") + ASCMS_FIELDS}),
    )
    readonly_fields = ("totp_confirmed",)
    actions = ["reset_two_factor"]

    @admin.action(description="Reset two-factor authentication (lost device)")
    def reset_two_factor(self, request, queryset):
        for user in queryset:
            user.totp_secret, user.totp_confirmed, user.totp_last_step = "", False, 0
            user.totp_failed_attempts, user.totp_locked_until = 0, None
            user.save()
            ImmutableAuditLog.objects.create(actor=request.user, unit=user.assigned_unit,
                                             action=f"Reset 2FA for {user.reg_or_staff_id}")


class ReadOnlyAdmin(admin.ModelAdmin):
    """Decisions must go through the 2FA workflow, never through the admin."""

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(UnitClearance)
class UnitClearanceAdmin(ReadOnlyAdmin):
    list_display = ("application", "unit", "status", "reviewed_by", "updated_at")
    list_filter = ("unit", "status")


@admin.register(ImmutableAuditLog)
class AuditAdmin(ReadOnlyAdmin):
    list_display = ("timestamp", "application", "unit", "actor", "action")
    list_filter = ("unit",)
    search_fields = ("action", "application__application_ref")


@admin.register(Notification)
class NotificationAdmin(ReadOnlyAdmin):
    list_display = ("created_at", "recipient", "channel", "delivered")


@admin.register(ClearanceApplication)
class ApplicationAdmin(admin.ModelAdmin):
    list_display = ("application_ref", "student", "clearance_type", "academic_year", "certificate_id")
    search_fields = ("application_ref", "student__reg_or_staff_id", "certificate_id")
    readonly_fields = ("application_ref", "student", "clearance_type", "academic_year", "submitted_at",
                       "completed_at", "certificate_id", "certificate_issued_at")
    fields = readonly_fields + ("certificate_revoked_at",)  # the only editable field: revocation

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if "certificate_revoked_at" in form.changed_data:
            state = "revoked" if obj.certificate_revoked_at else "reinstated"
            ImmutableAuditLog.objects.create(application=obj, actor=request.user,
                                             action=f"Certificate {obj.certificate_id} {state}")
