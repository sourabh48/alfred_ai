"""What ALFRED keeps from Google Maps Platform (terms read 2026-12-23; owner approved this for all trips the same day).

Service Specific Terms: place IDs may be kept for good (A.3), coordinates from Places and Routes for 30 days (15.3, 20.3), and
an address with its coordinates from the Geocoding API for good for the one user it belongs to (6.3.2). Terms of Service
3.2.3 bar keeping or exporting anything else. So:

- a saved trip (TravelPlan) never holds Google content, and PDF, ICS and GPX files are made from it;
- the open planner copy, research rows and the provider cache hold it for one day, coordinates for 30;
- opening a trip loads it again. Without Google, ALFRED's own labelled estimate stays.

The owner's words, choices, dates, notes and rupee amounts always stay. A destination's name stays too: the owner chose it.
"""
from __future__ import annotations

import re
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import urlencode

from django.db import transaction
from django.db.models import Q, TextField
from django.db.models.functions import Cast
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import ValidationError

from ..travel_catalog import CITIES, DESTINATIONS, approximate_road_km, lookup
from ..travel_discovery import value
from ..travel_itinerary import leg_text, show_hours, show_legs, travel_hours
from .editor import _fingerprint, _prepared
from .money import decimal_amount, rupees

# Google Maps Platform only. "google_flights" is SerpApi's flight search, under other terms, and stays as it is.
GOOGLE = frozenset({"google_routes", "google_route_matrix", "google_transit", "google_places", "google_places_nearby", "google_place_names",
                    "google_place_photos", "google_lodging", "google_destinations", "google_weather", "google_air_quality"})
KEEP, KEEP_POSITION = timedelta(days=1), timedelta(days=30)
ADDRESSES = "_itinerary_addresses"  # planning-state key: place ID -> the Geocoding API's address and position
REMOVED = "_destination_removed"  # planning-state key: suggestions were dropped, so opening the chat searches again
NOTE = "Google's details are kept for one day only. Open this trip online to load them again."
WEATHER_NOTE = "The saved forecast is no longer kept. Check the weather again before you go."
ESTIMATE = "Estimated one-way road distance from town centres; not a verified route."
NO_DISTANCE = "No distance is kept for this trip. Open it online for current roads."
GOOGLE_BASES = (  # research.py and the planner's route choice write these with a Google distance
    "Provider-calculated route; duration is a model estimate, closures and motorcycle legality unverified.",
    "Selected provider geometry; duration is an estimate. Scenic quality, motorcycle legality, closures and corridor stops remain unverified.")
KM_FORMULA = "Worked out from the road distance when this budget was made"
TOLL_FORMULA = "INR 400 car allowance; Google's toll estimate is not kept. Open this trip online for the current one"
GUIDE_SIGHTS = {title.casefold() for place in DESTINATIONS for title in place["activities"]}


def is_google(item) -> bool:
    return isinstance(item, dict) and item.get("provider") in GOOGLE


def google_id(identity) -> bool:
    text = str(identity or "")  # older searches used other sources, with numbers or "node/1" as their IDs
    return text.startswith("google:") or (bool(re.fullmatch(r"[A-Za-z0-9_-]{20,}", text)) and not text.isdigit())


def plain_id(identity) -> str:
    return str(identity or "").removeprefix("google:")


def maps_link(place_id, text="Place") -> str:
    """Google's documented Maps URL; the place ID decides which place opens."""
    return "https://www.google.com/maps/search/?" + urlencode({"api": 1, "query": text, "query_place_id": plain_id(place_id)})


def _older(stamp, now, age) -> bool:
    when = parse_datetime(str(stamp or ""))
    return when is None or timezone.is_naive(when) or when <= now - age  # an unreadable time counts as old


def _own_point(name, lat, lon) -> bool:
    return CITIES.get(str(name).casefold()) == (lat, lon)  # ALFRED's own guide, not Google


def _own_position(parameters) -> bool:
    return any(abs(lat - parameters["latitude"]) < .01 and abs(lon - parameters.get("longitude", 0)) < .01 for lat, lon in CITIES.values())


