"""Provider orchestration inside the existing durable travel research worker."""
from copy import deepcopy
from datetime import date, timedelta

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ..travel_catalog import CITIES, lookup, approximate_road_km
from ..travel_discovery import budget_for, history_for, value, candidates_for
from ..travel_itinerary import travel_hours
from .cache import query, query_with_fallback
from .discovery import rank_places
from .mapping import map_features
from .providers.base import ProviderResult
from .providers.geocoding import GooglePlaceSearch
from .providers.routing import routing_chain
from .providers.weather import FORECAST_DAYS, GoogleWeather, OpenMeteoClimate, replan_proposals
from .providers.places import GoogleDestinations, GoogleLodging, GooglePlacesNearby
from .providers.permits import PermitProvider
from .providers.transport import AmadeusAirports, AmadeusFlights, IndianRailProvider, SerpApiFlights, SkyscannerFlights
from .links import external_links, hotel_price_links


def geocoders():
    """Google only (owner decision 2026-11-14)."""
    return [GooglePlaceSearch()]


DETOUR_STOPS = 3  # one Google Routes call each; the provider's minute and day caps still apply


def add_road_detours(fetch, router, parameters, chosen, places):
    """Extra road distance and time to visit each of the top sights, from one routed trip through it."""
    for place in [p for p in places if p.get("category") in {"attraction", "camping", "viewpoint"}][:DETOUR_STOPS]:
        through = fetch(router, {**parameters, "via": [place["lon"], place["lat"]]})
        if not through.success or through.stale:
            continue  # the stop keeps no detour figure rather than a guessed one
        route = through.payload["routes"][0]
        place.update(road_detour_km=round(max(0, route["distance_km"] - chosen["distance_km"]), 1),
                     road_detour_hours=round(max(0, route["duration_hours"] - chosen["duration_hours"]), 2),
                     road_detour_basis="Google road route through this stop minus the chosen route; traffic, "
                                       "closures and motorcycle legality unverified.")


def has_locations(result):
    return bool(result.payload.get("locations"))
from .presentation import age_saved_facts


def discover_destinations(user, state, preliminary):
    origin = CITIES.get(str(value(state,"origin","")).casefold())
    if not origin and value(state,"origin"):
        located = query_with_fallback(geocoders(),{"name":value(state,"origin")},found=has_locations)
        matches = located.payload.get("locations",[])
        if len(matches) == 1:
            origin = (matches[0]["lat"],matches[0]["lon"])
    result = ProviderResult("google_destinations","destinations",error="unambiguous_origin_required")
    if origin:
        radius = min(600,max(50,int(value(state,"maximum_daily_driving",300))))
        styles = value(state,"preferred_trip_style",[])
        interest = next((word for style,word in [("camping","camping"),("trekking","hiking"),("beaches","beach"),("waterfalls","waterfall"),("historical places","heritage")] if style in styles),"")
        params = {"latitude":origin[0],"longitude":origin[1],"radius_km":radius,"interest":interest}
        result = query(GoogleDestinations(),params,force=value(state,"force_refresh",False))
        if result.success and not result.payload.get("destinations") and interest:
            result = query(GoogleDestinations(),{**params,"interest":""},force=value(state,"force_refresh",False))
    seeds = result.payload.get("destinations",[]) if result.success else []
    # Apply the existing transparent budget/time/preference/history ranking.
    options = candidates_for(user,state,limit=20,destinations=seeds,origin_coordinates=origin) if seeds else []
    if options:
        for d in options:
            d["discovery_result"] = result.as_dict()
            d["source_freshness"] = result.freshness
            d["why"].append("Found on Google Maps near your start city; current access remains unverified.")
        return options
    fallback = deepcopy(preliminary)
    for d in fallback:
        d["discovery_result"] = result.as_dict()
        d["issues"].append("Dynamic discovery unavailable or no suitable results; showing the offline seed catalog.")
    return fallback


