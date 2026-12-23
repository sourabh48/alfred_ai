"""
Django settings for alfred_ai project.
"""

import environ
import os
import sys
from pathlib import Path
from datetime import timedelta

from django.core.exceptions import ImproperlyConfigured
from django.utils.csp import CSP
from .local_config import is_public_default_secret, load_local_environment, native_secret_file
from .system_time_zone import resolve_time_zone

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env()
load_local_environment(Path(os.environ.get("ALFRED_DATA_DIR") or BASE_DIR))

# ALFRED is offline-first: model libraries never reach Hugging Face on their own.
for _offline_setting in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY"):
    os.environ.setdefault(_offline_setting, "1")


def _is_local_runtime(argv: list[str] | None = None) -> bool:
    argv = list(argv or sys.argv)
    command = argv[1] if len(argv) > 1 else ""
    return command in {
        "check",
        "createsuperuser",
        "flush",
        "loaddata",
        "makemigrations",
        "migrate",
        "runserver",
        "shell",
        "showmigrations",
        "bootstrap_training_samples",
        "test",
    }


def _default_secret_key(local_runtime: bool) -> str:
    if not local_runtime:
        return ""
    configured = os.environ.get("DJANGO_SECRET_KEY")
    if configured:
        return configured
    data = Path(os.environ.get("ALFRED_DATA_DIR") or BASE_DIR)
    environ.Env.read_env(native_secret_file(data), overwrite=False)
    return os.environ.get("DJANGO_SECRET_KEY", "")


def _default_allowed_hosts(local_runtime: bool) -> list[str]:
    if local_runtime:
        return ["127.0.0.1", "localhost", "[::1]", "testserver"]
    return []


def _default_cors_allow_all(local_runtime: bool) -> bool:
    return bool(local_runtime)


def _default_ssl_redirect(local_runtime: bool) -> bool:
    return not local_runtime


def _default_secure_cookie(local_runtime: bool) -> bool:
    return not local_runtime


def _default_hsts_seconds(local_runtime: bool) -> int:
    return 0 if local_runtime else 31536000


def _is_postgresql_engine(engine: str) -> bool:
    engine_lower = str(engine or "").lower()
    return "postgresql" in engine_lower or "postgis" in engine_lower


def _is_redis_cache_backend(backend: str) -> bool:
    return "redis" in str(backend or "").lower()


def _is_redis_url(value: str) -> bool:
    return str(value or "").strip().lower().startswith(("redis://", "rediss://"))


def _is_local_redis_url(value: str) -> bool:
    lowered = str(value or "").strip().lower()
    return "localhost" in lowered or "127.0.0.1" in lowered


def _require_production(condition: bool, message: str) -> None:
    if not LOCAL_RUNTIME and not condition:
        raise ImproperlyConfigured(message)


# ---------------------------------------------------------
# CORE
# ---------------------------------------------------------

LOCAL_RUNTIME = env.bool("ALFRED_LOCAL_RUNTIME", default=_is_local_runtime())
DEBUG = env.bool("DEBUG", default=LOCAL_RUNTIME)
SECRET_KEY = env("DJANGO_SECRET_KEY", default=_default_secret_key(LOCAL_RUNTIME))
SECRET_KEY_FALLBACKS = env.json("DJANGO_SECRET_KEY_FALLBACKS", default=[])
if not SECRET_KEY:
    raise ImproperlyConfigured("DJANGO_SECRET_KEY must be set when local runtime mode is disabled.")
# These values are published, so anyone on the LAN could forge a session signed with them.
_require_production(
    SECRET_KEY != "replace-this-local-hosting-secret" and not is_public_default_secret(SECRET_KEY),
    "Replace DJANGO_SECRET_KEY with a long random value; the configured key is public.",
)

ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=_default_allowed_hosts(LOCAL_RUNTIME))

# ---------------------------------------------------------
# INSTALLED APPS
# ---------------------------------------------------------

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",

    "rest_framework",
    "corsheaders",
    "environ",

    "apps.users",
    "apps.expenses",
    "apps.budgets",
    "apps.loans",
    "apps.investments",
    "apps.family",
    "apps.career",
    "apps.behavioral",
    "apps.relationship",
    "apps.risk",
    "apps.reports",
    "apps.mobility",
    "apps.ml_engine.apps.MlEngineConfig",
    "apps.integrations",
]

AUTH_USER_MODEL = "users.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/login/"


