"""Phone sync through Google Calendar and Google Tasks (owner decision 2026-11-18: "Calendar + Tasks").

One way, ALFRED to Google: trips, bookings, career follow-ups and research review dates become events in a separate
"ALFRED" calendar that ALFRED creates (the calendar.app.created permission cannot see any other calendar), and trip
reminders and saved packing lists become tasks in an "ALFRED" task list. Amounts, balances and notes never leave this
PC. The refresh token is kept encrypted under ALFRED's data folder, and Disconnect revokes it at Google.

The same consent also asks to read public calendars (read-only), so a country Nager.Date does not cover, such as
India, gets its public holidays from Google's holiday calendar (owner decision 2026-11-19). Only the country leaves.

Reading the person's own calendar is a separate, later consent (ASSIST2-003; owner 2026-12-17, "build the missing pieces"):
with calendar.events.readonly, today's events from their main calendar join the briefing. They are read when the briefing
is built and never stored.
"""
from __future__ import annotations

import hashlib
import json
import os
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from alfred_ai.services import private_files, public_http
from alfred_ai.services.public_http import PublicHTTPError

REQUIRED = "https://www.googleapis.com/auth/calendar.app.created https://www.googleapis.com/auth/tasks"
HOLIDAY_SCOPE = "https://www.googleapis.com/auth/calendar.events.public.readonly"
SCOPES = f"{REQUIRED} {HOLIDAY_SCOPE}"
READ_SCOPE = "https://www.googleapis.com/auth/calendar.events.readonly"
CALENDAR, TASKS = "https://www.googleapis.com/calendar/v3", "https://tasks.googleapis.com/tasks/v1"
TOKEN_URL = "https://oauth2.googleapis.com/token"
NAME, LIMIT, PAST_DAYS, AHEAD_DAYS = "ALFRED", 400, 30, 400
OK = (200, 201, 204, 404, 410)


class SyncError(Exception):
    """A message safe to show the owner."""


def _folder() -> Path:
    return Path(os.environ.get("ALFRED_DATA_DIR") or settings.BASE_DIR) / "artifacts" / "google-sync"


def _path(user) -> Path:
    return _folder() / f"user-{user.pk}.json"


@contextmanager
def _locked(user, turn="", seconds=10):
    """The web server and the worker both change this file. turn: "sync", held while one of them talks to Google."""
    _folder().mkdir(parents=True, exist_ok=True)
    try:
        with private_files.locked(_folder() / f"user-{user.pk}{turn}.lock", seconds):
            yield
    except TimeoutError:
        raise SyncError("ALFRED is using its Google connection right now. Try again in a minute.") from None


def _load(user, *, change=False) -> dict | None:
    """None when nothing is connected. change: read to be written back, so a file that cannot be read stops the change."""
    try:
        text = private_files.read_text(_path(user))
    except OSError:
        if change:
            raise SyncError("ALFRED could not read its Google connection just now. Try again in a minute.") from None
        return None
    try:
        return json.loads(text) if text is not None else None
    except ValueError:
        if change:
            private_files.set_aside(_path(user))
        return None


def _store(user, data: dict) -> None:
    _path(user).parent.mkdir(parents=True, exist_ok=True)
    private_files.replace_text(_path(user), json.dumps(data))


PROGRESS = ("calendar_id", "tasklist_id", "events", "tasks", "last_sync", "last_error")


def _keep(user, data: dict) -> None:
    """Save what a sync has done so far, unless the person disconnected or chose another account while it ran."""
    with _locked(user):
        now = _load(user, change=True)
        if not now or not now.get("refresh") or now.get("email") != data.get("email"):
            raise SyncError("The Google connection was changed while ALFRED was syncing, so it stopped.")
        _store(user, {**now, **{key: data[key] for key in PROGRESS if key in data}})


def status(user) -> dict:
    from alfred_ai.services import social_login

    data = _load(user) or {}
    return {"available": "google" in {p["id"] for p in social_login.configured()}, "connected": bool(data.get("refresh")),
            "account": data.get("email", ""), "last_sync": data.get("last_sync"), "last_error": data.get("last_error", ""),
            "events": len(data.get("events", {})), "tasks": len(data.get("tasks", {})), "holidays": bool(data.get("holidays")),
            "reads_calendar": bool(data.get("refresh") and data.get("reads"))}


