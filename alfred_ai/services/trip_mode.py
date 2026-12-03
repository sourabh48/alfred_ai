"""APP2-010: trip mode on the phone, only while a saved trip is under way and only when the owner turns it on.

- The card: today's plan, the next ride leg, the trip's saved forecast and fuel or food stops near the phone.
- The phone's position goes only to this PC. Only the latest one is kept, in this process's memory, and it is dropped when
  trip mode is turned off; it is never written to the database, a cache or a log.
- Stops come from Google Places only, called directly rather than through the travel cache, because that cache and its
  request log would keep the coordinates. The call still counts toward the Places budget, recorded without a position.
"""
from __future__ import annotations

import math
import threading
from time import monotonic

from django.utils import timezone

from .mobile_devices import MobileError

_lock = threading.Lock()
_on: dict[int, dict] = {}  # user id -> {"position": (lat, lon) | None, "stops": [...], "stops_from": (lat, lon), "stops_at": t}
STOPS_EVERY, STOPS_MOVE_KM, RADIUS_M, EACH = 600, 5.0, 10000, 3


def _plan(user, today):
    from apps.mobility.models import TravelPlan
    from apps.mobility.services.travel.proactive import ACTIVE
    return (TravelPlan.objects.filter(user=user, status__in=ACTIVE, start_date__lte=today, end_date__gte=today)
            .select_related("planning_session").order_by("start_date", "id").first())


def _km(a, b) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))


def _stops(position) -> tuple[list, str]:
    from apps.mobility.models import TravelProviderRequest
    from apps.mobility.services.travel.cache import budget_status
    from apps.mobility.services.travel.providers.places import GooglePlacesNearby
    provider = GooglePlacesNearby()
    if provider.unavailable_reason():
        return [], "Google Places is not set up on this PC, so no stops are shown."
    if any(period["exhausted"] for period in budget_status(provider).values()):
        return [], "ALFRED's Google Places limit for now is used up; stops show again later."
    started, places, status = monotonic(), [], "ok"
    try:
        parameters = provider.parameters({"latitude": position[0], "longitude": position[1], "radius_m": RADIUS_M, "categories": ["fuel", "restaurant"]})
        places = provider.normalize(provider.fetch(parameters), parameters)["places"]
    except Exception:  # an outage or refusal shows no stops; nothing about it names where the phone is
        status = "failed"
    TravelProviderRequest.objects.create(provider=provider.name, category=provider.category, cache_key="trip-mode", parameters={},
                                         status=status, network_call=True, latency_ms=int((monotonic() - started) * 1000))
    if status != "ok":
        return [], "Google Places did not answer; try again in a few minutes."
    found = []
    for kind, label in (("fuel", "Fuel"), ("restaurant", "Food and rest")):
        near = sorted((p for p in places if p["category"] == kind), key=lambda p: _km(position, (float(p["lat"]), float(p["lon"]))))[:EACH]
        found += [{"kind": label, "name": p["name"], "km": round(_km(position, (float(p["lat"]), float(p["lon"]))), 1), "url": p["source_url"]}
                  for p in near]
    return found, "Powered by Google. Straight-line distance; opening hours not checked."


def card(user, today=None) -> dict:
    today = today or timezone.localdate()
    plan = _plan(user, today)
    if plan is None:
        with _lock:
            _on.pop(user.pk, None)  # the trip ended: trip mode ends with it
        return {"active": False, "on": False, "message": "Trip mode works only while one of your saved trips is under way."}
    session = getattr(plan, "planning_session", None)
    itinerary = (session.itinerary if session and session.itinerary else plan.itinerary) or {}
    days = [day for day in itinerary.get("days") or [] if isinstance(day, dict)]
    index = (today - plan.start_date).days
    day = next((d for d in days if d.get("date") == today.isoformat()), days[index] if 0 <= index < len(days) else {})
    items = [item for item in day.get("items") or [] if isinstance(item, dict)]
    ride = next((item for item in items if item.get("type") == "travel"), None)
    if ride:
        next_leg = " ".join(part for part in (f"Today: {ride.get('title')}.", ride.get("duration"), ride.get("period")) if part)
    else:
        later = next((d for d in days[index + 1:] if any(i.get("type") == "travel" for i in d.get("items") or [] if isinstance(i, dict))), None)
        next_leg = (f"Next ride on {later.get('date') or 'a later day'}: "
                    + next(i["title"] for i in later["items"] if isinstance(i, dict) and i.get("type") == "travel")) if later else "No more rides are planned."
    from apps.mobility.services.travel.proactive import saved_forecast
    result = {"active": True, "trip": plan.title, "day": f"Day {index + 1}: {day.get('title') or plan.destination or plan.title}",
              "plan": [item.get("title") for item in items][:6], "next_leg": next_leg, "weather": saved_forecast(itinerary)}
    with _lock:
        state = _on.get(user.pk)
        result["on"] = state is not None
        position = state and state.get("position")
        stale = state and position and (not state.get("stops_from") or monotonic() - state["stops_at"] > STOPS_EVERY
                                        or _km(position, state["stops_from"]) > STOPS_MOVE_KM)
    if stale:
        stops, note = _stops(position)
        with _lock:
            if user.pk in _on:
                _on[user.pk].update(stops=stops, note=note, stops_from=position, stops_at=monotonic())
    with _lock:
        state = _on.get(user.pk) or {}
        result.update(stops=state.get("stops", []), stops_note=state.get("note", "Share your location for fuel and food stops nearby."
                                                                               if result["on"] else ""))
    return result


def act(user, device, data) -> dict:
    """POST /api/m/trip/: {"action": "show" | "on" | "off"} or {"action": "where", "lat": …, "lon": …}."""
    action = data.get("action")
    if action == "where":
        if set(data) != {"action", "lat", "lon"} or not all(type(data[k]) in (int, float) for k in ("lat", "lon")) \
                or not (-90 <= data["lat"] <= 90 and -180 <= data["lon"] <= 180):
            raise MobileError("Send a valid position.", 400)
        with _lock:
            if user.pk not in _on:
                raise MobileError("Trip mode is off, so ALFRED does not take your location.", 409)
            _on[user.pk]["position"] = (float(data["lat"]), float(data["lon"]))  # replaces the last one: never a history
    elif set(data) != {"action"} or action not in ("show", "on", "off"):
        raise MobileError("Choose show, on, off or where.", 400)
    elif action == "off":
        with _lock:
            _on.pop(user.pk, None)
    elif action == "on":
        if _plan(user, timezone.localdate()) is None:
            raise MobileError("Trip mode works only while one of your saved trips is under way.", 409)
        with _lock:
            _on.setdefault(user.pk, {"position": None})
    return card(user)