def _emptied(content) -> dict:
    kept = {key: [] for key, item in content.items() if isinstance(item, list)}
    return {**kept, **{key: content[key] for key in ("attribution", "fallback") if key in content}, "removed": NOTE}


def _without_position(parameters) -> dict:
    return {key: item for key, item in parameters.items() if key not in ("latitude", "longitude", "start", "end", "via")}


def _plain_budget(budget) -> int:
    """Take Google's distance and toll figures out of a budget; returns by how much its expected total changed."""
    lines = {line.get("category"): line for line in budget["line_items"]}
    for name in ("Fuel", "Transport"):
        if name in lines and re.search(r"[\d.]+ km (?:×|across)", str(lines[name].get("formula"))):
            lines[name]["formula"] = KM_FORMULA
    toll, amounts, before = lines.get("Tolls"), budget["categories"], budget.get("expected")
    if not toll or "Google" not in str(toll.get("formula")) or toll["formula"] == TOLL_FORMULA:
        return 0
    toll["formula"] = TOLL_FORMULA
    changed = {"Tolls": 400}
    buffer = lines.get("Emergency Buffer")
    if buffer and str(buffer.get("formula")).startswith("15%"):
        booked = amounts["Stay"] if str(lines.get("Stay", {}).get("formula")).startswith("Already booked") else 0
        others = sum(amount for name, amount in amounts.items() if name not in ("Tolls", "Emergency Buffer"))
        changed["Emergency Buffer"] = rupees((others - booked + 400) * decimal_amount("0.15"))
    for name, amount in changed.items():
        amounts[name] = amount
        lines[name].update(low=rupees(decimal_amount(amount) * decimal_amount("0.8")), expected=amount,
                           high=rupees(decimal_amount(amount) * decimal_amount("1.2")))
    budget["expected"] = sum(amounts.values())
    budget["low"] = budget["minimum"] = sum(line["low"] for line in budget["line_items"])
    budget["high"] = budget["comfortable"] = sum(line["high"] for line in budget["line_items"])
    budget["over_budget"] = max(0, budget["expected"] - budget["target"]) if budget.get("target") else 0
    return budget["expected"] - before if isinstance(before, int) else 0