# ---------------------------------------------------------
# MIDDLEWARE
# ---------------------------------------------------------

MIDDLEWARE = [
    "alfred_ai.middleware.EdgeBoundaryMiddleware",  # first: an internet request through ALFRED Link never passes for this PC
    "alfred_ai.middleware.HomeHttpsMiddleware",  # outside the session, so it can mark the session's cookies
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "alfred_ai.static_versions.KeptStaticFilesMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",

    "corsheaders.middleware.CorsMiddleware",

    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "alfred_ai.middleware.VerifiedSignInMiddleware",
    "alfred_ai.middleware.PersonalKeysMiddleware",
    "alfred_ai.services.upload_limits.UploadProtectionMiddleware",
    "alfred_ai.services.abuse_protection.AbuseProtectionMiddleware",
    "alfred_ai.middleware.UserDataCacheMiddleware",
    "alfred_ai.middleware.UsageAnalyticsMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

CORS_ALLOW_ALL_ORIGINS = env.bool("CORS_ALLOW_ALL_ORIGINS", default=_default_cors_allow_all(LOCAL_RUNTIME))
CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS", default=[])
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])
SECURE_SSL_REDIRECT = env.bool("SECURE_SSL_REDIRECT", default=_default_ssl_redirect(LOCAL_RUNTIME))
SESSION_COOKIE_SECURE = env.bool("SESSION_COOKIE_SECURE", default=_default_secure_cookie(LOCAL_RUNTIME))
CSRF_COOKIE_SECURE = env.bool("CSRF_COOKIE_SECURE", default=_default_secure_cookie(LOCAL_RUNTIME))
SESSION_COOKIE_HTTPONLY = env.bool("SESSION_COOKIE_HTTPONLY", default=True)
SESSION_COOKIE_SAMESITE = env("SESSION_COOKIE_SAMESITE", default="Lax")
CSRF_COOKIE_SAMESITE = env("CSRF_COOKIE_SAMESITE", default="Lax")
# Owner 2026-11-19: no idle sign-out, no countdown and no sign-out when the browser closes; Sign out ends a session.
# Fixed on purpose so older local.env timeout lines no longer apply. Each visit renews the year.
SESSION_COOKIE_AGE = 365 * 24 * 60 * 60
SESSION_SAVE_EVERY_REQUEST = True
SESSION_EXPIRE_AT_BROWSER_CLOSE = False
SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", default=_default_hsts_seconds(LOCAL_RUNTIME))
SECURE_HSTS_INCLUDE_SUBDOMAINS = env.bool(
    "SECURE_HSTS_INCLUDE_SUBDOMAINS",
    default=bool(SECURE_HSTS_SECONDS),
)
SECURE_HSTS_PRELOAD = env.bool(
    "SECURE_HSTS_PRELOAD",
    default=bool(SECURE_HSTS_SECONDS),
)
SECURE_CONTENT_TYPE_NOSNIFF = env.bool("SECURE_CONTENT_TYPE_NOSNIFF", default=True)
SECURE_REFERRER_POLICY = env("SECURE_REFERRER_POLICY", default="same-origin")
SECURE_PROXY_SSL_HEADER_ENABLED = env.bool(
    "SECURE_PROXY_SSL_HEADER_ENABLED",
    default=not LOCAL_RUNTIME,
)
SECURE_PROXY_SSL_HEADER = (
    ("HTTP_X_FORWARDED_PROTO", "https") if SECURE_PROXY_SSL_HEADER_ENABLED else None
)
USE_X_FORWARDED_HOST = env.bool("USE_X_FORWARDED_HOST", default=not LOCAL_RUNTIME)
X_FRAME_OPTIONS = env("X_FRAME_OPTIONS", default="DENY")

# Blocks external scripts, plugins, framing and fetch or image exfiltration. It is not
# an XSS defence yet: inline handlers are used across the UI, so script-src allows them,
# and an injected handler could still call same-origin APIs or navigate away with data.
# The report-only policy shows the inline use in the browser console; it reports nowhere.
_CSP_BASE = {
    "default-src": [CSP.SELF],
    "style-src": [CSP.SELF, CSP.UNSAFE_INLINE],
    "img-src": [CSP.SELF, "data:", "blob:"],  # map tiles come through ALFRED itself
    "font-src": [CSP.SELF, "data:"],
    "connect-src": [CSP.SELF],
    "object-src": [CSP.NONE],
    "base-uri": [CSP.SELF],
    "form-action": [CSP.SELF],
    "frame-ancestors": [CSP.NONE],
}
SECURE_CSP = {**_CSP_BASE, "script-src": [CSP.SELF, CSP.UNSAFE_INLINE]}
SECURE_CSP_REPORT_ONLY = {**_CSP_BASE, "script-src": [CSP.SELF]}


