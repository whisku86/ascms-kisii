from django.contrib import admin
from django.urls import include, path

admin.site.site_header = "Kisii University ASCMS Administration"
admin.site.site_title = "ASCMS Admin"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("clearance.urls")),
]
