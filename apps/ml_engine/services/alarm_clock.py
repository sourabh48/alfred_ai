"""Rings the alarms and timers of everyday.py on this PC, inside ALFRED's web process.

One thread keeps what is due in memory and reads the vault again after a change, or every 30 seconds. When something is due
it loops Windows' own alarm sound, brings the ALFRED window forward (never over a full-screen game), notifies the person's
devices, and shows Stop and Snooze on every open page. It rings for at most ten minutes. An alarm whose time passed while
ALFRED was off is shown as missed, never dropped silently. Windows is asked to wake a sleeping PC for the next one.
"""
from __future__ import annotations

import logging
import os
import threading
from datetime import datetime, time, timedelta
from pathlib import Path

from django.utils import timezone

logger = logging.getLogger(__name__)
RING_FOR = timedelta(minutes=10)
LATE_BY = timedelta(minutes=2)  # room for the PC to wake up; past this an alarm is said to be missed, not rung late
CHECK_SECONDS = 30  # also bounds how late it rings after the PC wakes: waits do not count time asleep
_lock = threading.RLock()
_woken = threading.Event()
_stopping = threading.Event()
_waiting = {}  # user id -> {item id: item}
_ringing = {}  # user id -> {item id: when it started}
_stale = set()  # user ids whose items must be read again
_open_window = None
_wake_handle = None
_sounding = False


def changed(user):
    """The person's items changed: read them again now, and let their open pages know."""
    from alfred_ai.services.live_version import bump_data_version
    with _lock:
        _stale.add(user.pk)
    bump_data_version(user.pk)
    _woken.set()


def _read(user):
    from .chat_reminders import listing_raw
    rows = {key: row for key, row in listing_raw(user).items() if row["kind"] in ("alarm", "timer") and not row.get("missed")}
    with _lock:
        _waiting[user.pk] = rows
        live = {key: at for key, at in _ringing.get(user.pk, {}).items() if key in rows}  # cancelled while ringing
        _ringing.pop(user.pk, None)
        if live:
            _ringing[user.pk] = live


def ringing(user):
    with _lock:
        rows = _waiting.get(user.pk, {})
        return [{"id": key, **rows[key]} for key in _ringing.get(user.pk, {}) if key in rows]


def next_due(user):
    with _lock:
        times = [row["at"] for key, row in _waiting.get(user.pk, {}).items() if key not in _ringing.get(user.pk, {})]
    return min(times, default=None)


def _finish(user, keys, *, missed=False, snooze=None):
    """Settle items that rang: a repeating one moves to its next time, a one-off one goes, or stays marked as missed."""
    from .chat_reminders import editing
    from .everyday import _utc, next_at
    now = timezone.localtime()
    with editing(user) as items:
        for key in keys:
            row = items.get(key)
            if row is None:
                continue
            if snooze:
                row["at"] = _utc(now + snooze)
            elif row["days"]:
                row["at"] = _utc(next_at(time.fromisoformat(row["time"]), row["days"], now))
            elif missed:
                row["missed"] = True
            else:
                del items[key]
    with _lock:
        for key in keys:
            _ringing.get(user.pk, {}).pop(key, None)
        if not _ringing.get(user.pk):
            _ringing.pop(user.pk, None)
    _read(user)
    changed(user)
    _sound()


def stop(user):
    keys = [row["id"] for row in ringing(user)]
    if keys:
        _finish(user, keys)
    return len(keys)


def snooze(user, length):
    keys = [row["id"] for row in ringing(user)]
    if keys:
        _finish(user, keys, snooze=length)
    return len(keys)


def _sound():
    """Loop Windows' alarm sound while anything rings, and keep the PC awake for it."""
    global _sounding
    with _lock:
        wanted = bool(_ringing)
        if wanted == _sounding or os.name != "nt":
            return
        _sounding = wanted
    import winsound
    try:
        if not wanted:
            winsound.PlaySound(None, 0)
            return
        file = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Media" / "Alarm01.wav"
        name, kind = (str(file), winsound.SND_FILENAME) if file.is_file() else ("SystemExclamation", winsound.SND_ALIAS)
        winsound.PlaySound(name, kind | winsound.SND_LOOP | winsound.SND_ASYNC)
    except RuntimeError:
        logger.warning("The alarm sound could not play.")


def _tell(user, title, body):
    from alfred_ai.services import web_push
    try:
        web_push.send(user, title, body, "/ai/insights/#chatReminders", urgent=True)
    except Exception as exc:  # the sound on this PC does not depend on it
        logger.warning("An alarm notification was not sent (%s).", type(exc).__name__)