# ---------------------------------------------------------
# URL CONFIG
# ---------------------------------------------------------

ROOT_URLCONF = "alfred_ai.urls"


# ---------------------------------------------------------
# TEMPLATES
# ---------------------------------------------------------

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "OPTIONS": {
            "loaders": [("django.template.loaders.cached.Loader", ["alfred_ai.static_versions.VersionedLoader",
                                                                       "django.template.loaders.app_directories.Loader"])],
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "alfred_ai.context_processors.global_ui_config",
            ],
        },
    },
]


WSGI_APPLICATION = "alfred_ai.wsgi.application"
ASGI_APPLICATION = "alfred_ai.asgi.application"


# ---------------------------------------------------------
# DATABASE
# ---------------------------------------------------------

DB_CONN_MAX_AGE = env.int("DB_CONN_MAX_AGE", default=60 if not LOCAL_RUNTIME else 0)
DATABASE_URL = env("DATABASE_URL", default="")
if DATABASE_URL:
    DATABASES = {"default": env.db_url("DATABASE_URL")}
else:
    DATABASES = {
        "default": {
            "ENGINE": env("DB_ENGINE", default="django.db.backends.sqlite3"),
            "NAME": env("DB_NAME", default=str(BASE_DIR / "db.sqlite3")),
            "USER": env("DB_USER", default=""),
            "PASSWORD": env("DB_PASSWORD", default=""),
            "HOST": env("DB_HOST", default=""),
            "PORT": env("DB_PORT", default=""),
        }
    }

DATABASES["default"]["CONN_MAX_AGE"] = DB_CONN_MAX_AGE
DATABASES["default"]["CONN_HEALTH_CHECKS"] = env.bool(
    "DB_CONN_HEALTH_CHECKS",
    default=not LOCAL_RUNTIME,
)
_require_production(
    _is_postgresql_engine(DATABASES["default"].get("ENGINE", "")),
    "Production mode requires PostgreSQL. Set DATABASE_URL or DB_ENGINE=django.db.backends.postgresql.",
)
if not DATABASE_URL:
    _require_production(
        all(str(DATABASES["default"].get(key) or "").strip() for key in ("NAME", "USER", "PASSWORD", "HOST")),
        "Production PostgreSQL configuration requires DB_NAME, DB_USER, DB_PASSWORD, and DB_HOST.",
    )


# ---------------------------------------------------------
# TIME ZONE
# ---------------------------------------------------------

# Owner decision: follow the Windows system zone, with ALFRED_TIME_ZONE as an override and India as the logged
# fallback. Without this Django uses America/Chicago. apps.users logs TIME_ZONE_WARNING at startup.
# USE_TZ stays on, so stored timestamps and internal scheduling remain UTC.
TIME_ZONE, TIME_ZONE_WARNING = resolve_time_zone(env("ALFRED_TIME_ZONE", default=""))
USE_TZ = True


# ---------------------------------------------------------
# STATIC & MEDIA
# ---------------------------------------------------------

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "/media/"
MEDIA_ROOT = Path(env("ALFRED_MEDIA_ROOT", default=str(BASE_DIR / "media")))
# AI-18 offline speech models, fetched once by scripts/download_speech_models.py.
SPEECH_MODEL_DIR = Path(env("ALFRED_SPEECH_MODEL_DIR", default=str(BASE_DIR / "ml_models" / "speech")))
STORAGES = {
    "default": {"BACKEND": "alfred_ai.storage.PrivateFileSystemStorage"},
    "staticfiles": {"BACKEND": "alfred_ai.static_versions.ChangedOnlyCompressedStorage"},
}


# ---------------------------------------------------------
# REST FRAMEWORK
# ---------------------------------------------------------

REST_FRAMEWORK = {
    "DEFAULT_CONTENT_NEGOTIATION_CLASS": "alfred_ai.services.api_parsing.BoundedContentNegotiation",
    "DEFAULT_PARSER_CLASSES": [
        "alfred_ai.services.api_parsing.TextJSONParser",
        "rest_framework.parsers.FormParser",
        "rest_framework.parsers.MultiPartParser",
    ],
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
}

