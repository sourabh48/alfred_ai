"""Voice notes (ALFRED 3.0: L3-VNOTE). A note spoken or typed, filed with the trip, loan, bill, thing or person it names.

The browser's recording goes through the existing offline speech-to-text and is never stored; only the words the person
saved are kept, in the "voice" part of their encrypted household list. Filing follows fixed rules, no model: one clear match
is linked, two or more are offered and nothing is guessed.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time
from uuid import uuid4

from django.utils import timezone

from . import household
from .chat_reminders import ReminderError
from .notes_folder import COMMON

LIMIT, LENGTH, REMINDER = 200, 1000, 200
# A name made only of these is too ordinary to say what a note is about: a will and "I will", a person saved as "Uncle".
ORDINARY = COMMON | set("trip loan bill thing may mrs miss sir madam uncle aunt aunty auntie bhai didi doctor".split())
WORD_ENDS = re.compile(r"[^\w\u0900-\u0963\u0966-\u0dff]+")  # Indian vowel signs belong to the word

_NOTE = r"(?:quick\s+|new\s+|voice\s+)*note\b"
# "Make a note for my landlord" asks for a letter, not for a voice note.
TAKE = re.compile(rf"^(?:(?:take|make)\s+(?:(?:a|another)\s+)?{_NOTE}(?!\s+(?:for|to)\s+(?:my|the|our|an?|his|her|their)\b)|(?:(?:add|save|write)\s+(?:a|another)\s+)?{_NOTE}(?=\s*:)|note\s+down\b)"
                  r"\s*[:,.\u2013-]*\s*(?:(?:that|saying|of)\b\s*[:,]?\s*)?(?P<text>.*)$", re.I)
ASK = re.compile(r"^(?:what\s+(?:did|have)\s+i\s+(?:note|noted)(?:\s+down)?|(?P<voice>(?:what(?:'s|\s+is|\s+are|\s+do)\s+|find\s+|show\s+(?:me\s+)?|read\s+(?:me\s+)?)(?:my\s+)?voice\s+notes?(?:\s+say)?))"
                 r"\s+(?:about|on|for)\s+(?P<what>.{2,80})$", re.I)


def _plain(text):
    """The words in small letters without a plural s, a space on both sides, so that "in" finds only whole names."""
    return f" {' '.join(word for word in (part.removesuffix('s') for part in WORD_ENDS.split(text.casefold())) if word)} "


def _targets(user, data):
    """{ref: what a note can be linked to}, with the names that point to it."""
    from apps.loans.models import Loan
    from apps.mobility.models import TravelPlan
    found = {}

    def add(ref, kind, name, url, *names):
        clear = {_plain(said) for said in (name, *names) if len(said) > 1 and any(map(str.isalpha, said)) and not set(said.casefold().split()) <= ORDINARY}
        found[ref] = {"kind": kind, "label": f"{kind}: {name}", "url": url, "names": clear}

    for plan in TravelPlan.objects.filter(user=user).only("id", "title", "destination"):
        place = plan.destination or ""
        add(f"trip:{plan.pk}", "Trip", plan.title, "/mobility/", place, place.split(",")[0].strip())
    for loan in Loan.objects.filter(user=user).only("id", "lender", "loan_type", "status"):
        kind = loan.get_loan_type_display()
        add(f"loan:{loan.pk}", "Loan", f"{loan.lender or 'Lender not recorded'} ({kind})", "/loans/", loan.lender, kind if loan.loan_type != "other" else "")
        if loan.status not in ("active", "foreclosure_pending"):
            found[f"loan:{loan.pk}"]["names"] = set()  # a finished loan can still be chosen, but is not suggested
    for key, row in data["bills"].items():
        if isinstance(row, dict) and row.get("name"):
            add(f"bill:{key}", "Bill", str(row["name"]), "/bills/")
    for key, row in data["things"].items():
        add(f"thing:{key}", "Thing", row["name"], household.URL)
    for row in data["money"].values():  # one person can have several entries
        first = row["person"].split()[0]
        add(f"person:{row['person'].casefold()}", "Person", row["person"], household.URL, first if len(first) > 2 else "")
    return found


def _matches(text, targets):
    said = _plain(text)
    return [ref for ref, target in targets.items() if any(name in said for name in target["names"])]


def _save(data, targets, text, link, identity=None):
    rows = data["voice"]
    text = household._text(text, LENGTH, "Note", required=True)
    if identity is None and len(rows) >= LIMIT:
        raise ReminderError(f"You can keep up to {LIMIT} voice notes. Remove one first.")
    if link == "auto" and len(found := _matches(text, targets)) == 1:
        link = found[0]
    old = rows.get(identity)
    if link not in ("", "auto") and link not in targets and not (old and old["link"] == link):
        raise ReminderError("Choose one of your own trips, loans, bills, things or people.")
    row = rows[identity or uuid4().hex[:12]] = {"text": text, "link": link, "at": old["at"] if old and old["text"] == text else timezone.now().isoformat(timespec="microseconds")}
    return row


def change(user, action, fields, revision):
    """One change from the page. link is a ref, "" for none, or "auto" to file it by the names in the text."""
    if not isinstance(fields, dict) or type(revision) is not int:
        raise ReminderError("Use the notes form's own fields.")
    fields = dict(fields)
    if action == "remind":
        return _remind(user, fields)
    with household.editing(user, revision) as data:
        identity, rows = fields.pop("id", None), data["voice"]
        if identity is not None and (not isinstance(identity, str) or identity not in rows):
            raise ReminderError("That note is no longer in your list.")
        if action == "remove_note" and identity and not fields:
            del rows[identity]
        elif action == "link_note" and identity and set(fields) == {"link"}:
            _save(data, _targets(user, data), rows[identity]["text"], fields["link"], identity)
        elif action == "save_note" and set(fields) == {"text", "link"}:
            _save(data, _targets(user, data), fields["text"], fields["link"], identity)
        else:
            raise ReminderError("Use the notes form's own fields.")


def _remind(user, fields):
    """The reviewed reminder form: with a time it rings on this PC, without one it shows on Home that day."""
    from . import activity_log, chat_reminders, everyday
    if set(fields) != {"text", "on", "at"}:
        raise ReminderError("Use the reminder form's own fields.")
    text, day = household._text(fields["text"], REMINDER, "Reminder", required=True), date.fromisoformat(household._day(fields["on"], "Remind me on", required=True))
    if fields["at"]:
        try:
            clock = time.fromisoformat(fields["at"])
        except (TypeError, ValueError):
            raise ReminderError("Time: choose a time.") from None
        moment = timezone.make_aware(datetime.combine(day, clock.replace(tzinfo=None)))
        if moment <= timezone.now():
            raise ReminderError("That time has already passed.")
        everyday._save(user, {"kind": "alarm", "text": text, "at": everyday._utc(moment), "time": None, "days": [], "reminder": True})
    else:
        if day < timezone.localdate():
            raise ReminderError("That date has already passed.")
        chat_reminders.apply(user, "add_reminder", {"text": text, "due": day.isoformat(), "monthly_day": None}, timezone.localdate())
    activity_log.add(user, f"Reminder saved: {text}", "you asked")


def _reminder(note):
    """What the reminder form starts with. "Tomorrow" counts from the day the note was written; a time that is over is left out."""
    from . import chat_reminders, everyday
    written, blank = timezone.localtime(datetime.fromisoformat(note["at"])), {"text": note["text"][:REMINDER], "on": "", "at": ""}
    try:
        if when := everyday._when(note["text"], written, alarm=False):
            moment, days, rest = when
            local, text = timezone.localtime(moment), everyday._label(rest)
            return blank if days or not text or moment <= timezone.now() else {"text": text, "on": f"{local:%Y-%m-%d}", "at": f"{local:%H:%M}"}
        found = chat_reminders.propose(None, f"remind me to {note['text']}", written.date())["fields"]
        return blank if found["monthly_day"] or found["due"] < timezone.localdate().isoformat() else {"text": found["text"], "on": found["due"], "at": ""}
    except (ValueError, OverflowError):  # "in 9999999999 hours": one odd note must not close the page
        return blank


def page(user, today):
    data = household.load(user)
    targets = _targets(user, data)
    shown = {ref: {"ref": ref, **{name: target[name] for name in ("kind", "label", "url")}} for ref, target in targets.items()}
    notes = []
    for key, row in sorted(data["voice"].items(), key=lambda pair: pair[1]["at"], reverse=True):
        link = None if row["link"] in ("", "auto") else shown.get(row["link"]) or {"ref": row["link"], "kind": "", "label": "Something you have since removed", "url": ""}
        notes.append({"id": key, "text": row["text"], "at": row["at"], "link": link, "remind": _reminder(row),
                      "offers": [shown[ref] for ref in _matches(row["text"], targets)] if row["link"] == "auto" else []})
    return {"revision": data["revision"], "notes": notes, "targets": list(shown.values())}


def run(user, text):
    """"Take a note: ..." and "what did I note about the plumber?" in chat, or None for any other sentence."""
    from . import everyday
    if not isinstance(text, str):
        return None
    if match := TAKE.match(everyday.LEAD.sub("", " ".join(text.split()))):
        if not match["text"].strip(" .!?"):
            raise ReminderError("Say the note in one go, like \"take a note: the plumber comes on Friday\".")
        with household.editing(user) as data:
            targets = _targets(user, data)
            row = _save(data, targets, match["text"], "auto")
        if row["link"] != "auto":
            return f"Noted, and linked to {targets[row['link']]['label']}."
        offers = [targets[ref]["label"] for ref in _matches(row["text"], targets)]
        return f"Noted. It could be about {' or '.join(offers)}: choose on your Voice notes page." if offers else "Noted. It is on your Voice notes page."
    if not (match := ASK.match(everyday._command(text))):
        return None
    wanted = set(_plain(" ".join(word for word in match["what"].split() if word.casefold() not in COMMON)).split())
    data = household.load(user)
    targets = _targets(user, data) if data["voice"] else {}
    found = [row for row in sorted(data["voice"].values(), key=lambda row: row["at"], reverse=True)
             if wanted and wanted <= set(_plain(f"{row['text']} {targets.get(row['link'], {}).get('label', '')}").split())]
    if not found:  # "what did I note" may still be about the person's notes folder
        return f"You have no voice note about {match['what']}." if match["voice"] else None
    said = " ".join(f"On {timezone.localtime(datetime.fromisoformat(row['at'])):%d %b %Y} you noted: \"{row['text']}\"" for row in found[:3])
    return said + (f" {len(found) - 3} more on your Voice notes page." if len(found) > 3 else "")
