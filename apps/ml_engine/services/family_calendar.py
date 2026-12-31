"""Family calendar (ALFRED 3.0: L3-FAMCAL): the week ahead of everyone linked, on the Family page and the wall display.

Nobody's calendar shows until that person chooses it, for themselves and the people they are linked with on the Family page,
with its titles or only as "Busy". An event Google marks private is only ever "Busy". Unlinking ends it at once. The choice is kept in
each person's own encrypted vault; the events are read when a page asks and never stored.
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta

from django.utils import timezone

from alfred_ai.services import google_sync
from alfred_ai.services.live_version import bump_data_version

from .chat_reminders import ReminderError
from .household import _text, editing, load

LOGGER = logging.getLogger(__name__)
SOURCES = {"google": "My main Google Calendar", "trips": "My trips and bookings in ALFRED"}
SHOW = {"": "Not shown", "busy": "Only that I am busy", "titles": "With titles"}
OTHERS = 5
DAYS = 7
ADDRESS = re.compile(r"[A-Za-z0-9._%+#-]{1,150}@[A-Za-z0-9.-]{3,100}")


def _trips(user, today):
    """The trips and bookings ALFRED already sends to the person's phone calendar. Job follow-ups and research dates stay out."""
    zone, found = timezone.get_current_timezone(), []
    for key, item in google_sync.events(user, today).items():
        if not key.startswith(("trip-", "booking-")):
            continue
        if "dateTime" in item["start"]:
            begins, ends = (timezone.make_aware(datetime.fromisoformat(item[side]["dateTime"]), zone) for side in ("start", "end"))
        else:
            begins, ends = date.fromisoformat(item["start"]["date"]), date.fromisoformat(item["end"]["date"]) - timedelta(days=1)
        found.append({"id": key, "title": item["summary"], "begins": begins, "ends": ends, "all_day": "date" in item["start"], "private": False, "place": item.get("location", "")})
    return found


def _day(moment):
    return moment.date() if isinstance(moment, datetime) else moment


def _rows(event, who, show, now):
    """The event as one row on its first day still ahead, or None when it is over or beyond the week."""
    today, begins, ends = now.date(), event["begins"], event["ends"] or event["begins"]
    if _day(begins) >= today + timedelta(days=DAYS) or (_day(ends) < today if event["all_day"] else ends < now):
        return None
    last = f"until {_day(ends).day} {_day(ends):%b}"
    if event["all_day"]:
        when = "All day" + (f", {last}" if ends > max(begins, today) else "")
    else:
        when = f"{begins:%H:%M}" + (f" to {ends:%H:%M}" if event["ends"] and ends.date() == begins.date() else f", {last}" if ends.date() > begins.date() else "")
    busy = show == "busy" or event["private"]
    return {"on": max(_day(begins), today).isoformat(), "at": "" if event["all_day"] or begins.date() < today else f"{begins:%H:%M}", "when": when,
            "who": who, "title": "Busy" if busy else event["title"], "busy": busy}


def _people(user):
    """[(account, name)]: the person, then everyone linked with them, by the name their link shares."""
    from apps.family.services import _safe_user_summary, accepted_family_links_for_user
    found = {user.pk: (user, "You")}
    for link in accepted_family_links_for_user(user).select_related("created_by", "linked_user").order_by("id"):
        other = link.linked_user if link.created_by_id == user.pk else link.created_by
        if other and other.is_active:
            found.setdefault(other.pk, (other, _safe_user_summary(other)["display_name"] if link.share_profile_summary else "Family member"))
    return list(found.values())


def week(user, now=None):
    """(rows in time order, problems). One calendar that cannot be read is named and never hides another."""
    now = timezone.localtime(now)
    rows, problems = [], []
    for person, name in _people(user):
        whose = "Your" if person == user else f"{name}'s"
        try:
            chosen = load(person)["calendar"]
        except (RuntimeError, OSError):
            problems.append(f"{whose} calendar choices could not be read just now.")
            continue
        shows = chosen.get("shows", {})
        wanted = [(shows[source], source, "") for source in SOURCES if shows.get(source)]
        wanted += [(other["show"], "other", other["address"]) for other in chosen.get("others", []) if other["show"]]
        if any(source != "trips" for _, source, _ in wanted) and not google_sync.status(person)["reads_calendar"]:
            problems.append(f"{whose} Google Calendar is not connected. " + ("Allow it in Settings, under Phone calendar and tasks." if person == user else "They can allow it in their Settings."))
            wanted = [row for row in wanted if row[1] == "trips"]
        for show, source, address in wanted:
            try:
                events = _trips(person, now.date()) if source == "trips" else google_sync.calendar_events(person, now.date(), DAYS, address or "primary")
            except Exception as problem:  # the type only: a message could repeat private words
                LOGGER.warning("A family calendar could not be read (%s)", type(problem).__name__)
                problems.append(f"{whose} calendar could not be read just now." if source != "other" else f"One of {whose.lower() if person == user else whose} other calendars could not be read. Check its address.")
                continue
            rows += filter(None, (_rows(event, name, show, now) for event in events))
    return sorted(rows, key=lambda row: (row["on"], row["at"], row["who"], row["title"])), problems


def page(user, today):
    data, (rows, problems) = load(user), week(user)
    kept = data["calendar"]
    return {"revision": data["revision"], "sources": SOURCES, "show": SHOW, "most": OTHERS, "linked": len(_people(user)) - 1,
            "shows": {source: kept.get("shows", {}).get(source, "") for source in SOURCES}, "others": kept.get("others", []), "rows": rows, "problems": problems}


def change(user, action, fields, revision):
    if action != "save" or not isinstance(fields, dict) or type(revision) is not int or set(fields) != {"shows", "others"} \
            or not isinstance(fields["shows"], dict) or set(fields["shows"]) != set(SOURCES) or any(show not in SHOW for show in fields["shows"].values() if isinstance(show, str)) \
            or not all(isinstance(show, str) for show in fields["shows"].values()) or not isinstance(fields["others"], list):
        raise ReminderError("Use the calendar form's own fields.")
    if len(fields["others"]) > OTHERS:
        raise ReminderError(f"Up to {OTHERS} other calendars.")
    others = []
    for other in fields["others"]:
        if not isinstance(other, dict) or set(other) != {"name", "address", "show"} or not isinstance(other["show"], str) or other["show"] not in SHOW:
            raise ReminderError("Use the calendar form's own fields.")
        address = _text(other["address"], 250, "Calendar address", required=True)
        if not ADDRESS.fullmatch(address):
            raise ReminderError("Paste the calendar's address from Google Calendar: open that calendar's settings and copy its Calendar ID, like name@group.calendar.google.com.")
        others.append({"name": _text(other["name"], 60, "Calendar name", required=True), "address": address, "show": other["show"]})
    with editing(user, revision) as data:
        data["calendar"] = {"shows": dict(fields["shows"]), "others": others}
    for person, _ in _people(user):
        bump_data_version(person.pk)  # a linked person's open display follows the change too
