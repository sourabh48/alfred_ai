"""Planned power and water cuts (ALFRED 3.0: L3-OUTAGE), as the person adds them or pastes the utility's notice.

ALFRED does not watch any utility's site: the person saves the page's own link and opens it. The cuts live in the encrypted
household list; Home and the briefing show one from a week before until its day is over. A pasted notice is read by fixed
rules on this PC and only fills in the form.
"""
from __future__ import annotations

import re
from datetime import date, time, timedelta
from urllib.parse import urlsplit
from uuid import uuid4

from .bills import _DATE, _printed_date
from .chat_reminders import ReminderError
from .household import _day, _text, editing, load
from .task_bots import _item

URL = "/bills/#outages"
KINDS = {"power": "Power", "water": "Water"}
FIELDS = {"kind", "on", "from", "to", "area", "note"}
LIMIT = 60
KEPT = timedelta(days=30)
_CLOCK = r"(\d{1,2})(?:[:.](\d{2}))?\s*(a\.?m\.?|p\.?m\.?|noon|hrs?|hours)?"
_TIMES = re.compile(rf"(?<![\d/.-]){_CLOCK}\s*(?:to|till|until|and|-|–)\s*{_CLOCK}(?![\d/-])", re.I)
_WORDS = {"power": r"power|electric\w*|supply\s+interruption|load\s*shedding|feeder|sub-?station|\bkv\b", "water": r"water|pipeline|cauvery\s+supply|jal\b"}


def _hour(value, name):
    if value == "":
        return ""
    try:
        if isinstance(value, str) and re.fullmatch(r"\d{2}:\d{2}", value):
            return time.fromisoformat(value).strftime("%H:%M")
    except ValueError:
        pass
    raise ReminderError(f"{name}: choose a time.")


def _cut(fields):
    if set(fields) != FIELDS or not isinstance(fields["kind"], str) or fields["kind"] not in KINDS:
        raise ReminderError("Use the form's own fields.")
    row = {"kind": fields["kind"], "on": _day(fields["on"], "Day", required=True), "from": _hour(fields["from"], "From"), "to": _hour(fields["to"], "To"),
           "area": _text(fields["area"], 120, "Area"), "note": _text(fields["note"], 300, "Note")}
    if row["to"] and not row["from"]:
        raise ReminderError("Give the start time too, or leave both empty.")
    return row


def _link(value, kind):
    link = _text(value, 300, f"{KINDS[kind]} page")
    if link:
        try:
            parts = urlsplit(link)
            fine = parts.scheme == "https" and "." in (parts.hostname or "") and not parts.username and not re.search(r"[\s<>\"']", link)
        except ValueError:
            fine = False
        if not fine:
            raise ReminderError(f"{KINDS[kind]} page: paste the full address, starting with https://.")
    return link


def change(user, action, fields, revision):
    if not isinstance(fields, dict) or type(revision) is not int:
        raise ReminderError("Use the form's own fields.")
    fields = dict(fields)
    with editing(user, revision) as data:
        kept = data["outages"]
        cuts = kept.setdefault("cuts", {})
        if action == "links" and set(fields) == set(KINDS):
            kept["links"] = {kind: _link(fields[kind], kind) for kind in KINDS}
        elif action == "save":
            identity = fields.pop("id", None)
            if identity is not None and (not isinstance(identity, str) or identity not in cuts):
                raise ReminderError("That cut is no longer in your list.")
            row = _cut(fields)
            from django.utils import timezone
            old = (timezone.localdate() - KEPT).isoformat()
            for key in [key for key, cut in cuts.items() if cut["on"] < old]:
                del cuts[key]
            if identity is None and len(cuts) >= LIMIT:
                raise ReminderError(f"This list holds up to {LIMIT} cuts. Remove one first.")
            cuts[identity or uuid4().hex[:12]] = row
        elif action == "remove" and set(fields) == {"id"} and isinstance(fields["id"], str) and fields["id"] in cuts:
            del cuts[fields["id"]]
        else:
            raise ReminderError("Use the form's own fields.")


def _when(row):
    return f"{row['from']} to {row['to']}" if row["to"] else f"from {row['from']}" if row["from"] else "time not given"


def page(user, today):
    data = load(user)
    kept = data["outages"]
    rows = [{"id": key, **row, "when": _when(row), "title": f"{KINDS[row['kind']]} cut", "days": (date.fromisoformat(row["on"]) - today).days} for key, row in kept.get("cuts", {}).items()]
    return {"revision": data["revision"], "links": {kind: kept.get("links", {}).get(kind, "") for kind in KINDS},
            "cuts": sorted((row for row in rows if row["days"] >= 0), key=lambda row: (row["on"], row["from"]))}


def due_items(user, today, days=7):
    """The cuts of the next week, for Home, the briefing and the weekly review."""
    items = []
    for key, row in sorted(load(user)["outages"].get("cuts", {}).items(), key=lambda pair: (pair[1]["on"], pair[1]["from"])):
        if today.isoformat() <= row["on"] <= (today + timedelta(days=days)).isoformat():
            care = "Charge phones and lights before it." if row["kind"] == "power" else "Store water before it."
            items.append(_item(f"outage:{key}:{row['on']}", f"Planned {row['kind']} cut on {date.fromisoformat(row['on']):%d %b}, {_when(row)}",
                               " ".join(part for part in (f"{row['area']}." if row["area"] else "", row["note"], care) if part), URL))
    return items


def _clock(hour, minute, half):
    hour, minute, half = int(hour), int(minute or 0), (half or "").lower().replace(".", "")
    if half in ("am", "pm", "noon"):
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if half in ("pm", "noon") else 0)
    return time(hour, minute) if hour < 24 and minute < 60 else None


def _times(text):
    """{("10:00", "17:00")} as printed. Hours without am, pm, minutes or "hrs" are not a time: "5 to 6 areas"."""
    found = set()
    for match in _TIMES.finditer(text):
        a, am, ahalf, b, bm, bhalf = match.groups()
        if not (ahalf or bhalf or (am and bm)):
            continue
        end = _clock(b, bm, bhalf)
        start = _clock(a, am, ahalf)
        if not ahalf and bhalf and bhalf.lower().replace(".", "") in ("am", "pm"):  # "10 to 5 pm" starts in the morning, "2 to 5 pm" does not
            same = _clock(a, am, bhalf)
            start = same if same and end and same < end else start
        if start and end and start != end:
            found.add((start.strftime("%H:%M"), end.strftime("%H:%M")))
    return found


def read(text, today):
    """The form's fields as far as the notice says them clearly, and what is still for the person to fill in."""
    if not isinstance(text, str) or not text.strip():
        raise ReminderError("Paste the notice first.")
    text = text[:20000]
    kinds = [kind for kind, words in _WORDS.items() if re.search(words, text, re.I)]
    days = {day for raw in re.findall(_DATE, text, re.I) if (day := _printed_date(raw)) and today <= day <= today + timedelta(days=60)}
    if not days and re.search(r"\btomorrow\b", text, re.I):
        days = {today + timedelta(days=1)}
    times = _times(re.sub(_DATE, " ", text, flags=re.I))
    begins, ends = next(iter(times)) if len(times) == 1 else ("", "")
    missing = [name for name, known in (("which supply", len(kinds) == 1), ("the day", len(days) == 1), ("the time", len(times) == 1)) if not known]
    return {"fields": {"kind": kinds[0] if len(kinds) == 1 else "", "on": next(iter(days)).isoformat() if len(days) == 1 else "", "from": begins, "to": ends}, "missing": missing}
