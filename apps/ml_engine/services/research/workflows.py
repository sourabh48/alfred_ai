"""Specialised research workflows on the shared planner and runner (Research Intelligence R5).

A workflow is detected from the question by fixed words, never by page text. It sets how fresh and how authoritative its
facts must be, adds tasks from the same source menu, and may add later tasks from what an earlier one returned (the
night ride: places, then the route between them, then stops along it). Official starting pages were each opened with the
page reader on 2026-12-22 (the GST, 112 and passport portals gave no readable text and are not listed); a page that
stops loading shows as a failed task.
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timedelta
from urllib.parse import quote_plus, urlsplit

from django.utils import timezone

from .claims import claim
from .evidence import site

OFFICIAL_SUFFIXES = (".gov", ".gov.in", ".nic.in", ".gov.uk", ".mil")
BREAKS = timedelta(hours=1)  # riding time Google gives has no stops in it
STOP_EVERY_KM = 80
STOP_RADIUS_M = 5000
STOP_KINDS = (("fuel", "Fuel"), ("restaurant", "Food"), ("shop", "Shop"), ("hospital", "Hospital"))

KINDS = {  # kind -> (label, how fresh its facts must be)
    "travel_route": ("Travel and route", "route"), "health": ("Hospitals and emergency", "emergency_contact"),
    "financial": ("Stocks and companies", "company_financials"), "career": ("Career and job market", "job_market"),
    "government": ("Government and rules", "government_rule"), "technical": ("Software and technology", "software_compatibility"),
    "product": ("Product compatibility", "product_compatibility"), "general": ("General", "general"),
}
PATTERNS = (
    ("travel_route", r"\bfrom\s+[A-Z].+?\bto\s+[A-Z].*"),
    ("health", r"(?i)\b(?:hospitals?|emergency|ambulance|trauma centre|casualty)\b"),
    ("financial", r"(?i)\b(?:stocks?|shares?|earnings|revenue|dividend|market cap)\b|\b[A-Z]{2,12}\.(?:NS|BO)\b"),
    ("career", r"(?i)\b(?:jobs?|hiring|openings?|vacanc(?:y|ies)|job market|recruit\w*)\b"),
    ("government", r"(?i)\b(?:registration|register|licence|license|permit|passport|government|regulations?|gst|rto|visa rules?)\b"),
    ("technical", r"(?i)\b(?:java|spring|python|django|node|kotlin|sql|api|library|framework|compiler|sdk)\b"),
    ("product", r"(?i)\b(?:compatible|compatibility|fit on|fits|works with)\b"),
)
OFFICIAL_PAGES = (  # (question pattern, official or primary starting page)
    (r"(?i)\bspring\s*boot\b", "https://docs.spring.io/spring-boot/system-requirements.html"),
    (r"(?i)\bjava\b.*\b(?:support|lts|version|release)\b|\b(?:support|lts|release)\b.*\bjava\b", "https://www.oracle.com/java/technologies/java-se-support-roadmap.html"),
    (r"(?i)\bpython\b.*\b(?:version|support|end of life)\b", "https://devguide.python.org/versions/"),
    (r"(?i)\bdjango\b", "https://www.djangoproject.com/download/"),
    (r"(?i)\b(?:vehicle|bike|motorcycle|car)\b.*\bregist|\bregist\w*.*\b(?:vehicle|bike|motorcycle|car)\b|\brto\b", "https://parivahan.gov.in/"),
)
OFFICIAL_DOMAINS = {site(url) for _, url in OFFICIAL_PAGES} | {"openjdk.org", "python.org", "oracle.com", "spring.io", "microsoft.com",
                                                               "royalenfield.com", "sec.gov", "rbi.org.in", "sebi.gov.in"}
SYMBOL = re.compile(r"\b[A-Z]{2,12}\.(?:NS|BO)\b|\b[A-Z]{1,5}\b(?=\s+(?:stock|shares?)\b)|(?<=\$)[A-Z]{1,5}\b")
_PLACE = r"([A-Z][\w'.-]*(?:[ ,]+[A-Z][\w'.-]*){0,4})"
ROUTE = re.compile(rf"\b[Ff]rom\s+{_PLACE}\s+to\s+{_PLACE}")
NEAR = re.compile(rf"\b(?:in|near|at|around)\s+{_PLACE}")
ARRIVE = re.compile(r"(?i)\b(?:by|before)\s+(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)")
MAX_KM = re.compile(r"(?i)\b(\d{2,4})\s*(?:km|kilomet(?:er|re)s?)\b")
RIDE = re.compile(r"(?i)\b(?:motorcycle|motorbike|bike|ride|riding|pillion|hunter|bullet)\b")
ALWAYS_OPEN = re.compile(r"(?i)\b24\s*(?:hours|hrs|h\b|x\s*7|/\s*7)|\bround the clock\b")


def detect(question: str) -> str:
    return next((kind for kind, pattern in PATTERNS if re.search(pattern, question)), "general")


def claim_kind(kind: str) -> str:
    return KINDS.get(kind, KINDS["general"])[1]


def limits(kind: str) -> dict:
    """The workflow's own default limits; the owner's choices override them."""
    if kind == "travel_route":  # two place names, one route, five stop searches
        return {"max_paid_calls": 8, "max_queries": 20, "max_sources": 60, "max_page_reads": 6}
    if kind == "health":
        return {"max_paid_calls": 2, "max_sources": 30}
    return {}


def category(url: str, otherwise: str = "unknown") -> str:
    host = (urlsplit(url).hostname or "").lower()
    return "official" if host.endswith(OFFICIAL_SUFFIXES) or site(url) in OFFICIAL_DOMAINS else otherwise


def tasks(kind: str, question: str, user_email: str = "") -> list:
    """(provider, params) the workflow adds to the plan."""
    found = [("page_read", {"url": url, "about": question}) for pattern, url in OFFICIAL_PAGES if re.search(pattern, question)][:3]
    if kind == "travel_route" and (match := ROUTE.search(question)):
        found += [("google_geocode", {"name": match[1].strip(" ,."), "role": "origin"}),
                  ("google_geocode", {"name": match[2].strip(" ,."), "role": "destination"})]
    if kind == "health" and (match := NEAR.search(question)):
        found.append(("google_geocode", {"name": match[1].strip(" ,."), "role": "near"}))
    if kind == "financial" and (match := SYMBOL.search(question)):
        found.append(("stock_packet", {"symbol": match[0]}))
        if "." not in match[0]:
            found.append(("sec_filings", {"symbol": match[0], "contact": user_email}))
    if kind == "career":
        found.append(("job_sites", {"query": question}))
    return found


def _km(a, b) -> float:
    """Straight-line kilometres between two [lon, lat] points."""
    lon1, lat1, lon2, lat2 = map(math.radians, (*a[:2], *b[:2]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def along(points: list, every=STOP_EVERY_KM, most=5) -> list:
    """(km from the start by the drawn line, [lon, lat]) at the start, about every `every` km, and the end."""
    total, marks = 0.0, [(0.0, points[0])]
    for before, point in zip(points, points[1:]):
        total += _km(before, point)
        if total - marks[-1][0] >= every:
            marks.append((total, point))
    if total - marks[-1][0] > every / 4 or len(marks) == 1:
        marks.append((total, points[-1]))
    else:
        marks[-1] = (total, points[-1])
    if len(marks) > most:
        marks = [marks[round(i * (len(marks) - 1) / (most - 1))] for i in range(most)]
    return marks


def _data(sources, provider, **match):
    return [s for s in sources if s["provider"] == provider and all(s["data"].get(k) == v for k, v in match.items())]


def expand(kind: str, question: str, plan: list, sources: list) -> list:
    """Later tasks, from what earlier ones returned. Safe to call again after a restart: nothing is added twice."""
    have = {t["provider"] for t in plan}
    if kind == "health" and "google_places_nearby" not in have and (near := _data(sources, "google_places", role="near")):
        d = near[0]["data"]
        return [("google_places_nearby", {"latitude": d["lat"], "longitude": d["lon"], "radius_m": 10000, "categories": ["hospital"], "km": 0})]
    if kind != "travel_route":
        return []
    start, end = _data(sources, "google_places", role="origin"), _data(sources, "google_places", role="destination")
    if "google_routes" not in have and start and end:
        return [("google_routes", {"start": [start[0]["data"]["lon"], start[0]["data"]["lat"]], "end": [end[0]["data"]["lon"], end[0]["data"]["lat"]],
                                   "mode": "motorcycle" if RIDE.search(question) else "car"})]
    routes = _data(sources, "google_routes")
    if "google_places_nearby" not in have and routes and routes[0]["data"].get("points"):
        return [("google_places_nearby", {"latitude": round(point[1], 5), "longitude": round(point[0], 5), "radius_m": STOP_RADIUS_M,
                                          "categories": [name for name, _ in STOP_KINDS], "km": round(km)})
                for km, point in along(routes[0]["data"]["points"])]
    if "google_places_nearby" in have and not any(t["provider"] == "page_read" and t["params"].get("stop") for t in plan):
        return [("page_read", {"url": s["data"]["website"], "about": "open hours timings 24 hours", "stop": s["url"]})
                for s in chosen_stops(question, sources) if s["data"].get("website")]
    return []


def schedule(question: str, route: dict, today=None):
    """(arrive by, leave by, arrival day given) from "arriving by 7 AM"; None when no arrival time is asked for."""
    match = ARRIVE.search(question)
    if not match or int(match[1]) > 12 or int(match[2] or 0) > 59:
        return None
    hour = int(match[1]) % 12 + (12 if match[3].lower().startswith("p") else 0)
    day = (today or timezone.localdate()) + timedelta(days=1)  # the date is not asked for: tomorrow is assumed and said so
    arrive = datetime(day.year, day.month, day.day, hour, int(match[2] or 0))
    return arrive, arrive - timedelta(hours=route["duration_hours"]) - BREAKS


def open_at(periods: list, when: datetime):
    """True, False, or None when Google lists no hours. Google's day 0 is Sunday; times are the place's local time."""
    if not periods:
        return None
    week = 7 * 24 * 60
    minute = lambda p: ((p.get("day", 0) * 24 + p.get("hour", 0)) * 60 + p.get("minute", 0))
    now = ((when.weekday() + 1) % 7 * 24 + when.hour) * 60 + when.minute
    for period in periods:
        if "open" not in period:
            continue
        if "close" not in period:  # Google's way of saying always open
            return True
        start, end = minute(period["open"]), minute(period["close"])
        if (now - start) % week < (end - start) % week:
            return True
    return False


def _timed_stops(question, sources):
    """Each mapped stop with its estimated arrival time and whether Google lists it open then."""
    routes = _data(sources, "google_routes")
    plan = schedule(question, routes[0]["data"]) if routes else None
    out = []
    for stop in _data(sources, "google_places_nearby"):
        eta = None
        if plan and routes[0]["data"]["distance_km"]:
            share = min(1, stop["data"].get("km", 0) / routes[0]["data"]["distance_km"])
            eta = plan[1] + timedelta(hours=routes[0]["data"]["duration_hours"] * share)
        out.append((stop, eta, open_at(stop["data"].get("periods"), eta) if eta else None))
    return out


def chosen_stops(question, sources) -> list:
    """One stop of each kind near each point: open at arrival first, then unknown hours; a closed one only if nothing else."""
    best = {}
    for stop, _, is_open in _timed_stops(question, sources):
        key = (stop["data"].get("km"), stop["data"].get("category"))
        rank = {True: 0, None: 1, False: 2}[is_open]
        if key not in best or rank < best[key][0]:
            best[key] = (rank, stop)
    return [stop for _, stop in sorted(best.values(), key=lambda item: (item[1]["data"].get("km", 0), item[1]["data"].get("category", "")))]


def claims(kind: str, question: str, plan: list, sources: list) -> list:
    """The workflow's own findings: route figures, limits, timing, stops with their hours and the gaps left."""
    out = []
    if kind == "financial":
        out += [claim(s["title"], "company_financials", [{"url": s["url"] , "quote": s["excerpt"]}]) for s in _data(sources, "stock_packet")[:10]]
    if kind == "health":
        for s in _data(sources, "google_places_nearby")[:8]:
            out.append(claim(f"{s['title']} is mapped as a hospital; {s['data'].get('opening_hours') or 'its hours are not listed'}.",
                             "emergency_contact", [{"url": s["url"], "quote": s["excerpt"]}]))
        if out:
            out.append(claim("Phone ahead: ALFRED has not confirmed that any of these has a casualty or emergency department.",
                             "emergency_contact", inferred=True, gap=True))
    if kind != "travel_route":
        return out
    routes = _data(sources, "google_routes")
    if not routes:
        return [claim("No route was worked out, so distance, timing and stops are unknown.", "route", gap=True)]
    route, data = routes[0], routes[0]["data"]
    support = [{"url": route["url"], "quote": route["excerpt"]}]
    out.append(claim(f"The route is {data['distance_km']} km and about {data['duration_hours']} hours of riding.", "route", support))
    if (limit := MAX_KM.search(question)):
        within = data["distance_km"] <= int(limit[1])
        out.append(claim(f"It is {'within' if within else 'over'} the {limit[1]} km limit you set.", "route", support, inferred=True, gap=not within))
    if (plan_times := schedule(question, data)):
        arrive, leave = plan_times
        out.append(claim(f"To arrive by {arrive:%H:%M} on {arrive:%A %d %B}, leave by about {leave:%H:%M}. This allows one hour for stops "
                         "and assumes Google's usual riding time.", "route", support, inferred=True))
    timed = {stop["url"]: (eta, is_open) for stop, eta, is_open in _timed_stops(question, sources)}
    pages = {t["params"]["stop"]: t["params"]["url"] for t in plan if t["provider"] == "page_read" and t["params"].get("stop") and t["status"] == "ok"}
    stops = chosen_stops(question, sources)
    for stop in stops:
        eta, is_open = timed.get(stop["url"], (None, None))
        label = dict(STOP_KINDS).get(stop["data"].get("category"), "Stop")
        where = f"{label}: {stop['title']}, about {stop['data'].get('km', 0)} km along"
        hours = stop["data"].get("opening_hours")
        when = "" if eta is None else f" You would pass at about {eta:%H:%M}."
        if not hours:
            out.append(claim(f"{where}. Google lists no opening hours.{when}", "opening_hours", [{"url": stop["url"], "quote": stop["excerpt"]}], gap=True))
            continue
        state = "" if is_open is None else (" It is listed as open then." if is_open else " It is listed as CLOSED then.")
        entry = [{"url": stop["url"], "quote": stop["excerpt"]}]
        own = next((s for s in sources if s["url"] == pages.get(stop["url"])), None)
        always = "Open 24 hours" in hours
        if own and always and ALWAYS_OPEN.search(own["excerpt"]):  # shortcut: only "24 hours" is matched on a business's page
            entry.append({"url": own["url"], "quote": own["excerpt"][:300]})
        note = "" if len(entry) > 1 else " The business's own page did not confirm the hours."
        out.append(claim(f"{where}. Hours on Google Maps: {hours}.{when}{state}{note}", "opening_hours", entry, gap=is_open is False or len(entry) == 1))
    def usable(s):  # listed open at arrival; with no arrival time asked for, any listed hours will do
        eta, is_open = timed.get(s["url"], (None, None))
        return bool(is_open) if eta else bool(s["data"].get("opening_hours"))
    covered = {(s["data"].get("km"), s["data"].get("category")) for s in stops if usable(s)}
    for task in (t for t in plan if t["provider"] == "google_places_nearby"):
        km = task["params"].get("km")
        missing = [label.lower() for name, label in STOP_KINDS[:3] if (km, name) not in covered]
        if task["status"] != "ok":
            out.append(claim(f"Stops near km {km} could not be looked up, so none is known there.", "opening_hours", gap=True))
        elif missing:
            out.append(claim(f"Gap: no {' or '.join(missing)} stop listed as open near km {km}.", "opening_hours", inferred=True, gap=True))
    return out


def map_link(origin, destination=None, mode="") -> str:
    """A Google Maps link of our own for one place or one route, so each result has its own address."""
    if destination is None:
        return f"https://www.google.com/maps/search/?api=1&query={quote_plus(origin)}"
    return (f"https://www.google.com/maps/dir/?api=1&origin={origin[1]},{origin[0]}&destination={destination[1]},{destination[0]}"
            f"&travelmode={'two-wheeler' if mode == 'motorcycle' else 'driving'}")