class _Trip:
    """One trip's saved JSON: its planning state, itinerary and any lists of options, cleaned together so names match."""

    def __init__(self, state, itinerary, options, *, now, since, everything, chosen=()):
        self.state, self.itinerary, self.options = state, itinerary, options
        self.now, self.since, self.everything = now, since, everything
        self.origin = value(state, "origin", "")
        self.book = value(state, ADDRESSES, {}) or {}
        self.stop_names = {stop.get("editor_id"): stop["name"] for stop in value(state, "_itinerary_stops", []) or []}
        self.chosen = {str(name).casefold() for name in (value(state, "selected_destination"), value(state, "requested_destination"),
                                                         itinerary.get("destination"), *self.stop_names.values(), *chosen) if name}
        self.ids, self.fresh, self.points, self.checked, self.kept, self.named = {}, set(), {}, {}, {}, set()
        self._scan([state, itinerary, options])

    def due(self, stamp, age=KEEP) -> bool:
        return self.everything or _older(stamp, self.now, age)

    def _scan(self, node, live=False):
        if isinstance(node, list):
            for item in node:
                self._scan(item, live)
        elif isinstance(node, dict):
            if is_google(node):
                live = not self.due(node.get("retrieved_at"))
            name = str(node.get("name") or "").casefold()
            if name and google_id(node.get("id")):
                self.named.add(name)
                if str(node["id"]).startswith("google:"):
                    self.ids[name] = node["id"]
                    if live:
                        self.fresh.add(node["id"])
            self.ids.update({str(title).casefold(): identity for title, identity in (node.get("activity_ids") or {}).items()})
            if name and node.get("lat") is not None and node.get("lon") is not None:
                self.points.setdefault(name, (node["lat"], node["lon"]))
            if name and plain_id(node.get("id")) in self.book:
                entry = self.book[plain_id(node["id"])]
                self.kept[name] = (entry["lat"], entry["lon"])
            for result in ("geocoding_result", "discovery_result"):
                if name and is_google(node.get(result)):
                    self._seen(name, node[result].get("retrieved_at"))
            if node.get("origin_location") and is_google(node.get("origin_geocoding_result")):
                self._seen(str(node["origin_location"].get("name")).casefold(), node["origin_geocoding_result"].get("retrieved_at"))
            if node.get("type") == "Feature" and (node.get("geometry") or {}).get("type") == "Point":
                lon, lat = node["geometry"]["coordinates"][:2]
                self.points.setdefault(str(node["properties"].get("name")).casefold(), (lat, lon))
            for item in node.values():
                self._scan(item, live)

    def _seen(self, name, stamp):
        self.named.add(name)
        self.checked[name] = max(self.checked.get(name) or "", str(stamp or ""))

    def _place_due(self, name, age) -> bool:
        return self.due(self.checked.get(str(name).casefold()) or self.since, age)

    def estimate(self, start, end):
        point = lambda name: self.points.get(str(name).casefold()) or CITIES.get(str(name).casefold())
        a, b = point(start), point(end)
        return approximate_road_km(start, {"lat": b[0], "lon": b[1]}, coordinates=a) if a and b else None

    def clean(self) -> bool:
        before = deepcopy([self.state, self.itinerary, self.options])
        for options in self.options:
            options[:] = [option for option in options if not self._unchosen(option)]
            if len(options) < len(before[2][0]) and not self.itinerary:
                self.state[REMOVED] = {"value": True}
        pool = self.state.get("_destination_pool")
        if pool and pool.get("value"):
            pool["value"] = [option for option in pool["value"] if not self._unchosen(option)]
            offset = self.state.get("_destination_offset")
            if offset and offset.get("value", 0) >= len(pool["value"]):
                offset["value"] = 0
        self._walk([self.state, self.itinerary, self.options])
        if self.itinerary != before[1]:  # opening the trip loads the details again, also after an undo
            self.itinerary["google_removed"] = True
            for step in (value(self.state, "_itinerary_editor", {}) or {}).get("undo", []):
                step["itinerary"]["google_removed"] = True
        return [self.state, self.itinerary, self.options] != before

    def _unchosen(self, option) -> bool:
        """A place Google suggested that the owner did not choose: its name is not the owner's to keep."""
        if option.get("source_freshness") == "STATIC_REFERENCE" or str(option.get("name")).casefold() in self.chosen:
            return False
        found = [option[key] for key in ("discovery_result", "geocoding_result") if is_google(option.get(key))]
        return bool(found) and self.due(max(str(result.get("retrieved_at") or "") for result in found))

    def _walk(self, node, road=False):
        if isinstance(node, list):
            for item in node:
                self._walk(item, road)
            return
        if not isinstance(node, dict):
            return
        if is_google(node):
            for key in ("payload", "finding"):
                if isinstance(node.get(key), dict) and set(node[key]) - {"attribution", "fallback", "removed"} and self.due(node.get("retrieved_at")):
                    node[key] = _emptied(node[key])
            if node.get("request_parameters") and self.due(node.get("retrieved_at"), KEEP_POSITION):
                node["request_parameters"] = _without_position(node["request_parameters"])
            return
        asked = node.get("request_parameters")  # another source asked about Google's position
        if (isinstance(asked, dict) and isinstance(asked.get("latitude"), (int, float)) and not _own_position(asked)
                and self.due(node.get("retrieved_at"), KEEP_POSITION)):
            node["request_parameters"] = _without_position(asked)
        roads = node.get("route_result") or {}
        if roads or "route" in node:
            road = is_google(roads) and bool(roads.get("success")) and self.due(roads.get("retrieved_at"))
        if node.get("distance_basis") in GOOGLE_BASES and road:
            node["distance_km"] = km = self.estimate(self.origin, node.get("name"))
            node.update(travel_hours=travel_hours(km), distance_basis=ESTIMATE if km else NO_DISTANCE)
        self._sights(node)
        if isinstance(node.get("days"), list) and isinstance(node.get("route"), dict):
            road = self._itinerary(node, road) or road
        self._weather(node)
        if isinstance(node.get("map"), dict) and node["map"].get("features"):
            node["map"]["features"] = [feature for feature in node["map"]["features"] if self._mapped(node, feature)]
        self._place(node)
        if road and isinstance(node.get("line_items"), list) and isinstance(node.get("categories"), dict):
            change = _plain_budget(node)
            if change and node is self._budget_of:
                self._first_day["estimated_cost"] = max(0, self._first_day.get("estimated_cost", 0) + change)
        for item in list(node.values()):
            if isinstance(item, (dict, list)):
                self._walk(item, road)

    _budget_of = _first_day = None

    def _sights(self, node):
        found = node.get("places_result")
        if isinstance(node.get("activities"), list) and (node.get("activity_ids") or is_google(found) and found.get("success")):
            stay = [title for title in node["activities"] if self.ids.get(str(title).casefold(), "") in {"", *self.fresh}]
            if len(stay) < len(node["activities"]):
                node["activities"] = stay or (lookup(node.get("name")) or {}).get("activities", [])
                node.pop("activity_ids", None)

    def _itinerary(self, node, road) -> bool:
        route, days = node["route"], node["days"]
        legs = route.get("legs") or []
        old = [leg for leg in legs if leg.get("source") == "google_routes" and self.due(leg.get("retrieved_at"))]
        for leg in old:
            kept = {"from": leg["from"], "to": leg["to"], "distance_km": self.estimate(leg["from"], leg["to"]),
                    "confidence": "ESTIMATED", "hours": None}
            leg.clear()
            leg.update(kept)
        if old:
            road = True
            show_legs(node, legs)
        elif road and ((node.get("route_result") or {}).get("payload") or {}).get("routes"):  # the first clean-up of this route
            km = self.estimate(node.get("origin") or self.origin, node.get("destination"))
            if any(basis in str(route.get("note")) for basis in GOOGLE_BASES):
                route.update(distance_km_one_way=km, hours_one_way=travel_hours(km), confidence="ESTIMATED")
                for basis in GOOGLE_BASES:
                    route["note"] = route["note"].replace(basis, ESTIMATE if km else NO_DISTANCE)
            show_hours(node, travel_hours(km))
        elif not legs and node.get("stops") and self.due(self.since):
            road = True  # a hand edit dropped the legs, but the budget and travel blocks may still quote Google
            for item in (item for day in days for item in day.get("items", [])):
                if item.get("type") == "travel" and "h (Google" in str(item.get("duration")):
                    start, _, end = str(item.get("title")).partition(" → ")
                    item["duration"] = leg_text({"confidence": "ESTIMATED", "distance_km": self.estimate(start, end)})
        if days:
            self._budget_of, self._first_day = node.get("budget"), days[0]
        found = node.get("weather_result")
        forecast_gone = self.due(found.get("retrieved_at") if is_google(found) and found.get("success") else self.since)
        for day in days:
            if forecast_gone and str(day.get("weather_adjustment") or "").startswith("Forecast:"):
                day["weather_adjustment"] = "Changed because of the forecast at the time."
            for item in day.get("items", []):
                self._sight(item, self.stop_names.get(day.get("stop_id")) or node.get("destination"))
        return road

    def _sight(self, item, where):
        if (item.get("type") not in ("activity", "trekking") or item.get("name_hidden") or item.get("title_by") == "owner"
                or str(item.get("cost_note") or "").startswith("User-planned")):
            return
        place_id = item.get("place_id") or self.ids.get(str(item.get("title")).casefold())
        if place_id:
            item["place_id"] = place_id
            if place_id not in self.fresh:
                item.update(title=f"Sight in {where}"[:240], name_hidden=True)

    def _weather_due(self, node) -> bool:
        found = node.get("weather_result")
        return is_google(found) and bool(found.get("success")) and self.due(found.get("retrieved_at"))

    def _weather(self, node):
        if "weather" in node and self._weather_due(node):
            node.update(weather={"summary": WEATHER_NOTE, "confidence": "UNKNOWN"}, weather_proposals=[])
            if "factors" in node:
                node["factors"]["Weather"] = "Unknown"

    def _mapped(self, node, feature) -> bool:
        kind, name = feature["properties"].get("kind"), str(feature["properties"].get("name")).casefold()
        from_google = "google." in str(feature["properties"].get("source_url"))
        if kind == "route":
            return not (feature["properties"].get("google") and self.due((node.get("route_result") or {}).get("retrieved_at")))
        if kind not in ("overnight", "origin"):
            found = node.get("hotels_result" if kind == "hotel" else "places_result")
            return not self.due(found.get("retrieved_at")) if is_google(found) else not from_google
        if name not in self.named:
            return True
        lon, lat = feature["geometry"]["coordinates"][:2]
        point = self._position(name, lat, lon)
        if point:
            feature["geometry"]["coordinates"] = [point[1], point[0]]
            if from_google and self._place_due(name, KEEP):
                feature["properties"]["source_url"] = ""
        return bool(point)

    def _position(self, name, lat, lon):
        """The position to keep: as it is, the Geocoding API's (allowed for good, but never exported), or none."""
        if _own_point(name, lat, lon) or not self._place_due(name, KEEP_POSITION):
            return lat, lon
        return None if self.everything else self.kept.get(str(name).casefold())

    def _place(self, node):
        name = node.get("name")
        if (not name or "lat" not in node or "lon" not in node or str(name).casefold() not in self.named
                or _own_point(name, node["lat"], node["lon"])):
            return
        if node["lat"] is not None:
            node["lat"], node["lon"] = self._position(name, node["lat"], node["lon"]) or (None, None)
        if self._place_due(name, KEEP):
            node.pop("location_label", None)
            if node.get("region"):
                node["region"] = ""
            if "google" in str(node.get("source")) and node.get("id"):
                node["source"] = maps_link(node["id"], name)