def connect(user, identity: dict, refresh_token: str | None, scope: str) -> None:
    from apps.integrations.models import _encrypt_token

    granted = set((scope or "").split())
    if not refresh_token:
        raise SyncError("Google did not give ALFRED lasting access. Remove ALFRED at myaccount.google.com/permissions and connect again.")
    if not set(REQUIRED.split()) <= granted:
        raise SyncError("Tick both Google Calendar and Google Tasks on Google's screen so ALFRED can sync them.")
    _calendars.clear()
    with _locked(user):
        old = _load(user, change=True) or {}
        _store(user, {**old, "email": identity["email"], "refresh": _encrypt_token(refresh_token), "last_error": "",
                      "holidays": HOLIDAY_SCOPE in granted, "reads": READ_SCOPE in granted})


# shortcut: Google's older holiday calendar names are known here only for India; other countries use the two-letter name.
HOLIDAY_CALENDARS = {"IN": ("in", "indian")}


def public_holidays(user, country: str, year: int) -> dict:
    """Public holidays from Google's holiday calendar for a country, read with the owner's connected Google account."""
    from urllib.parse import quote, urlencode

    data = _load(user) or {}
    if not data.get("refresh") or not data.get("holidays"):
        raise SyncError("Connect Google under Settings > Phone calendar and tasks to read this country's public holidays from Google.")
    token = _access(data)
    window = urlencode({"timeMin": f"{year}-01-01T00:00:00Z", "timeMax": f"{year + 1}-01-01T00:00:00Z",
                        "singleEvents": "true", "orderBy": "startTime", "maxResults": 250})
    for name in HOLIDAY_CALENDARS.get(country, (country.lower(),)):
        calendar = quote(f"en.{name}#holiday@group.v.calendar.google.com", safe="")
        status_code, body = _call(token, "GET", f"{CALENDAR}/calendars/{calendar}/events?{window}")
        if status_code == 200:
            break
    else:
        raise SyncError(f"Google has no public holiday calendar for {country}.")
    holidays = []
    for event in body.get("items") or []:
        day = str((event.get("start") or {}).get("date") or "")
        if len(day) == 10 and day.startswith(str(year)):
            kind = str(event.get("description") or "").strip()[:60]
            holidays.append({"date": day, "name": str(event.get("summary") or "")[:120], "english": "",
                             "national": kind.lower().startswith("public holiday"), "kind": kind, "regions": []})
    if not holidays:
        raise SyncError(f"Google lists no public holidays for {country} in {year}.")
    return {"holidays": holidays, "long_weekends": long_weekends(h["date"] for h in holidays if h["national"])}


def long_weekends(days) -> list:
    """A public holiday next to a weekend: Monday or Friday gives three days off, Tuesday or Thursday four with one leave day."""
    found = []
    for day in sorted({date.fromisoformat(d) for d in days}):
        weekday = day.weekday()
        if weekday in (0, 1):  # Saturday before to the holiday
            start, leave = day - timedelta(days=weekday + 2), [day - timedelta(days=1)] if weekday == 1 else []
            end = day
        elif weekday in (3, 4):  # holiday to the Sunday after
            start, end, leave = day, day + timedelta(days=6 - weekday), [day + timedelta(days=1)] if weekday == 3 else []
        else:
            continue
        found.append({"start": start.isoformat(), "end": end.isoformat(), "days": (end - start).days + 1,
                      "leave_days": [d.isoformat() for d in leave]})
    return found


def _access(data: dict) -> str:
    from alfred_ai.services.social_login import _client
    from apps.integrations.models import _decrypt_token

    client_id, secret = _client("google")
    try:
        token = public_http.request("POST", TOKEN_URL, headers={"Accept": "application/json"}, data={
            "grant_type": "refresh_token", "refresh_token": _decrypt_token(data["refresh"]),
            "client_id": client_id, "client_secret": secret}).json()
    except PublicHTTPError as exc:
        raise SyncError("Google refused ALFRED's access; connect again in Settings." if exc.refused
                        else "Could not reach Google. ALFRED will try again later.") from None
    if not token.get("access_token"):
        raise SyncError("Google refused ALFRED's access; connect again in Settings.")
    return token["access_token"]