# Persistent, account-scoped Family invitation abuse protection (not global).
ALFRED_FAMILY_INVITE_THROTTLE_DIR = env("ALFRED_FAMILY_INVITE_THROTTLE_DIR", default=str(
    Path(os.environ.get("ALFRED_DATA_DIR") or BASE_DIR) / "artifacts" / "security" / "family-invites"))
ALFRED_FAMILY_INVITE_CREATE_LIMIT = env.int("ALFRED_FAMILY_INVITE_CREATE_LIMIT", default=5)
ALFRED_FAMILY_INVITE_CREATE_WINDOW_SECONDS = env.int("ALFRED_FAMILY_INVITE_CREATE_WINDOW_SECONDS", default=3600)
ALFRED_FAMILY_INVITE_ACCEPT_LIMIT = env.int("ALFRED_FAMILY_INVITE_ACCEPT_LIMIT", default=10)
ALFRED_FAMILY_INVITE_ACCEPT_WINDOW_SECONDS = env.int("ALFRED_FAMILY_INVITE_ACCEPT_WINDOW_SECONDS", default=600)

ALFRED_ABUSE_THROTTLE_DIR = env('ALFRED_ABUSE_THROTTLE_DIR', default=str(
    Path(os.environ.get('ALFRED_DATA_DIR') or BASE_DIR) / 'artifacts' / 'security' / 'runtime-limits'))
for _scope, _count, _window in (
    ('LOGIN_ACCOUNT', 10, 600), ('LOGIN_IP', 30, 600), ('LOGIN_GLOBAL', 100, 600),
    ('SIGNUP_IP', 20, 3600), ('SIGNUP_GLOBAL', 50, 3600),
    ('API_ACCOUNT', 600, 60), ('API_GLOBAL', 3000, 60),  # owner 2026-12-16: one Settings visit alone makes ~22 calls
    ('EXPENSIVE_ACCOUNT', 30, 3600), ('EXPENSIVE_GLOBAL', 120, 3600),
):
    globals()[f'ALFRED_{_scope}_LIMIT'] = env.int(f'ALFRED_{_scope}_LIMIT', default=_count)
    globals()[f'ALFRED_{_scope}_WINDOW_SECONDS'] = env.int(f'ALFRED_{_scope}_WINDOW_SECONDS', default=_window)

# Absolute upload limits are independent of Django's memory thresholds.
from .upload_config import UPLOAD_LIMIT_DEFAULTS
for _upload_setting, _upload_default in UPLOAD_LIMIT_DEFAULTS.items():
    globals()[_upload_setting] = env.int(_upload_setting, default=_upload_default)
DATA_UPLOAD_MAX_NUMBER_FILES = env.int("ALFRED_UPLOAD_FILES", default=4)
DATA_UPLOAD_MAX_NUMBER_FIELDS = env.int("ALFRED_UPLOAD_FIELDS", default=1000)
DATA_UPLOAD_MAX_MEMORY_SIZE = env.int("ALFRED_UPLOAD_FORM_BYTES", default=256 * 1024)
# Always stream files to disk: no Content-Length-dependent memory allocation.
FILE_UPLOAD_MAX_MEMORY_SIZE = 0
FILE_UPLOAD_HANDLERS = [
    "alfred_ai.services.upload_limits.BoundedUploadHandler",
    "alfred_ai.services.upload_limits.PrivateTemporaryUploadHandler",
]


# ---------------------------------------------------------
# CACHE
# ---------------------------------------------------------

REDIS_URL = env("REDIS_URL", default="")
CACHE_BACKEND = env(
    "CACHE_BACKEND",
    default="django.core.cache.backends.redis.RedisCache"
    if (not LOCAL_RUNTIME and REDIS_URL)
    else "django.core.cache.backends.locmem.LocMemCache",
)
CACHE_LOCATION = env("CACHE_LOCATION", default=REDIS_URL if (not LOCAL_RUNTIME and REDIS_URL) else "alfred-local-cache")
CACHE_KEY_PREFIX = env("CACHE_KEY_PREFIX", default="alfred")
CACHE_DEFAULT_TIMEOUT = env.int("CACHE_DEFAULT_TIMEOUT", default=300)