def _cleaned(pk, state, itinerary, options=(), *, now, since, everything=False, chosen=()):
    """Cleaned copies and whether anything changed. Edit identities are fixed first, so undo and calendar entries still match."""
    state, itinerary, options = deepcopy([state, itinerary, list(options)])
    view = SimpleNamespace(pk=pk, state=state, itinerary=itinerary)
    history, undo_held = value(state, "_itinerary_editor", {}), False
    if itinerary.get("days"):
        try:
            prepared, stops = _prepared(view)
        except ValidationError:
            pass  # a damaged itinerary is cleaned as it is
        else:
            undo_held = bool(history) and history.get("head") == _fingerprint(view, prepared, stops)
            view.itinerary = itinerary = prepared
            if stops:
                state["_itinerary_stops"]["value"] = stops
    changed = _Trip(state, itinerary, options, now=now, since=since, everything=everything, chosen=chosen).clean()
    if undo_held:
        history["head"] = _fingerprint(view, *_prepared(view))
    return state, itinerary, options, changed


def saved_copy(session):
    """The planning state and itinerary a saved trip keeps: the owner's, ALFRED's and Google's place IDs, nothing else."""
    now = timezone.now()
    return _cleaned(session.pk, session.state, session.itinerary, now=now, since=now, everything=True)[:2]


