from django.conf import settings


def branding(request):
    return {
        "UNIVERSITY_NAME": "Kisii University",
        "SUPPORT_EMAIL": settings.SUPPORT_EMAIL,
        "FINANCE_EMAIL": settings.FINANCE_EMAIL,
        "PAYMENT_PORTAL_URL": settings.PAYMENT_PORTAL_URL,
        "HTMX_SRC": settings.HTMX_SRC,
        "ALPINE_SRC": settings.ALPINE_SRC,
    }
