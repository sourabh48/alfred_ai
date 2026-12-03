"""One lane for the local AI (AI speed S6, owner 2026-12-03): live chat first, then alerts and the briefing, then background.

Every call to the local model enters the lane at its thread's level. A call waits while a higher level is using the model,
and background work also waits until the owner has been quiet for a few seconds, so a bulk job never slows a chat
answer. Waiting is bounded: a call never waits past its own deadline. Huey jobs are marked by the worker process in
alfred_native.py; chats happen in the app process, so chat activity is shared through the cache both processes use.
"""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager

CHAT, ALERTS, BACKGROUND = 0, 1, 2
QUIET_SECONDS = 20  # background starts this long after the owner's last chat answer
LONGEST_WAIT = 120
STALE_SECONDS = 600  # a chat count left by a crashed app process stops counting after this
KEY = "ai-lane:chat"
_state = threading.local()
_active = [0, 0, 0]  # calls running now at each level
_last_chat = [0.0]
_changed = threading.Condition()


def level() -> int:
    return getattr(_state, "level", CHAT)  # a web request is the owner waiting


@contextmanager
def marked(value: int):
    """Run the block (a Huey job) at this level."""
    before, _state.level = getattr(_state, "level", None), value
    try:
        yield
    finally:
        if before is None:
            del _state.level
        else:
            _state.level = before


def begin_job(value: int) -> None:
    _state.level = value


def end_job() -> None:
    _state.__dict__.pop("level", None)


def _shared_chat() -> tuple[int, float]:
    """(chats running, seconds since the last change) in any ALFRED process."""
    from django.core.cache import cache
    try:
        found = cache.get(KEY) or {}
        active, at = int(found.get("active", 0)), float(found.get("at", 0))
    except Exception:
        return 0, 1e9
    age = time.time() - at
    return (active if age < STALE_SECONDS else 0), age


def _publish() -> None:
    from django.core.cache import cache
    try:
        cache.set(KEY, {"active": _active[CHAT], "at": time.time()}, timeout=STALE_SECONDS)
    except Exception:
        pass  # without the cache the lane only orders this process's own calls


def _blocked(mine: int) -> bool:
    if any(_active[higher] for higher in range(mine)):
        return True
    active, age = _shared_chat()
    if active:
        return True
    return mine == BACKGROUND and min(age, time.monotonic() - _last_chat[0]) < QUIET_SECONDS


@contextmanager
def turn(deadline: float | None = None):
    """Hold the model for one call at this thread's level, after waiting for any higher level (bounded)."""
    mine = level()
    with _changed:
        if mine != CHAT:
            limit = time.monotonic() + LONGEST_WAIT
            if deadline is not None:
                limit = min(limit, deadline - 5)
            while _blocked(mine) and time.monotonic() < limit:
                _changed.wait(min(1.0, max(0.01, limit - time.monotonic())))
        _active[mine] += 1
        if mine == CHAT:
            _publish()
    try:
        yield
    finally:
        with _changed:
            _active[mine] -= 1
            if mine == CHAT:
                _last_chat[0] = time.monotonic()
                _publish()
            _changed.notify_all()


def busy() -> dict:
    return {"chat": _active[CHAT], "alerts": _active[ALERTS], "background": _active[BACKGROUND]}