def _announce(user, rows):
    from .everyday import describe
    from .speech import wake_paused
    if _open_window and not wake_paused():
        try:
            _open_window()
        except Exception as exc:
            logger.warning("The ALFRED window did not open for an alarm (%s).", type(exc).__name__)
    for row in rows:
        name, _ = describe(row)
        _tell(user, "Timer finished" if row["kind"] == "timer" else "Reminder" if row["reminder"] else "Alarm", name)


def tick(now=None):
    """Start, end or miss whatever is due; returns when the next one is due (aware), or None."""
    from django.contrib.auth import get_user_model
    from alfred_ai.services.live_version import bump_data_version
    now = now or timezone.now()
    following = []
    for user in get_user_model().objects.filter(is_active=True):
        with _lock:
            fresh = user.pk in _waiting and user.pk not in _stale
            _stale.discard(user.pk)
        if not fresh:
            _read(user)
        with _lock:
            rows, started = dict(_waiting[user.pk]), dict(_ringing.get(user.pk, {}))
        begin, late = [], []
        for key, row in rows.items():
            at = datetime.fromisoformat(row["at"])
            if key in started:
                if now - started[key] >= RING_FOR:
                    late.append(key)
            elif now - at >= LATE_BY:
                late.append(key)
            elif at <= now:
                begin.append(key)
            else:
                following.append(at)
        if begin:
            with _lock:
                _ringing.setdefault(user.pk, {}).update(dict.fromkeys(begin, now))
            _sound()
            bump_data_version(user.pk)
            threading.Thread(target=_announce, args=(user, [rows[key] for key in begin]), name="alfred-alarm-notice", daemon=True).start()
        if late:
            from .everyday import describe
            missed = [describe(rows[key] | {"missed": True}) for key in late]
            _finish(user, late, missed=True)
            for name, when in missed:
                _tell(user, f"Missed: {name}", when)
    return min(following, default=None)


def _arm_wake(at):
    """Ask Windows to wake a sleeping PC for the next alarm. A shut-down PC cannot be woken."""
    global _wake_handle
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateWaitableTimerW.restype = wintypes.HANDLE
    kernel32.SetWaitableTimer.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_longlong), wintypes.LONG, ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL]
    kernel32.CancelWaitableTimer.argtypes = [wintypes.HANDLE]
    _wake_handle = _wake_handle or kernel32.CreateWaitableTimerW(None, True, None)
    if not _wake_handle:
        return False
    if at is None:
        return bool(kernel32.CancelWaitableTimer(_wake_handle))
    due = ctypes.c_longlong(int((at.timestamp() + 11644473600) * 10_000_000))  # UTC as Windows counts it: 100 ns since 1601
    ctypes.set_last_error(0)
    return bool(kernel32.SetWaitableTimer(_wake_handle, ctypes.byref(due), 0, None, None, True)) and ctypes.get_last_error() == 0


def _keep_awake(on):
    if os.name == "nt":  # a PC woken by a timer goes back to sleep after about two minutes unless something asks it not to
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if on else 0x80000000)


def _run():
    from django.db import close_old_connections
    armed, read_at = None, None
    while not _stopping.is_set():
        due = None
        try:
            close_old_connections()
            now = timezone.now()
            if read_at is None or now - read_at >= timedelta(seconds=CHECK_SECONDS):  # a restore or another process may have changed them
                read_at = now
                with _lock:
                    _stale.update(_waiting)
            due = tick(now)
            if due != armed:
                _arm_wake(due)
                armed = due
            _keep_awake(bool(_ringing))
        except Exception:  # a busy vault or database is tried again; the alarm must outlive one bad read
            logger.exception("The alarm clock could not check what is due.")
        finally:
            close_old_connections()
        wait = CHECK_SECONDS if due is None else min(max((due - timezone.now()).total_seconds(), 0.05), CHECK_SECONDS)
        _woken.wait(wait if not _ringing else min(wait, 5))
        _woken.clear()


def start(open_window=None):
    """Called once by the native app after its web server is up."""
    global _open_window
    _open_window = open_window
    _stopping.clear()
    thread = threading.Thread(target=_run, name="alfred-alarm-clock", daemon=True)
    thread.start()
    return thread


def close():
    _stopping.set()
    _woken.set()
    with _lock:
        _ringing.clear()
    _sound()