def research_candidates(user, state, preliminary):
    requested = value(state,"requested_destination") or value(state,"selected_destination")
    if not requested:
        return discover_destinations(user,state,preliminary)
    existing = next((d for d in preliminary if d["name"].casefold() == requested.casefold()), None)
    if existing:
        return [existing]
    chosen = value(state,"selected_location",{})
    seed = chosen if chosen.get("name","").casefold() == requested.casefold() else lookup(requested)
    result = None
    locations = []
    if seed:
        locations = [seed]
    else:
        result = query_with_fallback(geocoders(), {"name": requested}, force=value(state,"force_refresh",False), found=has_locations)
        locations = result.payload.get("locations", [])
    if not locations:
        locations = [{"name":requested,"lat":None,"lon":None}]
    options = []
    for location in locations[:3]:
        d = {**location, "name": location["name"], "requested_name":requested,
             "styles":location.get("styles",[]),"activities":location.get("activities",[]),
             "stay":location.get("stay", "Choose accommodation after checking current inventory"),
             "nightly":location.get("nightly",1500),"caution":"Confirm local access, opening and transport conditions.",
             "authority":location.get("authority","Local authority"),"source":location.get("source",""),
             "distance_km":None,"travel_hours":None,"distance_basis":"No verified route yet.",
             "score":70,"fit":"Requested destination","why":["You asked for this destination; select the matching location if names are ambiguous."],
             "novelty":"Not yet assessed","factors":{"Weather":"Unknown","Roads / restrictions":"Unverified"},
             "weather":{"summary":"Not checked","confidence":"UNKNOWN"},"issues":[],"sources":[]}
        if location.get("region") or location.get("country"):
            d["location_label"] = ", ".join(filter(None,[location["name"],location.get("region"),location.get("country")]))
        if result:
            d["geocoding_result"] = result.as_dict()
        d["budget"] = budget_for(state,d)
        options.append(d)
    return options


def weather_result(destination, state, *, force=False, cache_only=False):
    start, end = value(state,"available_start_date"), value(state,"available_end_date")
    if not start or not end:  # no trip dates yet: the next five days here, clearly labelled, instead of nothing
        today = timezone.localdate()
        result = query(GoogleWeather(),{"latitude":destination["lat"],"longitude":destination["lon"],"start_date":today.isoformat(),
                                        "end_date":(today+timedelta(days=4)).isoformat()},force=force,cache_only=cache_only)
        if result.success:
            result.payload = {**result.payload, "no_trip_dates": True,
                              "summary": "No trip dates yet, so this is the next five days here. " + result.payload.get("summary", "")}
        return result
    if not timezone.localdate() <= date.fromisoformat(start) <= date.fromisoformat(end) < timezone.localdate()+timedelta(days=FORECAST_DAYS):
        return ProviderResult("google_weather","weather",error="outside_forecast_window")
    return query(GoogleWeather(),{"latitude":destination["lat"],"longitude":destination["lon"],"start_date":start,"end_date":end},force=force,cache_only=cache_only)


def climate_result(destination, state, *, force=False, cache_only=False):
    """Past weather for the same dates, when the trip is too far off for a forecast."""
    start, end = value(state,"available_start_date"), value(state,"available_end_date")
    return query(OpenMeteoClimate(),{"latitude":destination["lat"],"longitude":destination["lon"],"start_date":start,"end_date":end},force=force,cache_only=cache_only)