def _clean_plan(plan, now):
    session = getattr(plan, "planning_session", None)
    return _cleaned(session.pk if session else 0, plan.planning_state, plan.itinerary, now=now, since=plan.created_at, everything=True)


def older_trips(*, apply=False) -> dict:
    """Trips saved before this rule: counts them, and with `apply` cleans them. Only the owner's yes runs that."""
    from apps.mobility.models import TravelPlan
    now, counts = timezone.now(), {"trips": 0, "affected": 0, "sights_with_place_id": 0, "sights_left_as_text": 0}
    for pk in TravelPlan.objects.values_list("pk", flat=True):
        with transaction.atomic():
            plan = TravelPlan.objects.select_for_update(of=("self",)).select_related("planning_session").get(pk=pk)
            counts["trips"] += 1
            state, itinerary, _, changed = _clean_plan(plan, now)
            if not changed:
                continue
            counts["affected"] += 1
            for item in (item for day in itinerary.get("days", []) for item in day.get("items", [])):
                if item.get("name_hidden"):
                    counts["sights_with_place_id"] += 1
                elif (item.get("type") in ("activity", "trekking") and str(item.get("title")).casefold() not in GUIDE_SIGHTS
                        and not str(item.get("cost_note") or "").startswith(("User-planned", "Not quoted"))):
                    counts["sights_left_as_text"] += 1
            if apply:
                TravelPlan.objects.filter(pk=pk).update(planning_state=state, itinerary=itinerary)
    return counts