def _call(token, method, url, body=None):
    response = public_http.request(method, url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                                   json_body=body, accepted_statuses=OK)
    return response.status, (response.json() if response.status not in (204, 404, 410) else {})


# ---- what goes to the phone ----------------------------------------------------------------------------------------

def _digest(item) -> str:
    return hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()[:20]


def _all_day(start: date, end: date | None = None) -> dict:
    return {"start": {"date": start.isoformat()}, "end": {"date": ((end or start) + timedelta(days=1)).isoformat()}}


def events(user, today: date) -> dict:
    from apps.career.models import CareerJobAnalysis
    from apps.career.services.application_tracker import follow_up_status
    from apps.investments.models import ResearchDecision
    from apps.mobility.models import TravelPlan
    from apps.mobility.services.travel import trip_tools

    low, high, zone = today - timedelta(days=PAST_DAYS), today + timedelta(days=AHEAD_DAYS), str(settings.TIME_ZONE)
    found = {}
    plans = TravelPlan.objects.filter(user=user, start_date__isnull=False, end_date__gte=low, start_date__lte=high) \
        .exclude(status__in=("draft", "researching", "suggestions_ready", "cancelled"))
    for plan in plans:
        found[f"trip-{plan.pk}"] = {"summary": f"Trip: {plan.title}", "location": plan.destination or "",
                                    **_all_day(plan.start_date, plan.end_date or plan.start_date)}
        for booking in trip_tools.state(user, plan)["bookings"]:
            if not booking.get("start"):
                continue
            details = [f"Confirmation {booking['confirmation']}" if booking.get("confirmation") else "",
                       f"Booked with {booking['provider']}" if booking.get("provider") else "", f"Trip: {plan.title}"]
            event = {"summary": f"{booking['kind'].title()}: {booking['title']}", "location": booking.get("place", ""),
                     "description": "\n".join(d for d in details if d)}
            if "T" in booking["start"]:
                end = booking.get("end") if "T" in (booking.get("end") or "") else \
                    (datetime.fromisoformat(booking["start"]) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
                event.update(start={"dateTime": f"{booking['start']}:00", "timeZone": zone}, end={"dateTime": f"{end}:00", "timeZone": zone})
            else:
                event.update(_all_day(date.fromisoformat(booking["start"]), date.fromisoformat(booking["end"][:10]) if booking.get("end") else None))
            found[f"booking-{plan.pk}-{booking['id']}"] = event
    for analysis in CareerJobAnalysis.objects.filter(user=user).order_by("-updated_at")[:300]:
        payload = analysis.extracted_payload if isinstance(analysis.extracted_payload, dict) else {}
        if not payload.get("application"):
            continue
        due = follow_up_status(payload["application"], today=today)
        if due["status"] in ("due", "upcoming") and due["due_on"]:
            on = max(date.fromisoformat(due["due_on"]), today)  # an overdue follow-up shows today, not in the past
            if on <= high:
                found[f"follow-up-{analysis.pk}"] = {"summary": f"Follow up: {analysis.company or 'application'}"
                                                                f"{f' ({analysis.job_title})' if analysis.job_title else ''}", **_all_day(on)}
    for decision in ResearchDecision.objects.filter(user=user, settled_on__isnull=True, review_on__gte=low, review_on__lte=high):
        found[f"review-{decision.pk}"] = {"summary": f"Research review: {decision.instrument}", **_all_day(decision.review_on)}
    return dict(list(found.items())[:LIMIT])


CALENDAR_SECONDS = 300
_calendars = {}  # (user, account, calendar, first day, days) -> (good until, events or the reason); this process's memory only


def calendar_events(user, first: date, days=1, calendar="primary") -> list[dict]:
    """The person's own events from a day on, in time order: {id, title, begins, ends, all_day, private, place}. Nothing is written
    to disk; an open page asks again and again, so an answer serves for five minutes. [] without the reading permission."""
    from time import monotonic
    from urllib.parse import quote, urlencode
    data = _load(user) or {}
    if not data.get("refresh") or not data.get("reads"):
        return []
    key, now = (user.pk, data.get("email"), calendar, first, days), monotonic()
    for old in [old for old, (until, _) in list(_calendars.items()) if until <= now]:
        _calendars.pop(old, None)
    kept = _calendars.get(key)
    if kept is None:
        zone = timezone.get_current_timezone()
        start = timezone.make_aware(datetime.combine(first, datetime.min.time()), zone)
        window = urlencode({"timeMin": start.isoformat(), "timeMax": timezone.make_aware(datetime.combine(first + timedelta(days=days), datetime.min.time()), zone).isoformat(),
                            "singleEvents": "true", "orderBy": "startTime", "maxResults": 20 * days, "fields": "items(id,status,summary,location,visibility,start,end)"})
        try:
            status_code, body = _call(_access(data), "GET", f"{CALENDAR}/calendars/{quote(calendar, safe='')}/events?{window}")
            found = ("Google Calendar did not answer; connect again in Settings if this repeats." if status_code != 200
                     else [_event(event, zone) for event in body.get("items") or [] if isinstance(event, dict) and event.get("status") != "cancelled"])
        except PublicHTTPError:
            found = "Could not reach Google Calendar just now."
        except SyncError as error:
            found = str(error)
        kept = _calendars[key] = (now + (60 if isinstance(found, str) else CALENDAR_SECONDS), found)
    found = kept[1]
    if isinstance(found, str):
        raise SyncError(found)
    return [dict(event) for event in found]


def _event(event, zone):
    begins, ends = event.get("start") or {}, event.get("end") or {}
    if begins.get("dateTime"):
        moments = [timezone.localtime(datetime.fromisoformat(part["dateTime"]), zone) if part.get("dateTime") else None for part in (begins, ends)]
    else:  # Google's last day of an all-day event is the day after it
        moments = [date.fromisoformat(begins["date"]), date.fromisoformat(ends["date"]) - timedelta(days=1) if ends.get("date") else None]
    return {"id": str(event.get("id", ""))[:120], "title": str(event.get("summary") or "Busy")[:160], "begins": moments[0], "ends": moments[1],
            "all_day": not begins.get("dateTime"), "private": event.get("visibility") in ("private", "confidential"), "place": str(event.get("location") or "").strip()[:200]}


def today_in_calendar(user, today: date) -> list[dict]:
    """ASSIST2-003: today's events from the person's main Google Calendar, as briefing items; nothing is kept."""
    items = []
    for event in calendar_events(user, today):
        first, last = event["begins"], event["ends"]
        when = "All day" if event["all_day"] else f"{first:%H:%M}" + (f" to {last:%H:%M}" if last and last.date() == first.date() else "")
        items.append({"id": f"gcal:{event['id']}", "title": event["title"], "detail": when, "url": "/settings/#settingsGoogleSync"})
    return items


def tasks(user, today: date) -> dict:
    from apps.mobility.models import TravelPlan
    from apps.mobility.services.travel.packing import KEY as PACKING
    from apps.mobility.services.travel.reminders import KEY as REMINDERS

    found = {}
    for plan in TravelPlan.objects.filter(user=user, end_date__gte=today).exclude(status__in=("cancelled", "completed")):
        state = plan.planning_state if isinstance(plan.planning_state, dict) else {}
        due = f"{(plan.start_date - timedelta(days=1)).isoformat()}T00:00:00.000Z" if plan.start_date else None
        for item in (state.get(PACKING) or {}).get("items") or []:
            found[f"pack-{plan.pk}-{item['id']}"] = {"title": f"Pack: {item['label']}", "notes": f"Trip: {plan.title}",
                                                     "status": "completed" if item.get("packed") else "needsAction",
                                                     **({"due": due} if due else {})}
        for row in ((state.get(REMINDERS) or {}).get("reminders") or []):
            if row.get("status") == "scheduled":
                found[f"reminder-{plan.pk}-{row['id']}"] = {"title": row["label"], "notes": f"Trip: {plan.title}",
                                                            "due": f"{timezone.localtime(datetime.fromisoformat(row['due_at'])).date()}T00:00:00.000Z",
                                                            "status": "needsAction"}
    return dict(list(found.items())[:LIMIT])


# ---- sync ----------------------------------------------------------------------------------------------------------

def _ensure(token, data, save):
    if data.get("calendar_id"):
        code, _ = _call(token, "GET", f"{CALENDAR}/calendars/{data['calendar_id']}")
        if code in (404, 410):
            data.update(calendar_id=None, events={})
    if not data.get("calendar_id"):
        _, made = _call(token, "POST", f"{CALENDAR}/calendars", {"summary": NAME, "timeZone": str(settings.TIME_ZONE),
                                                                   "description": "Kept in step by ALFRED on your PC."})
        data.update(calendar_id=made["id"], events={})
        save()
    if data.get("tasklist_id"):
        code, _ = _call(token, "GET", f"{TASKS}/users/@me/lists/{data['tasklist_id']}")
        if code in (404, 410):
            data.update(tasklist_id=None, tasks={})
    if not data.get("tasklist_id"):
        _, made = _call(token, "POST", f"{TASKS}/users/@me/lists", {"title": NAME})
        data.update(tasklist_id=made["id"], tasks={})
        save()


def _apply(token, wanted: dict, known: dict, base: str, save, *, update_method: str) -> None:
    """Insert new items, replace changed ones, delete ones ALFRED no longer has. Unchanged items are left alone. Each item is
    saved in known at once: one that Google has but ALFRED forgot after an error would be sent again at every later sync."""
    for key, item in wanted.items():
        digest, before = _digest(item), known.get(key)
        if before and before["digest"] == digest:
            continue
        if before:
            code, _ = _call(token, update_method, f"{base}/{before['id']}", {**item, "id": before["id"]})
            if code not in (404, 410):
                known[key] = {"id": before["id"], "digest": digest}
                save()
                continue
        _, made = _call(token, "POST", base, item)
        known[key] = {"id": made["id"], "digest": digest}
        save()
    for key in set(known) - set(wanted):
        _call(token, "DELETE", f"{base}/{known[key]['id']}")
        del known[key]
        save()


def sync(user) -> dict:
    with _locked(user, "-sync", 0):
        return _sync(user)


def _sync(user) -> dict:
    data = _load(user, change=True)
    if not data or not data.get("refresh"):
        raise SyncError("Connect Google Calendar and Tasks in Settings first.")
    today, save = timezone.localdate(), lambda: _keep(user, data)
    try:
        token = _access(data)
        _ensure(token, data, save)
        _apply(token, events(user, today), data.setdefault("events", {}),
               f"{CALENDAR}/calendars/{data['calendar_id']}/events", save, update_method="PUT")
        _apply(token, tasks(user, today), data.setdefault("tasks", {}),
               f"{TASKS}/lists/{data['tasklist_id']}/tasks", save, update_method="PUT")
        data.update(last_sync=timezone.now().isoformat(), last_error="")
        save()
    except SyncError as exc:
        data["last_error"] = str(exc)
        save()
        raise
    except PublicHTTPError as exc:
        data["last_error"] = ("Google could not be reached or refused a change. Check that the Google Calendar API and Google Tasks "
                              "API are turned on in your Google Cloud project; ALFRED will try again later.")
        save()
        raise SyncError(data["last_error"]) from exc
    return status(user)


def disconnect(user) -> dict:
    from apps.integrations.models import _decrypt_token
    from .connected_accounts import revoke_google

    with _locked(user):
        data = _load(user, change=True)
        _path(user).unlink(missing_ok=True)
    if data and data.get("refresh"):
        revoke_google(user, _decrypt_token(data["refresh"]), data.get("email"))
    return status(user)


def sync_everyone() -> int:
    """Background run for every connected owner; one failure never stops the others."""
    from django.contrib.auth import get_user_model

    done = 0
    for path in _folder().glob("user-*.json") if _folder().is_dir() else []:
        number = path.stem.removeprefix("user-")
        user = get_user_model().objects.filter(pk=int(number), is_active=True).first() if number.isdigit() else None
        if user is None:
            continue
        try:
            sync(user)
            done += 1
        except SyncError:
            continue
    return done
