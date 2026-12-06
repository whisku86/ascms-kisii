from django.urls import path

from . import views

app_name = "clearance"

urlpatterns = [
    path("", views.home, name="home"),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("help/", views.help_view, name="help"),

    path("student/", views.student_overview, name="student_overview"),
    path("student/apply/", views.student_apply, name="student_apply"),
    path("student/hold/<int:pk>/", views.student_hold, name="student_hold"),
    path("student/certificate/", views.student_certificate, name="student_certificate"),
    path("student/certificate/download/", views.student_certificate_download, name="certificate_download"),
    path("student/notifications/", views.student_notifications, name="student_notifications"),

    path("staff/queue/", views.staff_queue, name="staff_queue"),
    path("staff/queue/export/", views.staff_export, name="staff_export"),
    path("staff/review/<int:pk>/", views.staff_review, name="staff_review"),
    path("staff/2fa/", views.staff_2fa, name="staff_2fa"),
    path("staff/activity/", views.staff_activity, name="staff_activity"),
    path("staff/csv-sync/", views.staff_csv_sync, name="staff_csv_sync"),
    path("staff/csv-sync/template/", views.staff_csv_template, name="staff_csv_template"),
    path("staff/csv-sync/<int:pk>/", views.staff_csv_batch, name="staff_csv_batch"),
    path("staff/csv-sync/<int:pk>/errors/", views.staff_csv_errors, name="staff_csv_errors"),

    path("management/", views.management_overview, name="management_overview"),
    path("management/graduates/", views.management_graduates, name="management_graduates"),
    path("management/graduates/export/", views.management_graduates_export, name="graduates_export"),
    path("management/report/export/", views.management_report_export, name="report_export"),

    path("verify/", views.verify, name="verify"),
]
