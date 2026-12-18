"""
Settings for Shelf Confidence.

Plain-language guide:
- On your own computer, the app uses a small local database file (db.sqlite3)
  and prints emails in the Terminal instead of sending them.
- On a real host, set the environment variables listed in README.md
  (DATABASE_URL, SECRET_KEY, etc.) and it switches to PostgreSQL and real email.
"""
import os
from pathlib import Path

import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent

# Never share the real secret key. A host sets SECRET_KEY for you.
SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-not-secret-change-me")
DEBUG = os.environ.get("DEBUG", "1") == "1"
ALLOWED_HOSTS = [h for h in os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h]
# On Render, the app's own web address is added automatically.
RENDER_EXTERNAL_HOSTNAME = os.environ.get("RENDER_EXTERNAL_HOSTNAME")
if RENDER_EXTERNAL_HOSTNAME:
    ALLOWED_HOSTS.append(RENDER_EXTERNAL_HOSTNAME)
CSRF_TRUSTED_ORIGINS = [f"https://{h}" for h in ALLOWED_HOSTS if h not in ("localhost", "127.0.0.1")]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Shelf Confidence modules (see README: "How the code is organised")
    "accounts",       # Identity & Access: Companies, Owners, Employees
    "catalog",        # Products, Bundles, Supplies, Supply Consumption Rules
    "ledger",         # Inventory Ledger: every stock change
    "channels",       # Channel Integration: the Faire Connector
    "planning",       # Low-Stock Lists, uploaded sales history
    "notifications",  # Reminder emails
    "dashboard",      # The screens people see
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",  # serves CSS and images on a host
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "accounts.middleware.CurrentCompanyMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "dashboard.context.nav",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# Database: a local file by default; PostgreSQL when DATABASE_URL is set.
DATABASES = {
    "default": dj_database_url.config(
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}", conn_max_age=60
    )
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "America/Los_Angeles"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# Safer cookies and HTTPS behind the host's proxy (only when DEBUG is off).
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard"
LOGOUT_REDIRECT_URL = "login"

# Email: printed in the Terminal on your computer until an email service is chosen.
EMAIL_BACKEND = os.environ.get("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "Shelf Confidence <reminders@example.com>")

# --- Shelf Confidence settings ---
# How often the background worker checks Faire for orders (proposed target: 30 s).
FAIRE_POLL_SECONDS = int(os.environ.get("FAIRE_POLL_SECONDS", "30"))
# Faire app credentials (from Faire, once Shelf Confidence is registered as an app).
FAIRE_APPLICATION_ID = os.environ.get("FAIRE_APPLICATION_ID", "")
FAIRE_APPLICATION_SECRET = os.environ.get("FAIRE_APPLICATION_SECRET", "")
FAIRE_API_BASE_URL = os.environ.get("FAIRE_API_BASE_URL", "https://www.faire.com/external-api/v2")
# Sample Faire data used until real credentials exist.
FAIRE_SAMPLE_DIR = BASE_DIR / "sample_faire"
