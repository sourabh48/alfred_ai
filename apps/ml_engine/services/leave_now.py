"""When to leave (ALFRED 3.0: L3-LEAVE): "Leave in 10 minutes; take an umbrella", for calendar events that have a place.

Off until the person turns it on and types where they start from; no device is ever located. The start and the event's place go to
Google for the travel time and to nobody else. The start is kept in the encrypted vault, the day's answers encrypted in the
cache, and the notification on a device names neither the event nor the place.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone as utc_timezone
from time import monotonic

from django.core.cache import cache
from django.utils import timezone

from alfred_ai.services import google_sync, personal_keys
from alfred_ai.services.live_version import bump_data_version

from .chat_reminders import ReminderError
from .household import _text, editing, load

LOGGER = logging.getLogger(__name__)
MODES = {"car": "by car", "motorbike": "by motorbike", "walk": "on foot", "transit": "by public transport"}
AHEAD = timedelta(hours=12)
WARN = timedelta(minutes=10)
EVENTS = 6
LEFT_OUT = 100
ONLINE = ("http://", "https://", "zoom", "microsoft teams", "google meet", "online")
RAIN_MM = 1
_times = {}  # (start, place, mode, arrival) -> (good until, minutes or None); this process's memory only


def _minutes(start, place, mode, begins):
    """Whole minutes, or None when Google gave none or the limit for now is used up. Asked again after an hour, a failure after ten minutes."""
    from alfred_ai.services.trip_mode import _call
    from apps.mobility.services.travel.providers.routing import GoogleTravelTime
    arrival = begins.astimezone(utc_timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if mode == "transit" else ""
    key, now = (start, place, mode, arrival), monotonic()
    for old in [old for old, (until, _) in list(_times.items()) if until <= now]:
        _times.pop(old, None)
    kept = _times.get(key)
    if kept is None:
        provider, asked = GoogleTravelTime(), {"origin": start, "destination": place, "mode": mode, "arrival": arrival}
        found = _call(provider, lambda: provider.normalize(provider.fetch(asked)[0], asked)["minutes"], key="leave")
        kept = _times[key] = (now + (600 if found is None else 3600), found)
    return kept[1]


def _rain(user):
    """(city, whether an umbrella is worth it) for today, or None when there is no forecast."""
    from alfred_ai.services.daily_digest import weather
    try:
        found = weather(user)
    except Exception as problem:  # the travel time stands without it
        LOGGER.warning("The forecast could not be read for leave times (%s)", type(problem).__name__)
        return None
    return (found["city"], found["rain_mm"] >= RAIN_MM) if found["ok"] else None


def look(user, now=None):
    """The events of the next twelve hours that have a place, with when to leave. Asks Google, so never from Home."""
    now, kept = timezone.localtime(now), load(user)["leave"]
    if not kept.get("on"):
        return []
    with personal_keys.acting_for(user):
        events = [event for event in google_sync.calendar_events(user, now.date(), 2) if not event["all_day"] and now < event["begins"] <= now + AHEAD
                  and event["place"] and not event["place"].lower().startswith(ONLINE)][:EVENTS]
        rain, rows = _rain(user) if events else None, []
        for event in events:
            off = event["id"] in kept.get("off", [])
            minutes = None if off else _minutes(kept["start"], event["place"], kept["mode"], event["begins"])
            rows.append({"id": event["id"], "title": event["title"], "place": event["place"], "begins": event["begins"].isoformat(), "off": off, "minutes": minutes, "mode": kept["mode"],
                         "city": rain[0] if rain else "", "umbrella": bool(rain and rain[1] and event["begins"].date() == now.date()), "forecast": rain is not None})
    _keep(user, rows)
    return rows


def _key(user):
    return f"alfred:leave:{user.pk}"


def _kept(user):
    from apps.integrations.models import _decrypt_token
    try:
        return json.loads(_decrypt_token(cache.get(_key(user)) or "") or "[]")
    except ValueError:
        return []


def _keep(user, rows):
    from apps.integrations.models import _encrypt_token
    if rows != _kept(user):  # another encryption of the same words is not a change
        cache.set(_key(user), _encrypt_token(json.dumps(rows)), 24 * 3600)
        bump_data_version(user.pk)


def _say(row):
    """(title, detail, day) of one event, in words that stay true while the page is open."""
    begins = timezone.localtime(datetime.fromisoformat(row["begins"]))
    rain = f" Rain is forecast in {row['city']}: take an umbrella." if row["umbrella"] else "" if row["forecast"] else " The forecast could not be read."
    if row["minutes"] is None:
        return f"{row['title']} at {begins:%H:%M}: travel time not known", f"Google gave no travel time to {row['place']}. Check the route yourself.{rain}", begins.date()
    leave = begins - timedelta(minutes=row["minutes"])
    how = f"{row['minutes']} minute{'' if row['minutes'] == 1 else 's'} {MODES[row['mode']]}" + (", without traffic" if row["mode"] in ("car", "motorbike") else "")
    return f"Leave by {leave:%H:%M} for {row['title']} at {begins:%H:%M}", f"{how}, from the start you typed.{rain}", begins.date()


def items(user, now=None):
    """Home's rows, from what was last worked out: nothing is asked here."""
    now, found = timezone.localtime(now), []
    for row in _kept(user):
        if row["off"] or datetime.fromisoformat(row["begins"]) <= now:
            continue
        title, detail, day = _say(row)
        found.append({"id": f"leave:{row['id']}:{day.isoformat()}", "title": title, "detail": detail, "url": "/settings/#leaveNow"})
    return found


