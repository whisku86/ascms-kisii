"""Settings for the Kisii University Automated Student Clearance Management System."""
import os
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env_bool(name, default):
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


DEBUG = env_bool("DJANGO_DEBUG", False)
TESTING = len(sys.argv) > 1 and sys.argv[1] == "test"

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if not (DEBUG or TESTING):
        raise ImproperlyConfigured("Set DJANGO_SECRET_KEY (see .env.example).")
    SECRET_KEY = "dev-only-insecure-key-do-not-use-in-production"

ALLOWED_HOSTS = [h.strip() for h in os.getenv("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if h.strip()]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "clearance",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.gzip.GZipMiddleware",  # smaller pages on mobile data
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "ascms.urls"
WSGI_APPLICATION = "ascms.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "clearance.context_processors.branding",
            ],
        },
    },
]

# XAMPP MySQL (MariaDB)
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": os.getenv("DB_NAME", "ascms_db"),
        "USER": os.getenv("DB_USER", "root"),
        "PASSWORD": os.getenv("DB_PASSWORD", ""),
        "HOST": os.getenv("DB_HOST", "127.0.0.1"),
        "PORT": os.getenv("DB_PORT", "3306"),
        "OPTIONS": {
            "charset": "utf8mb4",
            "init_command": "SET sql_mode='STRICT_TRANS_TABLES'",
        },
        "TEST": {"CHARSET": "utf8mb4"},
    }
}
# Lets you run the test suite or try the app without MySQL: set USE_SQLITE=True
if env_bool("USE_SQLITE", False):
    DATABASES["default"] = {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_USER_MODEL = "clearance.User"
AUTHENTICATION_BACKENDS = ["clearance.backends.InstitutionalIDBackend"]
LOGIN_URL = "clearance:login"
LOGIN_REDIRECT_URL = "clearance:home"
LOGOUT_REDIRECT_URL = "clearance:login"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-gb"
TIME_ZONE = "Africa/Nairobi"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Front-end libraries. Point these at local static files for an offline campus network.
HTMX_SRC = os.getenv("HTMX_SRC", "https://cdn.jsdelivr.net/npm/htmx.org@2.0.4/dist/htmx.min.js")
ALPINE_SRC = os.getenv("ALPINE_SRC", "https://cdn.jsdelivr.net/npm/alpinejs@3.14.8/dist/cdn.min.js")

# Notifications are simulated: emails print to the console, SMS goes to the log.
EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
DEFAULT_FROM_EMAIL = "clearance@kisiiuniversity.ac.ke"

# Per-process memory cache backs the login and verification throttles.
# Use Redis or Memcached if you run more than one worker process.
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_AGE = 60 * 60 * 8
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = not (DEBUG or TESTING)
SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", not (DEBUG or TESTING))
SECURE_HSTS_SECONDS = 0 if (DEBUG or TESTING) else 3600
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
FILE_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024

# ASCMS
CURRENT_ACADEMIC_YEAR = os.getenv("ACADEMIC_YEAR", "2025/26")
CLEARANCE_SLA_HOURS = 24
DISCREPANCY_TARGET_PERCENT = 2.0
SITE_URL = os.getenv("SITE_URL", "http://127.0.0.1:8000").rstrip("/")
CERTIFICATE_PREFIX = "KSU-CLR"
CERTIFICATE_SPECIMEN = env_bool("CERTIFICATE_SPECIMEN", True)
SIGNING_KEY_PATH = BASE_DIR / os.getenv("SIGNING_KEY_PATH", "keys/signing_key.pem")
SIGNING_CERT_PATH = BASE_DIR / os.getenv("SIGNING_CERT_PATH", "keys/signing_cert.pem")
SIGNING_KEY_PASSWORD = os.getenv("SIGNING_KEY_PASSWORD", "")
SUPPORT_EMAIL = os.getenv("SUPPORT_EMAIL", "ictsupport@kisiiuniversity.ac.ke")
FINANCE_EMAIL = os.getenv("FINANCE_EMAIL", "finance@kisiiuniversity.ac.ke")
PAYMENT_PORTAL_URL = os.getenv("PAYMENT_PORTAL_URL", "")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {"clearance": {"handlers": ["console"], "level": "WARNING" if TESTING else "INFO"}},
}