def enrich_candidate(user, state, destination):
    d = age_saved_facts({"candidates": [destination]})["candidates"][0]
    if destination.get("weather_proposals"):
        d["score"] += 8  # Replace the previous weather penalty when reusing a saved candidate.
    force = value(state,"force_refresh",False)
    refresh_categories = value(state,"refresh_categories",[])
    def cached_only(category):
        needed = category in refresh_categories or (category == "geocoding" and "routing" in refresh_categories)
        return bool(refresh_categories) and not needed
    def fetch(provider, parameters):
        return query(provider, parameters, force=force and not cached_only(provider.category),
                     cache_only=cached_only(provider.category))
    def fetch_any(providers, parameters, found=None):
        category = providers[0].category
        return query_with_fallback(providers, parameters, force=force and not cached_only(category), cache_only=cached_only(category), found=found)
    results = []
    for key in ("geocoding_result","discovery_result"):
        # An offline catalog place was not suggested by the guide, so the guide query is not its source.
        if d.get(key) and not (key == "discovery_result" and d.get("source_freshness") == "STATIC_REFERENCE"):
            results.append(ProviderResult(**d[key]))
    def attach(key,result):
        d[key] = result.as_dict()
        results.append(result)
    coords = d.get("lat") is not None and d.get("lon") is not None
    detour_from = None
    origin = CITIES.get(str(value(state,"origin","")).casefold())
    d.pop("origin_geocoding_result", None)
    if not origin and value(state,"origin"):
        geocoded = fetch_any(geocoders(),{"name":value(state,"origin")},found=has_locations)
        results.append(geocoded)
        d["origin_geocoding_result"] = geocoded.as_dict()  # Its attribution is shown with the route sources.
        matches = geocoded.payload.get("locations",[])
        if len(matches) == 1:
            origin = (matches[0]["lat"], matches[0]["lon"])
        elif matches:
            d["issues"].append("Starting city is ambiguous; include region/country before routing.")
    if coords and origin:
        d["origin_location"] = {"name":value(state,"origin"),"lat":origin[0],"lon":origin[1],
                                "freshness":d.get("origin_geocoding_result",{}).get("freshness","STATIC_REFERENCE")}
        km = approximate_road_km(value(state,"origin"), d, origin)
        d.update(distance_km=km, travel_hours=travel_hours(km),
                 distance_basis="Estimated one-way road distance from town centres; not a verified route.")
        route_parameters = {"start":[origin[1],origin[0]],"end":[d["lon"],d["lat"]],
            "mode":value(state,"transport_mode","mixed"),"avoid_expressways":value(state,"avoid_expressways",False),
            "avoid_tolls":value(state,"avoid_tolls",False),"preference":value(state,"route_preference","recommended")}
        chain = routing_chain(route_parameters["mode"])
        route = fetch_any(chain, route_parameters)
        router = next((provider for provider in chain if provider.name == route.provider), chain[0])
        d["route_alternatives_note"] = "Alternative comparison unavailable; no additional route is established."
        if route.success and not route.stale and route.payload["routes"][0]["distance_km"] <= 100:
            alternatives = fetch(router, {**route_parameters, "alternatives": True})
            if alternatives.success and not alternatives.stale:
                route = alternatives
                d["route_alternatives_note"] = "Up to three distinct provider geometries; fewer may exist. Scenic quality, road access and current traffic are unverified."
            else:
                results.append(alternatives)
                d["route_alternatives_note"] = "Alternative comparison unavailable; retaining the single-route result. Recheck before departure."
        elif route.success:
            d["route_alternatives_note"] = "Alternative comparison requires a current single-route result of at most 100 km; longer journeys retain the single route."
        attach("route_result",route)
        if route.success:
            selected = next((r for r in route.payload["routes"] if r.get("route_id") == d.get("selected_route_id")), None)
            if selected is None and not (d.get("route_choice_confirmed") or d.get("route_choice_required")):
                selected = route.payload["routes"][0]
            if selected is not None:
                d["selected_route_id"] = selected.get("route_id")
                d.update(distance_km=selected["distance_km"],travel_hours=selected["duration_hours"],
                    distance_basis="Provider-calculated route; duration is a model estimate, closures and motorcycle legality unverified.")
                if not route.stale:
                    detour_from = (router, route_parameters, selected)
            else:
                d.update(selected_route_id=None, route_choice_required=True, distance_km=None, travel_hours=None,
                    distance_basis="The previous route choice is unavailable; choose again before relying on a travel allowance.")
                d["route_alternatives_note"] += " The previous choice changed; choose again. No alternative was substituted."
        elif d.get("route_choice_confirmed") or d.get("route_choice_required"):
            d.update(selected_route_id=None, route_choice_required=True, distance_km=None, travel_hours=None,
                distance_basis="The chosen route is unavailable. Recheck and choose again; no alternative was substituted.")
    else:
        d.pop("origin_location", None)
        d.update(distance_km=None, travel_hours=None, distance_basis="No verified route or distance for the current trip settings.")
        attach("route_result",ProviderResult("google_routes","routing",error="unambiguous_origin_and_destination_coordinates_required"))
    try:
        weather = weather_result(d,state,force=force and not cached_only("weather"),cache_only=cached_only("weather")) if coords else ProviderResult("google_weather","weather",error="destination_coordinates_required")
    except Exception:
        # An adapter fault must not discard the saved plan or other research.
        weather = ProviderResult("google_weather","weather",error="weather_unavailable")
    attach("weather_result",weather)
    d["weather"] = {**weather.payload,"summary":weather.payload.get("summary","Current weather for these dates is unverified. Recheck nearer departure."),
                    "confidence":weather.confidence,"freshness":weather.freshness}
    d["weather_proposals"] = replan_proposals(weather)
    d["factors"]["Weather"] = "Unknown"
    if weather.error == "outside_forecast_window" and coords:
        try:
            climate = climate_result(d,state,force=force and not cached_only("climate"),cache_only=cached_only("climate"))
        except Exception:
            climate = ProviderResult("open_meteo_climate","climate",error="climate_unavailable")
        attach("climate_result",climate)
        if climate.success:
            d["climate"] = climate.payload
            d["weather"]["summary"] = climate.payload["summary"]
            d["factors"]["Weather"] = f"Usually {climate.payload['average_min_temp']}–{climate.payload['average_max_temp']} °C, rain on {climate.payload['rainy_day_percent']}% of days"
    if d["weather_proposals"]:
        d["score"] -= 8
        d["factors"]["Weather"] = "Weather risks; review proposed changes"
    categories = ["attraction","camping","fuel","hospital","service"]
    if value(state,"find_restaurants"):
        categories.append("restaurant")
    # Owner decision 2026-11-13: places and hotels come from Google Places only, with no other provider as a fallback.
    places = fetch(GooglePlacesNearby(),{"latitude":d["lat"],"longitude":d["lon"],"categories":categories}) if coords else ProviderResult("google_places_nearby","places",error="destination_coordinates_required")
    routes = d.get("route_result",{}).get("payload",{}).get("routes",[])
    route_points = (next((r for r in routes if r.get("route_id") == d.get("selected_route_id")),
        routes[0] if routes and not d.get("route_choice_required") else {}).get("geometry") or {}).get("coordinates",[])
    if d.pop("activity_ids", None):  # last time's Google names: only a current answer may bring them back
        d["activities"] = (lookup(d["name"]) or {}).get("activities", [])
    if places.success:
        history = history_for(user)
        places.payload["places"] = rank_places(user,places.payload["places"],interests=value(state,"preferred_trip_style",[]),
            route=route_points,visited_names=history["visits"],weather_risks=d["weather_proposals"],only_new=value(state,"only_new_places",False))
        if detour_from:
            add_road_detours(fetch, *detour_from, places.payload["places"])
        sights = [p for p in places.payload["places"] if p["category"] not in {"fuel","hospital","service","restaurant","permit_office"}][:8]
        if sights:
            d["activities"], d["activity_ids"] = [p["name"] for p in sights], {p["name"]: p["id"] for p in sights if p.get("id")}
    attach("places_result",places)
    attach("permit_result",PermitProvider().lookup(value(state,"permit_place",d["name"]),start_date=value(state,"available_start_date")))
    start,end = value(state,"available_start_date"),value(state,"available_end_date")
    people = value(state,"number_of_travelers",1)
    hotels = fetch(GoogleLodging(),{"latitude":d["lat"],"longitude":d["lon"]}) if coords else ProviderResult("google_lodging","hotels",error="destination_coordinates_required")
    for option in hotels.payload.get("options",[]):  # this trip's dates, never stored in the shared Google cache
        option.update(hotel_price_links(state,option.get("name",""),d.get("name","")))
    attach("hotels_result",hotels)
    flight = ProviderResult("skyscanner","flights",error="origin_and_destination_airport_codes_and_dates_required")
    airports = [value(state,"origin_airport"), value(state,"destination_airport")]
    if not all(airports) and coords and origin and start and (d.get("distance_km") or 0) < SHORT_TRIP_KM:
        flight = ProviderResult("skyscanner","flights",error="short_trip_no_flight_searched")
    elif not all(airports) and coords and origin and start and not AmadeusAirports().unavailable_reason():
        for index, (lat, lon) in enumerate((origin, (d["lat"], d["lon"]))):  # the main airport near each end
            found = fetch(AmadeusAirports(),{"latitude":lat,"longitude":lon})
            results.append(found)
            airports[index] = airports[index] or next(iter(found.payload.get("airports") or []), {}).get("code")
        d["flight_airports"] = {"origin": airports[0], "destination": airports[1], "basis": "Main airport near each end (Amadeus)"}
        if airports[0] and airports[0] == airports[1]:
            flight = ProviderResult("skyscanner","flights",error="same_airport_at_both_ends")
    if all(airports) and airports[0] != airports[1] and start:
        providers, wanted = flight_providers(), {"origin":airports[0],"destination":airports[1],"departure_date":start,"return_date":end,"adults":people}
        # the next source answers when one fails, is over its monthly cap or finds no flight
        flight = fetch(providers[0],wanted) if len(providers) == 1 else fetch_any(providers,wanted,found=lambda r: bool(r.payload.get("options")))
    attach("flights_result",flight)  # without a Skyscanner key, the Google Flights link carries the live prices
    attach("trains_result",fetch(IndianRailProvider(),{"origin":value(state,"origin"),"destination":d["name"],"date":start}))
    attach("buses_result",ProviderResult("operator_links","buses",error="live_bus_inventory_not_configured",payload={"options":[],"availability":"UNKNOWN"}))
    d["external_links"] = external_links(state,d)
    d["budget"] = budget_for(state,d)
    d["mode_comparison"] = [{"mode":mode,"budget":budget_for({**state,"transport_mode":{"value":mode}},d),
                             "availability":"UNKNOWN" if mode in {"train","flight"} else "Route legality and conditions unverified"}
                            for mode in value(state,"compare_modes",[])]
    d["map"] = map_features(d)
    d["quality"] = quality_contract(results)
    return d, results