def _text(model, *fields):
    return model.objects.annotate(**{f"{name}_text": Cast(name, TextField()) for name in fields})


def purge(now) -> int:
    """The 15-minute clean-up. Saved trips are never touched here, nor the planner copy and research of a trip saved before
    this rule: those wait for `older_trips`, which the owner sees counted and backed up first."""
    from apps.integrations.models import VerifiedExternalInsight
    from apps.mobility.models import (TravelPlanningSession, TravelProviderRequest, TravelResearchEvidence,
                                      TravelResearchSession, UserDestinationHistory)

    cutoff = now - KEEP
    changed = VerifiedExternalInsight.objects.filter(scope="travel_provider").filter(
        Q(source_name__in=GOOGLE, fetched_at__lte=cutoff) |
        Q(payload__request_parameters__has_key="latitude", fetched_at__lte=now - KEEP_POSITION)).delete()[0]
    changed += TravelProviderRequest.objects.filter(Q(provider__in=GOOGLE) | Q(parameters__has_key="latitude"),
                                                    created_at__lte=now - KEEP_POSITION).exclude(parameters={}).update(parameters={})
    for row in UserDestinationHistory.objects.filter(updated_at__lte=cutoff).exclude(place_key__startswith="name:").exclude(name=""):
        if google_id(row.place_key) and set(row.events) <= {"shown"}:  # only shown, never chosen, rejected or visited by the owner
            changed += UserDestinationHistory.objects.filter(pk=row.pk).update(name="")

    waiting = set()
    for session in TravelPlanningSession.objects.exclude(plan=None).select_related("plan"):
        if _clean_plan(session.plan, now)[3]:
            waiting.add(session.pk)

    fields = ("state", "candidates", "itinerary")
    named = Q(state_text__contains='"google_') | Q(candidates_text__contains='"google_') | Q(itinerary_text__contains='"google_')
    for pk in list(_text(TravelPlanningSession, *fields).filter(named).exclude(pk__in=waiting).values_list("pk", flat=True)):
        with transaction.atomic():
            row = TravelPlanningSession.objects.select_for_update().get(pk=pk)
            state, itinerary, options, touched = _cleaned(pk, row.state, row.itinerary, [row.candidates], now=now, since=row.created_at)
            if touched:
                # update() leaves updated_at alone: the owner did not touch this chat
                TravelPlanningSession.objects.filter(pk=pk).update(state=state, itinerary=itinerary, candidates=options[0])
                changed += 1

    runs = _text(TravelResearchSession, "result", "request").filter(completed_at__lte=cutoff).filter(
        Q(result_text__contains='"google_') | Q(request_text__contains='"google_')).exclude(result_text__contains=NOTE[:40])
    for run in runs.exclude(session__in=waiting).select_related("session"):
        names = {option.get("name") for option in run.result}
        chosen = (value(run.session.state, "selected_destination"), run.session.itinerary.get("destination"))
        request, _, options, touched = _cleaned(run.session_id, run.request, {}, [run.result], now=now, since=run.created_at,
                                                everything=True, chosen=chosen)
        if touched:
            figures = lambda text: re.sub(r" from [\d.]+ to [\d.]+ (?:km|mm)", "", text)
            TravelResearchSession.objects.filter(pk=run.pk).update(request=request, result=options[0],
                summary=figures(run.summary), changes=[figures(str(change)) for change in run.changes])
            gone = names - {option.get("name") for option in options[0]}
            TravelResearchEvidence.objects.filter(research=run, destination__in=gone).update(destination="Suggested place")
            changed += 1

    evidence = _text(TravelResearchEvidence, "finding").exclude(research__session__in=waiting)
    changed += TravelResearchEvidence.objects.exclude(research__session__in=waiting).filter(
        request_parameters__has_key="latitude", retrieved_at__lte=now - KEEP_POSITION).exclude(provider__in=GOOGLE).update(request_parameters={})
    for row in evidence.filter(provider__in=GOOGLE, retrieved_at__lte=cutoff).exclude(finding_text__contains=NOTE[:40]):
        TravelResearchEvidence.objects.filter(pk=row.pk).update(finding=_emptied(row.finding),
                                                                request_parameters=_without_position(row.request_parameters))
        changed += 1
    routed = TravelResearchEvidence.objects.filter(provider="google_routes", status="ok").values("research")
    for row in evidence.filter(data_type="budget", research__completed_at__lte=cutoff, research__in=routed).filter(
            Q(finding_text__contains=" km ") | Q(finding_text__contains="Google FASTag")):
        finding = deepcopy(row.finding)
        _plain_budget(finding)
        if finding != row.finding:
            TravelResearchEvidence.objects.filter(pk=row.pk).update(finding=finding)
            changed += 1
    return changed