_require_production(
    _is_redis_cache_backend(CACHE_BACKEND),
    "Production mode requires a Redis-backed shared Django cache. Set CACHE_BACKEND and CACHE_LOCATION/REDIS_URL.",
)
_require_production(
    _is_redis_url(CACHE_LOCATION),
    "Production mode requires CACHE_LOCATION to be a redis:// or rediss:// URL.",
)

CACHES = {
    "default": {
        "BACKEND": CACHE_BACKEND,
        "LOCATION": CACHE_LOCATION,
        "KEY_PREFIX": CACHE_KEY_PREFIX,
        "TIMEOUT": CACHE_DEFAULT_TIMEOUT,
    }
}


# ---------------------------------------------------------
# CELERY FOR CONTINUOUS LEARNING
# ---------------------------------------------------------

# ---------------------------------------------
# Celery Configuration
# ---------------------------------------------
CELERY_BROKER_URL = env("CELERY_BROKER_URL", default=REDIS_URL or "redis://localhost:6379/0")
CELERY_RESULT_BACKEND = env("CELERY_RESULT_BACKEND", default=REDIS_URL or "redis://localhost:6379/0")
CELERY_TASK_ALWAYS_EAGER = env.bool("CELERY_TASK_ALWAYS_EAGER", default=False)
CELERY_TASK_EAGER_PROPAGATES = env.bool("CELERY_TASK_EAGER_PROPAGATES", default=False)

CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"

CELERY_TIMEZONE = "UTC"

_require_production(
    _is_redis_url(CELERY_BROKER_URL) and _is_redis_url(CELERY_RESULT_BACKEND),
    "Production mode requires Redis Celery broker and result backend URLs.",
)
_require_production(
    not _is_local_redis_url(CELERY_BROKER_URL) and not _is_local_redis_url(CELERY_RESULT_BACKEND),
    "Production mode cannot use localhost Redis for Celery.",
)
_require_production(
    not CELERY_TASK_ALWAYS_EAGER,
    "Production mode cannot enable CELERY_TASK_ALWAYS_EAGER.",
)

TRAVEL_PROVIDER_REQUEST_RETENTION_DAYS = env.int('TRAVEL_PROVIDER_REQUEST_RETENTION_DAYS', default=7)
TRAVEL_PROVIDER_NETWORK_RETENTION_DAYS = env.int('TRAVEL_PROVIDER_NETWORK_RETENTION_DAYS', default=90)
TRAVEL_PROVIDER_CLEANUP_BATCH_SIZE = env.int('TRAVEL_PROVIDER_CLEANUP_BATCH_SIZE', default=1000)

CELERY_BEAT_SCHEDULE = {
    "travel-request-cleanup": {
        "task": "apps.mobility.tasks.cleanup_travel_request_history",
        "schedule": timedelta(minutes=15),
    },
    "travel-research-recovery": {
        "task": "apps.mobility.tasks.resume_travel_research",
        "schedule": timedelta(minutes=2),
    },
    "alfred-nightly-training": {
        "task": "apps.ml_engine.continual.tasks.run_global_training_cycle",
        "schedule": timedelta(hours=24),
    },
    "statement-review-retry": {
        "task": "apps.expenses.tasks.retry_low_confidence_statement_uploads",
        "schedule": timedelta(minutes=20),
        "args": (3,),
    },
    "verified-intelligence-refresh": {
        "task": "apps.integrations.tasks.refresh_verified_external_intelligence",
        "schedule": timedelta(hours=6),
        "args": (75,),
    },
    "verified-intelligence-cleanup": {
        "task": "apps.integrations.tasks.cleanup_verified_external_intelligence",
        "schedule": timedelta(hours=24),
        "args": (90,),
    },
    "production-readiness-heartbeat": {
        "task": "alfred_ai.tasks.production_beat_heartbeat",
        "schedule": timedelta(minutes=5),
    },
}

ALFRED_CELERY_PROBE_TIMEOUT_SECONDS = env.int("ALFRED_CELERY_PROBE_TIMEOUT_SECONDS", default=10)
ALFRED_CELERY_BEAT_HEARTBEAT_MAX_AGE_SECONDS = env.int(
    "ALFRED_CELERY_BEAT_HEARTBEAT_MAX_AGE_SECONDS",
    default=900,
)

