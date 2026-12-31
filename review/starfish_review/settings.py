"""Settings of the private review site and its worker. Everything comes from STARFISH_REVIEW_* variables.

Outside a local environment the process refuses to start until each protection below is set."""

import os
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR.parent / "src"))
env = os.environ.get

ENVIRONMENT = env("STARFISH_REVIEW_ENVIRONMENT") or "local"
LOCAL = ENVIRONMENT in ("local", "test")
DEBUG = LOCAL and env("STARFISH_REVIEW_DEBUG") == "1"


def whole(name, default, lowest, highest):
    try:
        value = int(env(name) or default)
    except ValueError:
        value = None
    if value is None or not lowest <= value <= highest:
        raise ImproperlyConfigured(f"{name} must be a whole number from {lowest} to {highest}")
    return value


def listed(name, default=""):
    return [v.strip() for v in (env(name) or default).split(",") if v.strip()]


SECRET_KEY = env("STARFISH_REVIEW_SECRET_KEY") or ("local-only-key-for-synthetic-data" if LOCAL else "")
ALLOWED_HOSTS = listed("STARFISH_REVIEW_ALLOWED_HOSTS", "127.0.0.1,localhost" if LOCAL else "")
CSRF_TRUSTED_ORIGINS = listed("STARFISH_REVIEW_TRUSTED_ORIGINS")
if not LOCAL:
    problems = [text for bad, text in (
        (len(SECRET_KEY) < 50, "STARFISH_REVIEW_SECRET_KEY needs 50 or more characters"),
        (not ALLOWED_HOSTS or any("*" in h for h in ALLOWED_HOSTS), "STARFISH_REVIEW_ALLOWED_HOSTS must name exact hosts"),
        (not CSRF_TRUSTED_ORIGINS or not all(o.startswith("https://") for o in CSRF_TRUSTED_ORIGINS),
         "STARFISH_REVIEW_TRUSTED_ORIGINS must list https:// origins"),
        (env("STARFISH_REVIEW_DEBUG") == "1", "STARFISH_REVIEW_DEBUG is for local use"),
        (env("STARFISH_REVIEW_GATEWAY") not in ("private-network", "identity-proxy"),
         "STARFISH_REVIEW_GATEWAY must say what restricts access and asks for MFA: private-network or identity-proxy"),
    ) if bad]
    if problems:
        raise ImproperlyConfigured("The review site is not safe to start here: " + "; ".join(problems))

_url = urlsplit(env("STARFISH_REVIEW_DATABASE_URL") or "")
if _url.scheme not in ("postgres", "postgresql") or not _url.path.strip("/"):
    raise ImproperlyConfigured("STARFISH_REVIEW_DATABASE_URL must be the postgresql:// address of the evaluation database")
DATABASES = {"default": {
    "ENGINE": "django.db.backends.postgresql", "NAME": unquote(_url.path[1:]), "USER": unquote(_url.username or ""),
    "PASSWORD": unquote(_url.password or ""), "HOST": _url.hostname or "", "PORT": _url.port or "",
    "CONN_MAX_AGE": 60, "CONN_HEALTH_CHECKS": True,
    "OPTIONS": {"connect_timeout": 5, "application_name": "starfish-review",
                **({"sslmode": env("STARFISH_REVIEW_DATABASE_SSLMODE") or "require"} if not LOCAL else {})},
}}

INSTALLED_APPS = ["django.contrib.auth", "django.contrib.contenttypes", "django.contrib.sessions",
                  "django.contrib.messages", "django.contrib.staticfiles", "evals"]  # no admin: it would browse every table
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware", "whitenoise.middleware.WhiteNoiseMiddleware",
    "evals.middleware.PrivateResponses", "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware", "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware", "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware"]
ROOT_URLCONF = "starfish_review.urls"
WSGI_APPLICATION = "starfish_review.wsgi.application"
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates", "APP_DIRS": True, "OPTIONS": {
    "context_processors": ["django.template.context_processors.request", "django.contrib.auth.context_processors.auth",
                           "django.contrib.messages.context_processors.messages", "evals.access.context"]}}]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"}]
if LOCAL and sys.argv[1:2] == ["test"]:
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]  # throwaway accounts, made hundreds of times
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LOGIN_URL, LOGIN_REDIRECT_URL, LOGOUT_REDIRECT_URL = "login", "home", "login"
CSRF_FAILURE_VIEW = "evals.views.csrf_failed"
LANGUAGE_CODE, USE_TZ, TIME_ZONE = "en-au", True, "UTC"
DISPLAY_TIME_ZONE = env("STARFISH_REVIEW_TIME_ZONE") or "Australia/Sydney"
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
WHITENOISE_USE_FINDERS = LOCAL  # a deployment runs collectstatic

SESSION_COOKIE_AGE = whole("STARFISH_REVIEW_SESSION_MINUTES", 480, 5, 1440) * 60
SESSION_COOKIE_HTTPONLY = CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = CSRF_COOKIE_SAMESITE = "Lax"
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = SECURE_SSL_REDIRECT = not LOCAL
SECURE_REDIRECT_EXEMPT = [r"^healthz$"]
SECURE_HSTS_SECONDS = 0 if LOCAL else 31_536_000
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https") if env("STARFISH_REVIEW_BEHIND_PROXY") == "1" else None
SECURE_REFERRER_POLICY = "same-origin"  # "no-referrer" would make browsers send Origin: null and break the CSRF check
X_FRAME_OPTIONS = "DENY"
DATA_UPLOAD_MAX_MEMORY_SIZE = 256 * 1024
# Names and codes only. Django's own request logger prints paths, which here never hold shopper text.
LOGGING = {"version": 1, "disable_existing_loggers": False,
           "handlers": {"stderr": {"class": "logging.StreamHandler"}},
           "root": {"handlers": ["stderr"], "level": "WARNING"}}

EVAL = {
    "lease_minutes": whole("STARFISH_REVIEW_LEASE_MINUTES", 10, 1, 120),
    "text_days": whole("STARFISH_EVAL_TEXT_TTL_DAYS", 14, 1, 14),
    "event_days": whole("STARFISH_REVIEW_EVENT_DAYS", 90, 14, 400),
    "audit_days": whole("STARFISH_REVIEW_AUDIT_DAYS", 365, 90, 2000),
    "baseline": whole("STARFISH_EVAL_DAILY_BASELINE", 18, 0, 1000),
    "targeted": whole("STARFISH_REVIEW_DAILY_TARGETED", 6, 0, 1000),
    "second": whole("STARFISH_REVIEW_DAILY_SECOND", 2, 0, 1000),
    "reserve": whole("STARFISH_REVIEW_DAILY_RESERVE", 4, 0, 1000),
    "per_rule": whole("STARFISH_REVIEW_DAILY_PER_RULE", 3, 1, 1000),
    "minutes": whole("STARFISH_REVIEW_DAILY_MINUTES", 30, 1, 1440),
    "seconds_each": whole("STARFISH_REVIEW_SECONDS_EACH", 60, 5, 3600),
    "backlog_days": whole("STARFISH_REVIEW_MAX_BACKLOG_DAYS", 2, 1, 30),
    "grace_minutes": whole("STARFISH_REVIEW_GRACE_MINUTES", 30, 0, 720),
    "login_failures": whole("STARFISH_REVIEW_LOGIN_FAILURES", 5, 2, 50),
    "stale_seconds": whole("STARFISH_REVIEW_STALE_SECONDS", 120, 15, 3600),
}