def reload_needed(session) -> str:
    """"all" for a trip still ahead, "names" for a finished one, "" when nothing is missing or it was tried within the hour."""
    from .providers.geocoding import google_unavailable
    itinerary = session.itinerary or {}
    if not (itinerary.get("google_removed") or value(session.state, REMOVED)) or google_unavailable():
        return ""
    recent = session.research_runs.filter(created_at__gt=timezone.now() - timedelta(hours=1))
    if any("automatic" in run.request or not run.completed_at for run in recent):
        return ""
    plan = session.plan
    over = plan and (plan.status in ("completed", "cancelled") or (plan.end_date and plan.end_date < timezone.localdate()))
    if not over:
        return "all"
    return "names" if hidden_sights(itinerary) else ""


def hidden_sights(itinerary) -> list:
    return list(dict.fromkeys(item["place_id"] for day in itinerary.get("days", []) for item in day.get("items", []) if item.get("name_hidden")))


def find_names(itinerary, results=()) -> dict | None:
    """Names for the sights whose name is no longer kept: from fresh results first, then one lookup by place ID each."""
    from .cache import query
    from .providers.geocoding import GooglePlaceName
    wanted = hidden_sights(itinerary)
    if not wanted:
        return None
    known = {place["id"]: (place["name"], result["retrieved_at"]) for result in results
             if is_google(result) and result.get("success") and not result.get("stale")
             for place in (result.get("payload") or {}).get("places", [])}
    stamp, places = timezone.now().isoformat(), []
    for place_id in wanted:
        if place_id not in known:
            found = query(GooglePlaceName(), {"place_id": plain_id(place_id)})
            if not found.success or found.stale:
                continue
            known[place_id] = found.payload["locations"][0]["name"], found.retrieved_at
        name, checked = known[place_id]
        places.append({"id": place_id, "name": name})
        stamp = min(stamp, checked)  # the day these names may stay starts at the oldest answer
    if not places:
        return None
    return {"provider": "google_place_names", "category": "geocoding", "success": True, "attribution": "Powered by Google",
            "retrieved_at": stamp, "payload": {"places": places}}


