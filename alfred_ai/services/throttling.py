"""Persistent atomic rolling-window quotas, shared by invitation and runtime guards."""
from contextlib import contextmanager
import json
import logging
from math import isfinite
from pathlib import Path
from threading import Lock
import time

from diskcache import Cache
from django.core.signals import setting_changed
from django.dispatch import receiver
from django.utils import timezone

from alfred_ai.safe_cache import CacheIntegrityError, StrictDisk
from alfred_private_storage import private_directory, verify_cache_storage

logger = logging.getLogger(__name__)
# A new folder: rows written before this format are pickled, and are never opened.
STORE = "json-v1"
# Every API request passes here and a permission check costs tens of milliseconds, so a process rechecks a store only
# this often, and startup always checks. shortcut: a folder loosened, or replaced by a link or a new folder, passes
# for up to this long, which is fine while planted rows cannot run code; shorten it if the store guards more than counts.
CHECK_SECONDS = 30
_checked = {}
_open, _opening = {}, Lock()


@contextmanager
def _opened(store_path, keep_open):
    """Opening a store rewrites its settings and closing it waits for the disk: a third of a second together on this PC.
    The counts themselves stay in the store, written by each request, so other processes and the next start see them."""
    with _opening:  # the first requests of a page arrive together
        store = _open.get(store_path) if keep_open else None
        if store is None:
            store = Cache(str(store_path), disk=StrictDisk, timeout=5, eviction_policy='none', cull_limit=0)
        if keep_open:
            _open[store_path] = store
    try:
        yield store
    except BaseException:
        keep_open = False  # the next request opens it afresh
        _open.pop(store_path, None)
        raise
    finally:
        if not keep_open:
            store.close()


@receiver(setting_changed)
def _close_all(**_):
    """Tests move the store to a temporary folder, which Windows cannot delete while it is open."""
    while _open:
        _open.popitem()[1].close()


def _private_store(directory):
    store_path = Path(directory) / STORE
    last = _checked.get(store_path)
    if last is not None and time.monotonic() - last < CHECK_SECONDS and store_path.is_dir():
        return store_path
    # Refuses a location other accounts can write to, including a configured external one.
    private_directory(private_directory(Path(directory)) / STORE)
    verify_cache_storage(store_path)
    _checked[store_path] = time.monotonic()
    return store_path


def _history(store, key):
    """Return the recorded times, or None if the row is not what this code writes."""
    try:
        history = store.get(key, [])
    except CacheIntegrityError:
        return None
    valid = isinstance(history, list) and all(type(stamp) is float and isfinite(stamp) for stamp in history)
    return history if valid else None


def reserve_attempts(directory, buckets, *, keep_open=False):
    if not directory or not Path(directory).is_absolute():
        raise ValueError('Protection requires an absolute persistent directory')
    if any(limit < 1 or window < 1 for _, limit, window in buckets):
        raise ValueError('Limits must be positive')
    with _opened(_private_store(directory), keep_open) as store, store.transact():
        now = timezone.now().timestamp()
        store.expire()
        reservations, retry = [], 0
        for key, limit, window in buckets:
            key = json.dumps(key, sort_keys=True)
            history = _history(store, key)
            if history is None:
                # Fail closed for this window, and drop the row so the quota can recover.
                logger.warning('A rate limit record was unreadable and has been reset.')
                store.delete(key)
                retry = max(retry, window)
                continue
            # A time ahead of now means the clock moved back or the row is forged; counting it lets a row block forever.
            history = [stamp for stamp in history if now - window < stamp <= now]
            if len(history) >= limit:
                retry = max(retry, min(history) + window - now)
            reservations.append((key, history, window))
        if retry:
            return retry
        for key, history, window in reservations:
            store.set(key, history + [now], expire=window)
    return 0