NOT_NEEDED = {"short_trip_no_flight_searched", "same_airport_at_both_ends"}  # not a gap in the data: nothing to search
SHORT_TRIP_KM = 350  # closer than this by road, flights are not searched (the airport run would eat the time saved)


def flight_providers():
    """Every flight source with a saved key, best coverage first: Google Flights via SerpApi (all Indian airlines, IndiGo
    included; owner 2026-12-02), then Skyscanner, then Amadeus (Air India only). With none, Skyscanner reports the missing key."""
    ready = [p for p in (SerpApiFlights(), SkyscannerFlights(), AmadeusFlights()) if not p.unavailable_reason()]
    return ready or [SkyscannerFlights()]


def quality_contract(results):
    return {"verified":[r.category for r in results if r.success and not r.stale and r.status == "ok" and r.category not in {"web","destinations","permits","stays_guide"}],
            "research_leads":[r.category for r in results if r.success and r.category in {"web","destinations","stays_guide"}],
            "estimated":["budget", "travel duration", "local travel allowance"],
            "unavailable":[{"category":r.category,"reason":r.error or "unverified"} for r in results if (not r.success or r.error) and r.error not in NOT_NEEDED],
            "not_needed":[{"category":r.category,"reason":r.error} for r in results if r.error in NOT_NEEDED],
            "freshness":[{"category":r.category,"freshness":r.freshness,"retrieved_at":r.retrieved_at,"expires_at":r.expires_at} for r in results],
            "recheck":["Weather and official warnings", "Road closures and vehicle legality", "Hotel/transport price and availability", "Permits, opening hours and entry requirements"]}
