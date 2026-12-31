"""L3-ASSIST: "announce on the kitchen display: dinner is ready", shown and read aloud on that open wall display.

A wall display is the person's own signed-in page, so only their own announcements reach it. Which displays are open and
what was announced stay in this process's memory: a restart forgets both, and nothing is written down.
"""
from __future__ import annotations

import re
import threading
from datetime import timedelta
from uuid import uuid4

from django.utils import timezone

from .chat_reminders import ReminderError

UNNAMED = "Wall display"
OPEN_FOR = timedelta(seconds=45)  # an open display asks every 15 seconds
SHOW_FOR = timedelta(minutes=2)
NAME, WORDS = 30, 200
_lock = threading.Lock()
_open = {}  # user id -> {display's name in small letters: (name, last asked)}
_said = {}  # user id -> {display's name in small letters: announcement}

ASKED = re.compile(r"^(?:announce|broadcast)\b\s*(?P<rest>.*)$", re.I)
TELL = re.compile(r"^(?:tell|say\s+(?:on|to))\s+(?:the|my|our)\s+(?P<where>.{1,30}?)\s+display\b\s*[:,]?\s*(?:that\s+)?(?P<what>.*)$", re.I)
WHERE_FIRST = re.compile(r"^(?:on|in|to)\s+(?:the\s+)?(?P<where>[^:,]{1,40}?)(?:\s*[:,]\s*|\s+that\s+)(?P<what>.*)$", re.I)
WHERE_LAST = re.compile(r"^(?:that\s+)?(?P<what>.+?)\s+(?:on|in|to)\s+(?:the\s+)?(?P<where>[^:,]{1,40})$", re.I)


def seen(user, name):
    """An open display asked for its widgets: remember it, and give it what was announced there."""
    name = " ".join(str(name or "").split())[:NAME] or UNNAMED
    now, key = timezone.now(), name.casefold()
    with _lock:
        _open.setdefault(user.pk, {})[key] = (name, now)
        said = _said.get(user.pk, {}).get(key)
        return {"id": said["id"], "text": said["text"]} if said and now - said["at"] < SHOW_FOR else None


def displays(user):
    now = timezone.now()
    with _lock:
        rows = _open[user.pk] = {key: row for key, row in _open.get(user.pk, {}).items() if now - row[1] < OPEN_FOR}
        return {key: name for key, (name, _) in rows.items()}


def _named(where, found):
    where = re.sub(r"\s+display$", "", " ".join((where or "").split()), flags=re.I).casefold()
    return next((key for key in found if key in (where, f"{where} display")), None)


def run(user, text):
    from alfred_ai.services.live_version import bump_data_version
    tell, match = TELL.match(text), ASKED.match(text)
    if not tell and not match:
        return None
    found = displays(user)
    if not found:
        raise ReminderError("No wall display is open. Open the wall display on a signed-in tablet or screen first, and give it a name under Customise.")
    asked = tell and tell["where"]
    chosen, what = (_named(asked, found), tell["what"]) if tell else (None, match["rest"])
    if match:
        for pattern in (WHERE_FIRST, WHERE_LAST):
            if (place := pattern.match(what)) and ((key := _named(place["where"], found)) or re.search(r"\bdisplay$", place["where"], re.I)):
                chosen, asked, what = key, place["where"], place["what"]
                break
    names = ", ".join(sorted(found.values()))
    if asked and chosen is None:
        raise ReminderError(f"That display is not open now. Open now: {names}.")
    if chosen is None:
        if len(found) > 1:
            raise ReminderError(f"Say which display, like \"announce on the {min(found.values())}: dinner is ready\". Open now: {names}.")
        chosen = next(iter(found))
    what = re.sub(r"^that\s+", "", what.strip(" .,:;!\"'"), flags=re.I)
    if not what:
        raise ReminderError("Say what to announce, like \"announce dinner is ready\".")
    if len(what) > WORDS:
        raise ReminderError(f"Keep an announcement under {WORDS} characters.")
    with _lock:
        _said.setdefault(user.pk, {})[chosen] = {"id": uuid4().hex, "text": what[0].upper() + what[1:], "at": timezone.now()}
    bump_data_version(user.pk)  # the open display asks again now
    return f"Announced on {found[chosen]}: \"{what}\". It stays there for 2 minutes, and anyone near it can read or hear it."
