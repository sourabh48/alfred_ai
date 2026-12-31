"""Wall display (ALFRED 3.0: L3-DISPLAY, L3-WIDGET): what the full-screen page for a tablet or second screen may show.

A guest can read a wall. So until the person asks for details this answers only with words from the fixed list below, dates,
counts, the trip's destination and public holidays. Text from a record, a chat or the household list is left out here, on the
server, because nobody can tell from it whether it names money, a lender, an employer, an illness or a person. A new kind of
item is hidden until it is added to GUEST_WORDS. Every item comes from the services Home already uses; reading changes nothing.
"""
from __future__ import annotations

import logging

from django.core.cache import cache
from django.utils import timezone

from .home_today import next_trip, when

LOGGER = logging.getLogger(__name__)
GUEST_WORDS = {"outage": "Planned cut", "leave": "Time to leave for an event", "doc": "Vehicle paper", "service": "Vehicle service", "travel": "Trip step", "reminder": "Reminder", "thing": "Household date", "list": "From your home lists", "bill": "Bill", "low": "Food running low", "best": "Food to use soon",
               "unread": "Something could not be read"}  # item kind -> what a guest reads instead of the item
SHOWN = 5
HOLIDAY_SECONDS = 12 * 3600


def _today(user, today, details, groups):
    """One half of Home's list, each item once: what needs the person now, or what is coming up."""
    from alfred_ai.views import today_list
    from .currency import money_text
    found = today_list(user)
    rows, private, alike = [], 0, {}
    for row in found["rows"] + found["more"]:
        kind = "unread" if row["key"] == "reminder:unreadable" else row["key"].split(":")[0]
        if row["group"] not in groups or kind == "trip":  # the trip has its own card
            continue
        if details:
            text = f"You have spent {money_text(row['spent'])} of {money_text(row['limit'])}: {row['title']}." if row.get("spent") is not None else row["title"]
            rows.append({"text": text, "why": row["why"], "tone": row["tone"]})
        elif kind in GUEST_WORDS:
            said = (GUEST_WORDS[kind], when(row["day"], today)[1] if row["day"] else "", row["tone"])
            alike[said] = alike.get(said, 0) + 1
        else:
            private += 1
    rows += [{"text": f"{text} ({count})" if count > 1 else text, "why": why, "tone": tone} for (text, why, tone), count in alike.items()]
    return {"rows": rows[:SHOWN], "more": max(len(rows) - SHOWN, 0), "private": private}


def _trip(user, today, details):
    trip = next_trip(user, today)
    if not trip:
        return {"trip": None}
    # A title is the person's own words; the destination is a place on the map.
    return {"trip": {"place": (trip.title if details else "") or trip.destination or "Your next trip", "on": trip.start_date.isoformat(),
                     "days": (trip.start_date - today).days}}


def _alarms(user, today, details):
    from apps.ml_engine.services.chat_reminders import listing_raw
    from apps.ml_engine.services.everyday import describe
    rows = sorted((row for row in listing_raw(user).values() if row["kind"] in ("alarm", "timer")), key=lambda row: row["at"])
    return {"rows": [{**dict(zip(("text", "why"), describe(row, words=details))), "at": row["at"], "timer": row["kind"] == "timer"} for row in rows[:SHOWN]],
            "more": max(len(rows) - SHOWN, 0)}


def _lists(user, today, details):
    from apps.ml_engine.services.chat_reminders import listing_raw
    rows = sorted((row for row in listing_raw(user).values() if row["kind"] == "list"), key=lambda row: row.get("created", ""))
    lists = []
    for name, label in (("shopping", "Shopping"), ("to-do", "To do")):
        items = [row["text"] for row in rows if row["list"] == name]
        lists.append({"label": label, "count": len(items), "items": items[:8] if details else []})
    return {"lists": lists}


def _briefing(user, today, details):
    from .briefing import build
    # Every line is about the person's own records, so a guest gets none and nothing is read for them.
    return {"lines": [{"section": line["section"], "text": line["text"]} for line in build(user, today)] if details else None}


def _holidays(user, today, details):
    from apps.mobility.services.travel.trip_tools import holidays
    rows, source = [], ""
    for year in (today.year, today.year + 1):
        key = f"alfred:wall-holidays:{user.pk}:{year}"
        try:
            found = cache.get(key) or holidays(year=year, user=user)
        except ValueError as problem:  # its own plain reason, such as "Connect Google ..."
            if rows:
                break
            return {"error": "Set this PC's time zone in Windows to see your country's holidays." if str(problem) == "Choose a country." else str(problem)}
        cache.set(key, found, HOLIDAY_SECONDS)
        source = found["attribution"]
        rows += [{"text": day.get("english") or day["name"], "on": day["date"]} for day in found["holidays"] if day["national"] and day["date"] >= today.isoformat()]
        if len(rows) >= 3:
            break
    return {"rows": rows[:3], "source": source}


def _frame(user, today, details):
    from apps.ml_engine.services.photo_frame import shown
    return {"photos": shown(user)}  # marked for this frame by the person, so a guest may see them; no caption or place comes along


def _family(user, today, details):
    """L3-FAMCAL: a guest learns when somebody in the family is busy, not who or why."""
    from apps.ml_engine.services.family_calendar import week
    found, problems = week(user)
    rows = [{"text": f"{row['who']}: {row['title']}" if details else "Busy", "on": row["on"], "when": row["when"]} for row in found]
    if not details:  # two people busy at one time read as one line
        rows = [row for index, row in enumerate(rows) if row not in rows[:index]]
    return {"rows": rows[:SHOWN], "more": max(len(rows) - SHOWN, 0), "problem": bool(problems)}


PARTS = {"today": lambda user, today, details: _today(user, today, details, ("ok", "overdue", "today", "check")),
         "soon": lambda user, today, details: _today(user, today, details, ("soon",)),
         "trip": _trip, "alarms": _alarms, "lists": _lists, "briefing": _briefing, "holidays": _holidays, "family": _family, "frame": _frame}


def read(user, wanted, details=False) -> dict:
    """The asked-for widgets, each read on its own so one failure never blanks another."""
    today, parts = timezone.localdate(), {}
    for name in PARTS:
        if name not in wanted:
            continue
        try:
            parts[name] = PARTS[name](user, today, details)
        except Exception as problem:  # the type only: a message could repeat private words
            LOGGER.warning("Wall display part %s could not be read (%s)", name, type(problem).__name__)
            parts[name] = {"error": "This could not be read just now. Your records are unchanged."}
    return parts
