"""L3-ASSIST: "what's next today", answered from the person's own calendar, alarms, trips and dates, with no model.

Read only and never stored. A part that cannot be read, or a calendar that is not connected, is said in the answer.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime

from django.utils import timezone

LOGGER = logging.getLogger(__name__)
LATER = 3
_DAY = r"(?:today|this\s+(?:morning|afternoon|evening)|tonight)"
_MINE = r"(?:(?:event|appointment|meeting|thing)s?)"
ASKED = re.compile(rf"^(?:what(?:'s|\s+is|\s+comes)\s+(?:(?:up|coming\s+up|on|left)\s+)?(?:next\s+)?(?:for\s+me\s+)?(?:for\s+|on\s+my\s+(?:calendar|schedule|agenda)\s+)?{_DAY}"
                   rf"|what(?:'s|\s+is)\s+next\s+(?:on\s+my\s+(?:calendar|schedule|agenda|day)|in\s+my\s+day)"
                   rf"|what(?:'s|\s+is)\s+my\s+(?:next\s+{_MINE}(?:\s+{_DAY})?|(?:day|schedule|agenda)(?:\s+(?:look\s+)?like)?(?:\s+{_DAY})?)"
                   rf"|when(?:'s|\s+is)\s+my\s+next\s+{_MINE}(?:\s+{_DAY})?"
                   rf"|what\s+do\s+i\s+have\s+(?:(?:on|next|left|planned)\s+)?{_DAY})$", re.I)
ONLY_EVENTS = re.compile(r"\bnext\s+(?:event|appointment|meeting)s?\b", re.I)
JUST_THE_DATE = re.compile(r"^what(?:'s|\s+is)\s+today$", re.I)  # instant_answers.py says the date


def _timed(user, today):
    """[(begins, ends, all day, words)] of today's calendar events, trips and bookings, with what could not be read."""
    from alfred_ai.services import google_sync
    from .family_calendar import _trips
    found, notes = [], []
    if not google_sync.status(user)["reads_calendar"]:
        notes.append("Your Google Calendar is not connected, so its events are not counted.")
        readers = [("trips", _trips)]
    else:
        readers = [("Google Calendar", google_sync.calendar_events), ("trips", _trips)]
    for name, reader in readers:
        try:
            found += [(row["begins"], row["ends"], row["all_day"], row["title"]) for row in reader(user, today)]
        except Exception as problem:  # the type only: a message could repeat private words
            LOGGER.warning("The day ahead could not read %s (%s)", name, type(problem).__name__)
            notes.append(f"Your {name} could not be read just now.")
    return found, notes


def _alarms(user, now):
    from .chat_reminders import listing_raw
    from .everyday import describe
    rows = [row for row in listing_raw(user).values() if row["kind"] == "alarm" and not row.get("missed")]  # a running timer is not a plan
    return [(timezone.localtime(datetime.fromisoformat(row["at"])), None, False, describe(row, now)[0]) for row in rows]


def _due(user, today):
    """What Home lists for today, by title. The trip and the time to leave are left out: the calendar part has them."""
    from alfred_ai.services.home_today import _sources, due_day
    titles, notes = [], []
    for name, reader in _sources():
        if name in ("When to leave", "Your next trip"):
            continue
        try:
            titles += [item["title"] for item in reader(user, today) if due_day(item["id"]) == today]
        except Exception as problem:
            LOGGER.warning("The day ahead could not read %s (%s)", name, type(problem).__name__)
            notes.append(f"{name} could not be read just now.")
    return list(dict.fromkeys(titles)), notes


def run(user, text, now):
    if not ASKED.match(text) or JUST_THE_DATE.match(text):
        return None
    from .everyday import _span, spoken
    today, only_events = now.date(), ONLY_EVENTS.search(text)
    events, notes = _timed(user, today)
    due, more_notes = ([], []) if only_events else _due(user, today)
    alarms = [] if only_events else _alarms(user, now)
    day = lambda moment: moment.date() if isinstance(moment, datetime) else moment
    whole = [words for begins, ends, all_day, words in events if all_day and day(begins) <= today <= day(ends or begins)]
    timed = sorted((row for row in events + alarms if not row[2]), key=lambda row: (row[0], row[3]))
    on_now = [row for row in timed if row[1] and row[0] <= now < row[1]]
    ahead = [row for row in timed if row[0] > now and row[0].date() == today]
    said = [f"Now, until {spoken(ends)}: {words}." for _, ends, _, words in on_now]
    if ahead:
        begins, _, _, words = ahead[0]
        minutes = (begins - now).total_seconds() // 60
        said.append(f"Next: {words} at {spoken(begins)}, " + (f"in {_span(begins - now.replace(second=0, microsecond=0))}." if minutes >= 1 else "in less than a minute."))
        if later := ahead[1:]:
            said.append("Then: " + "; ".join(f"{words} at {spoken(begins)}" for begins, _, _, words in later[:LATER])
                        + (f"; and {len(later) - LATER} more" if len(later) > LATER else "") + ".")
    if whole:
        said.append(f"All day: {'; '.join(whole)}.")
    if due:
        said.append(f"Due today: {'; '.join(due[:5])}" + (f"; and {len(due) - 5} more" if len(due) > 5 else "") + ".")
    return " ".join([*(said or ["No more events today." if only_events else "Nothing more is planned for today."]), *notes, *more_notes])