ALFRED_AUTO_TRAIN_ON_STARTUP = env.bool("ALFRED_AUTO_TRAIN_ON_STARTUP", default=True)
ALFRED_AUTO_TRAIN_COOLDOWN_MINUTES = env.int("ALFRED_AUTO_TRAIN_COOLDOWN_MINUTES", default=45)
ALFRED_DELETE_SOURCE_UPLOADS_AFTER_EXTRACTION = env.bool(
    "ALFRED_DELETE_SOURCE_UPLOADS_AFTER_EXTRACTION",
    default=not LOCAL_RUNTIME,
)
ALFRED_FAMILY_LINK_CODE_TTL_HOURS = env.int("ALFRED_FAMILY_LINK_CODE_TTL_HOURS", default=24)
ALFRED_MEMORY_DIR = str(Path(os.environ.get('ALFRED_DATA_DIR') or BASE_DIR) / 'artifacts' / 'private-memory-v2')
ALFRED_MEMORY_SYNC_MOCK_DIR = env('ALFRED_MEMORY_SYNC_MOCK_DIR', default='')
ALFRED_MEMORY_SYNC_PROVIDER = env('ALFRED_MEMORY_SYNC_PROVIDER', default='')
ALFRED_KNOWLEDGE_GIT_AUTHORIZED = env.bool('ALFRED_KNOWLEDGE_GIT_AUTHORIZED', default=False)
ALFRED_KNOWLEDGE_GIT_REMOTE = env('ALFRED_KNOWLEDGE_GIT_REMOTE', default='')
ALFRED_KNOWLEDGE_GIT_TOKEN = env('ALFRED_KNOWLEDGE_GIT_TOKEN', default='')
# Owner activation flag for cloud sync (SYNC-02, Cloudflare R2 only); it cannot reactivate the removed AWS provider.
ALFRED_MEMORY_CLOUD_AUTHORIZED = env.bool('ALFRED_MEMORY_CLOUD_AUTHORIZED', default=False)
# R2 bucket and API token the owner creates; keep them only in the untracked config/local.env.
ALFRED_MEMORY_R2_ACCOUNT_ID = env('ALFRED_MEMORY_R2_ACCOUNT_ID', default='')
ALFRED_MEMORY_R2_BUCKET = env('ALFRED_MEMORY_R2_BUCKET', default='')
ALFRED_MEMORY_R2_ACCESS_KEY = env('ALFRED_MEMORY_R2_ACCESS_KEY', default='')
ALFRED_MEMORY_R2_SECRET_KEY = env('ALFRED_MEMORY_R2_SECRET_KEY', default='')
ALFRED_MEMORY_R2_JURISDICTION = env('ALFRED_MEMORY_R2_JURISDICTION', default='')
# Owner activation flag for encrypted backup copies in the same R2 bucket (SYNC-11, scripts/cloud_backup.py).
ALFRED_CLOUD_BACKUP_AUTHORIZED = env.bool('ALFRED_CLOUD_BACKUP_AUTHORIZED', default=False)
# Folder holding the owner's backups; the Backup guardian bot only reads the date of the newest backup.json in it.
ALFRED_BACKUP_DIR = env('ALFRED_BACKUP_DIR', default='')
ALFRED_MEMORY_MOCK_REASONING = env.bool('ALFRED_MEMORY_MOCK_REASONING', default=False)
ALFRED_GEMINI_DEV_ENABLED = env.bool('ALFRED_GEMINI_DEV_ENABLED', default=False)
# ALFRED sets Gemini's daily limits, not each person (owner decision 2026-11-25). Tokens are counted as Google reports them;
# the USD cap matters only for a key with billing on and sits far below Google's lowest paid spend limit ($10 per 10 minutes).
ALFRED_MEMORY_REASONING_DAILY_TOKENS = env.int('ALFRED_MEMORY_REASONING_DAILY_TOKENS', default=1000000)
ALFRED_MEMORY_REASONING_DAILY_MICROUSD = env.int('ALFRED_MEMORY_REASONING_DAILY_MICROUSD', default=1000000)
# Optional cloud answers to public questions use each person's own free Gemini key (owner decision 2026-11-19; OpenAI dropped).
ALFRED_GEMINI_MODEL = env('ALFRED_GEMINI_MODEL', default='gemini-3.5-flash-lite')
ALFRED_MEMORY_OLLAMA_MODEL = env('ALFRED_MEMORY_OLLAMA_MODEL', default='qwen3.5:4b')
# Short everyday general questions go to this faster model (owner request 2026-11-20); empty sends every question to the one above.
ALFRED_QUICK_OLLAMA_MODEL = env('ALFRED_QUICK_OLLAMA_MODEL', default='qwen3.5:9b')
ALFRED_VISION_OLLAMA_MODEL = env('ALFRED_VISION_OLLAMA_MODEL', default='')  # ASSIST2-011; empty: the first installed model that can see
ALFRED_SMART_ACTIONS = env.bool('ALFRED_SMART_ACTIONS', default=True)  # 2026-12-13: freely worded commands read by the local model
# Local AI limits (owner decision 2026-11-12): configurable in config/local.env with generous defaults.
# The host must be this PC or a private LAN address; a public or cloud host is refused.
ALFRED_OLLAMA_HOST = env('ALFRED_OLLAMA_HOST', default='127.0.0.1')
ALFRED_OLLAMA_PORT = env.int('ALFRED_OLLAMA_PORT', default=11434)
# ALFRED runs its own model engine, the official standalone Ollama engine, with no separate Ollama app (owner 2026-12-03).
ALFRED_OLLAMA_ENGINE = env('ALFRED_OLLAMA_ENGINE', default=str(BASE_DIR.parent / 'engine' / 'ollama' / 'ollama.exe'))
ALFRED_OLLAMA_MODELS = env('ALFRED_OLLAMA_MODELS', default=str(Path.home() / '.ollama' / 'models'))  # models already downloaded
ALFRED_LOCAL_AI_TIMEOUT_SECONDS = env.int('ALFRED_LOCAL_AI_TIMEOUT_SECONDS', default=300)
# num_ctx is the model's own context window, capped here so a large window cannot exhaust RAM.
ALFRED_LOCAL_AI_MAX_CONTEXT_TOKENS = env.int('ALFRED_LOCAL_AI_MAX_CONTEXT_TOKENS', default=32768)
# AI speed S3: 'model=tokens,...' the owner approved from the speed test, so each model stays fully on the graphics card.
ALFRED_LOCAL_AI_CONTEXT_BY_MODEL = env('ALFRED_LOCAL_AI_CONTEXT_BY_MODEL', default='')
ALFRED_LOCAL_AI_MAX_OUTPUT_TOKENS = env.int('ALFRED_LOCAL_AI_MAX_OUTPUT_TOKENS', default=4096)
# Hidden step-by-step reasoning for hard general and travel questions: auto (detected), on (every one) or off.
# Thinking tokens come on top of the answer budget, so they stay inside the timeout above on a mid-range GPU.
ALFRED_LOCAL_AI_THINKING = env('ALFRED_LOCAL_AI_THINKING', default='auto')
ALFRED_LOCAL_AI_THINKING_TOKENS = env.int('ALFRED_LOCAL_AI_THINKING_TOKENS', default=3072)
ALFRED_DOCUMENT_KNOWLEDGE_MAX_DOCUMENTS = env.int('ALFRED_DOCUMENT_KNOWLEDGE_MAX_DOCUMENTS', default=200)
ALFRED_DOCUMENT_KNOWLEDGE_MAX_UPLOAD_BYTES = env.int('ALFRED_DOCUMENT_KNOWLEDGE_MAX_UPLOAD_BYTES', default=10 * 1024 * 1024)
ALFRED_DOCUMENT_KNOWLEDGE_MAX_TEXT_BYTES = env.int('ALFRED_DOCUMENT_KNOWLEDGE_MAX_TEXT_BYTES', default=4 * 1024 * 1024)
ALFRED_DOCUMENT_KNOWLEDGE_MAX_STORAGE_BYTES = env.int('ALFRED_DOCUMENT_KNOWLEDGE_MAX_STORAGE_BYTES', default=2 * 1024 ** 3)
# Upper bound only: copies also follow the owner's shorter Memory retention choice.
ALFRED_DOCUMENT_KNOWLEDGE_RETENTION_DAYS = env.int('ALFRED_DOCUMENT_KNOWLEDGE_RETENTION_DAYS', default=365)
ALFRED_DOCUMENT_KNOWLEDGE_RESULT_LIMIT = env.int('ALFRED_DOCUMENT_KNOWLEDGE_RESULT_LIMIT', default=24)
# DOC-07: a scanned PDF is read by local OCR in the background, up to this many pages within this many seconds.
ALFRED_DOCUMENT_KNOWLEDGE_OCR_PAGES = env.int('ALFRED_DOCUMENT_KNOWLEDGE_OCR_PAGES', default=60)
ALFRED_DOCUMENT_KNOWLEDGE_OCR_SECONDS = env.int('ALFRED_DOCUMENT_KNOWLEDGE_OCR_SECONDS', default=900)
ALFRED_MEMORY_RELEVANCE_MIN_SCORE = env.float('ALFRED_MEMORY_RELEVANCE_MIN_SCORE', default=0.20)
ALFRED_SYNTHETIC_QUALITY_ENABLED = env.bool('ALFRED_SYNTHETIC_QUALITY_ENABLED', default=False)
# Owner decision 2026-11-19 (AI-16): a weekly local search-quality check on fictional data; set false to stop it.
ALFRED_WEEKLY_QUALITY_CHECK = env.bool('ALFRED_WEEKLY_QUALITY_CHECK', default=True)
# Owner decision 2026-11-14: keep chats like a chat app, each person can delete them; set false to switch history off for everyone.
ALFRED_CONVERSATION_HISTORY_AUTHORIZED = env.bool('ALFRED_CONVERSATION_HISTORY_AUTHORIZED', default=True)
# Owner decision 2026-11-14: Ask ALFRED decides itself when a question needs the web. Off while the test suite runs,
# so tests never reach the internet; tests that check it switch it on.
ALFRED_ASSISTANT_AUTO_WEB = env.bool('ALFRED_ASSISTANT_AUTO_WEB', default=sys.argv[1:2] != ['test'])
# The Travel planner reads each message with a small local model (owner 2026-11-20); the word rules are the backup.
ALFRED_TRAVEL_LOCAL_READING = env.bool('ALFRED_TRAVEL_LOCAL_READING', default=sys.argv[1:2] != ['test'])
ALFRED_TRAVEL_READING_MODEL = env('ALFRED_TRAVEL_READING_MODEL', default='qwen3.5:9b')
ALFRED_TRAVEL_READING_SECONDS = env.int('ALFRED_TRAVEL_READING_SECONDS', default=45)
# Nightly fine-tuning from the central brain (owner approval 2026-11-20); off until a user, a base model folder and a
# separate Python with requirements-brain.txt are named in config/local.env. Nothing is downloaded automatically.
ALFRED_BRAIN_FINETUNE_USER = env('ALFRED_BRAIN_FINETUNE_USER', default='')
ALFRED_BRAIN_FINETUNE_PYTHON = env('ALFRED_BRAIN_FINETUNE_PYTHON', default='')
ALFRED_BRAIN_CONVERTER = env('ALFRED_BRAIN_CONVERTER', default='')  # llama.cpp convert_hf_to_gguf.py
ALFRED_BRAIN_BASE_MODEL_DIR = env('ALFRED_BRAIN_BASE_MODEL_DIR', default=str(BASE_DIR / 'ml_models' / 'brain-base'))
ALFRED_BRAIN_FINETUNE_MIN_EXAMPLES = env.int('ALFRED_BRAIN_FINETUNE_MIN_EXAMPLES', default=50)
# General examples mixed into each nightly run so learning the owner's trips does not cost chat skills (2026-12-18: trained
# on 450 trip and 19 other examples it fell from 90 to 86 on the scorecard). Empty turns this off.
ALFRED_BRAIN_REPLAY = env.str('ALFRED_BRAIN_REPLAY', default='')
ALFRED_BRAIN_REPLAY_COUNT = env.int('ALFRED_BRAIN_REPLAY_COUNT', default=600)
ALFRED_BRAIN_VRAM_FRACTION = env.float('ALFRED_BRAIN_VRAM_FRACTION', default=0.45)  # 0.92 for the 4B base (needs ~9.6 GB of 12)


# ---------------------------------------------------------
# LOGGING
# ---------------------------------------------------------

LOG_LEVEL = env("LOG_LEVEL", default="INFO").upper()

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "structured": {
            "format": "ts=%(asctime)s level=%(levelname)s logger=%(name)s msg=%(message)s",
            "datefmt": "%Y-%m-%dT%H:%M:%S%z",
        }
    },
    "filters": {
        "redact_routes": {
            "()": "alfred_ai.services.logging_filters.RedactRouteFilter",
        }
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "structured",
            "filters": ["redact_routes"],
        }
    },
    "root": {
        "handlers": ["console"],
        "level": LOG_LEVEL,
    },
}
