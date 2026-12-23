"""Small readings of settings and saved values that several services share."""
from pathlib import Path

from django.conf import settings


def project_path(value):
    """An absolute path as it is; any other inside the project folder."""
    return Path(settings.BASE_DIR) / value


def as_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def as_bool(value):
    return value if isinstance(value, bool) else str(value or "").strip().lower() in {"1", "true", "yes", "ok", "ready", "passed"}