def show_names(itinerary, found) -> None:
    names = {place["id"]: place["name"] for place in found["payload"]["places"]}
    for item in (item for day in itinerary.get("days", []) for item in day.get("items", [])):
        if item.get("name_hidden") and item.get("place_id") in names:
            item["title"] = names[item["place_id"]]
            del item["name_hidden"]
    itinerary["sight_names_result"] = found


def find_positions(state, candidates) -> bool:
    """Coordinates that had to go after 30 days, again: from the owner's address book, else one lookup by place ID each."""
    from .cache import query
    from .providers.geocoding import GooglePlaceName
    book, found_any = value(state, ADDRESSES, {}) or {}, False
    places = [value(state, "selected_location") or {}, *(value(state, "_itinerary_stops") or []), *(value(state, "_destination_pool") or []), *candidates]
    for place in places:
        if place.get("lat") is not None or not google_id(place.get("id")):
            continue
        entry = book.get(plain_id(place["id"]))
        if not entry:
            found = query(GooglePlaceName(), {"place_id": plain_id(place["id"])})
            if not found.success or found.stale:
                continue
            entry, place["geocoding_result"] = found.payload["locations"][0], found.as_dict()
        place.update(lat=entry["lat"], lon=entry["lon"])
        found_any = True
    return found_any


def undo_works(session) -> bool:
    history = value(session.state, "_itinerary_editor", {}) or {}
    return bool(history.get("undo")) and history.get("head") == _fingerprint(session, *_prepared(session))


def keep_undo(session) -> None:
    """ALFRED refreshed facts, the owner changed nothing: their undo still belongs to this trip."""
    session.state["_itinerary_editor"]["value"]["head"] = _fingerprint(session, *_prepared(session))


def show_kept(itinerary, state) -> None:
    """For the page only: the kept address and a Google Maps link beside each Google sight."""
    book = value(state, ADDRESSES, {}) or {}
    for item in (item for day in itinerary.get("days", []) for item in day.get("items", [])):
        if item.get("place_id"):
            item["maps_url"] = maps_link(item["place_id"], item.get("title") or "Place")
            item["address"] = (book.get(plain_id(item["place_id"])) or {}).get("address", "")


def keep_addresses(plan_id) -> int:
    """After a save: one Geocoding call for each new stop or sight, so its address and position may stay (terms 6.3.2).
    They are kept only inside this owner's own trip. Without the Geocoding API nothing is kept and the trip still works."""
    from alfred_ai.services import personal_keys
    from apps.mobility.models import TravelPlan, TravelPlanningSession
    from .cache import query
    from .providers.geocoding import GoogleAddress

    session = TravelPlanningSession.objects.filter(plan_id=plan_id).first()
    if session is None:
        return 0
    chosen = value(session.state, "_itinerary_stops", []) or [
        place for place in (value(session.state, "selected_location") or {}, *session.candidates, *(value(session.state, "_destination_pool") or []))
        if place.get("name") == session.itinerary.get("destination")]
    wanted = [plain_id(place["id"]) for place in chosen if google_id(place.get("id"))]
    wanted += [plain_id(item.get("place_id")) for day in session.itinerary.get("days", []) for item in day.get("items", [])]
    old = value(session.state, ADDRESSES, {}) or {}
    book = {place_id: old[place_id] for place_id in wanted if place_id in old}
    with personal_keys.acting_for(session.user_id):
        for place_id in dict.fromkeys(place_id for place_id in wanted if place_id and place_id not in book):
            found = query(GoogleAddress(), {"place_id": place_id})
            if not found.success:
                break  # not switched on, over the limit or offline: the next save or opening tries again
            book[place_id] = found.payload
    if book == old:
        return 0  # nothing new; addresses of removed sights go too, because book holds only what the trip still has
    entry = {"value": book, "source": "google_geocoding"}
    with transaction.atomic():
        for model, field, rows in ((TravelPlanningSession, "state", {"pk": session.pk}), (TravelPlan, "planning_state", {"pk": plan_id})):
            row = model.objects.select_for_update().get(**rows)
            model.objects.filter(pk=row.pk).update(**{field: {**getattr(row, field), ADDRESSES: entry}})
    return len(book)