def _tell(user, rows, now):
    from alfred_ai.services import web_push
    sent = 0
    for row in rows:
        begins = datetime.fromisoformat(row["begins"])
        if row["minutes"] is None or row["off"] or begins - timedelta(minutes=row["minutes"]) - WARN > now:
            continue
        if not cache.add(f"alfred:leave-told:{user.pk}:{row['id']}:{row['begins']}", 1, 24 * 3600):
            continue
        left = int((begins - timedelta(minutes=row["minutes"]) - now).total_seconds() // 60)
        when = f"Leave in {left} minute{'' if left == 1 else 's'}" if left > 0 else "Time to leave"
        traffic = " The travel time leaves out traffic, so go earlier if roads are busy." if row["mode"] in ("car", "motorbike") else ""
        sent += web_push.send(user, when + ("; take an umbrella" if row["umbrella"] else ""), f"For your event at {timezone.localtime(begins):%H:%M}.{traffic} Open ALFRED for the details.", "/", urgent=True)
    return sent


def sweep(now=None):
    """Every minute in the background, for the people who turned it on."""
    from django.contrib.auth import get_user_model
    sent = 0
    for user in get_user_model().objects.filter(is_active=True):
        try:
            sent += _tell(user, look(user, now), now or timezone.now())
        except google_sync.SyncError:  # Settings says the same with its reason
            continue
        except Exception as problem:  # one person's fault never stops the next; the type only, a message could name a place
            LOGGER.warning("Leave times could not be worked out (%s)", type(problem).__name__)
    return sent


def page(user, today):
    data = load(user)
    kept, problem, rows = data["leave"], "", []
    if kept.get("on"):
        if not google_sync.status(user)["reads_calendar"]:
            problem = "Allow ALFRED to read your Google Calendar first, in the section above."
        else:
            try:
                rows = look(user)
            except google_sync.SyncError as error:
                problem = str(error)
            if not problem and not personal_keys.get("TRAVEL_GOOGLE_MAPS_API_KEY"):
                problem = "Add your Google Maps key under AI and keys to know the travel time."
    return {"revision": data["revision"], "on": bool(kept.get("on")), "start": kept.get("start", ""), "mode": kept.get("mode", "car"), "modes": MODES, "problem": problem,
            "events": [{"id": row["id"], "off": row["off"], **dict(zip(("title", "detail"), _say(row)[:2] if not row["off"] else (f"{row['title']} at {timezone.localtime(datetime.fromisoformat(row['begins'])):%H:%M}", "Left out by you.")))}
                       for row in rows]}


def change(user, action, fields, revision):
    if not isinstance(fields, dict) or type(revision) is not int:
        raise ReminderError("Use the form's own fields.")
    if action == "save" and set(fields) == {"on", "start", "mode"} and type(fields["on"]) is bool and isinstance(fields["mode"], str) and fields["mode"] in MODES:
        start = _text(fields["start"], 200, "Where you start from", required=fields["on"])
        with editing(user, revision) as data:
            data["leave"] = {"on": fields["on"], "start": start, "mode": fields["mode"], "off": data["leave"].get("off", [])}
    elif action == "event" and set(fields) == {"id", "off"} and type(fields["off"]) is bool and isinstance(fields["id"], str) and 0 < len(fields["id"]) <= 120:
        with editing(user, revision) as data:
            off = [event for event in data["leave"].get("off", []) if event != fields["id"]] + ([fields["id"]] if fields["off"] else [])
            data["leave"]["off"] = off[-LEFT_OUT:]
    else:
        raise ReminderError("Use the form's own fields.")
    cache.delete(_key(user))  # worked out again from the new choices, by the page or within a minute
    bump_data_version(user.pk)
