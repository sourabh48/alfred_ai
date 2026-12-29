"""Offline country and state matching from the bundled dr5hn world dataset (ODbL-1.0).

No network calls: names and coordinates are matched against static/vendor/world/world.json.
"""
import json
import re
import unicodedata
from functools import lru_cache
from math import asin, cos, radians, sin, sqrt
from pathlib import Path

from django.conf import settings

# The code folder: under native settings BASE_DIR is the data folder, which has no static files.
WORLD_FILE = Path(getattr(settings, "ASSET_DIR", settings.BASE_DIR)) / "static" / "vendor" / "world" / "world.json"
MAX_CENTROID_KM = 1000  # beyond this the point is open sea, not a state

# Everyday country names the dataset spells another way. Keys are as _key() leaves them.
COUNTRY_ALIASES = {
    "uk": "GB", "u k": "GB", "great britain": "GB", "britain": "GB", "usa": "US", "u s": "US", "u s a": "US", "america": "US",
    "united states of america": "US", "uae": "AE", "u a e": "AE", "emirates": "AE", "bharat": "IN", "holland": "NL",
    "czechia": "CZ", "turkiye": "TR", "burma": "MM", "korea": "KR", "hong kong": "HK", "macau": "MO", "macao": "MO",
    "vatican": "VA", "vatican city": "VA", "bahamas": "BS", "gambia": "GM", "swaziland": "SZ", "cabo verde": "CV",
    "cote d ivoire": "CI", "east timor": "TL", "viet nam": "VN", "russian federation": "RU",
}
# Well-known cities typed without a country. The city everyone means is listed ("Paris" is France); a country or state
# written beside it always wins. The part after the dash is the state as the dataset names it.
# shortcut: a short hand-made list, not every town; bundle a city dataset if many trips stay without a country.
_CITIES = """
IN-Andhra Pradesh: Visakhapatnam, Vizag, Vijayawada, Tirupati
IN-Assam: Guwahati
IN-Bihar: Patna, Bodh Gaya
IN-Goa: Panaji, Panjim
IN-Gujarat: Ahmedabad, Surat, Vadodara, Dwarka
IN-Haryana: Gurugram, Gurgaon
IN-Himachal Pradesh: Manali, Shimla, Dharamshala, Dharamsala, Kasol, Spiti
IN-Jammu and Kashmir: Srinagar, Gulmarg, Pahalgam
IN-Jharkhand: Ranchi
IN-Karnataka: Bengaluru, Bangalore, Mysuru, Mysore, Mangaluru, Mangalore, Coorg, Kodagu, Chikmagalur, Chikkamagaluru, Hampi, Gokarna
IN-Kerala: Kochi, Cochin, Munnar, Wayanad, Thiruvananthapuram, Trivandrum, Kozhikode, Alappuzha, Alleppey
IN-Ladakh: Leh
IN-Madhya Pradesh: Bhopal, Indore, Khajuraho
IN-Maharashtra: Mumbai, Bombay, Pune, Nagpur, Nashik, Lonavala, Mahabaleshwar
IN-Meghalaya: Shillong, Cherrapunji
IN-Odisha: Bhubaneswar, Puri
IN-Puducherry: Pondicherry
IN-Punjab: Amritsar, Ludhiana
IN-Rajasthan: Jaipur, Udaipur, Jodhpur, Jaisalmer, Pushkar
IN-Sikkim: Gangtok
IN-Tamil Nadu: Chennai, Madras, Coimbatore, Madurai, Ooty, Kodaikanal, Rameswaram, Kanyakumari
IN-Telangana: Hyderabad
IN-Uttar Pradesh: Lucknow, Varanasi, Agra, Noida, Ayodhya
IN-Uttarakhand: Rishikesh, Haridwar, Dehradun, Mussoorie, Nainital
IN-West Bengal: Kolkata, Calcutta, Darjeeling
IN: New Delhi
AE: Dubai, Abu Dhabi, Sharjah
AT: Vienna
AU: Sydney, Melbourne, Brisbane, Perth, Adelaide
BD: Dhaka
BE: Brussels
BR: Rio de Janeiro
BT: Thimphu, Paro
CA: Toronto, Vancouver, Montreal
CH: Zurich, Geneva, Interlaken
CN: Beijing, Shanghai
CZ: Prague
DE: Berlin, Munich, Frankfurt, Hamburg
DK: Copenhagen
EG: Cairo
ES: Madrid, Barcelona
FI: Helsinki
FR: Paris, Nice
GB: London, Edinburgh, Manchester
GR: Athens, Santorini
HU: Budapest
ID: Jakarta, Bali
IE: Dublin
IS: Reykjavik
IT: Rome, Milan, Venice, Florence
JP: Tokyo, Kyoto, Osaka
KE: Nairobi
KH: Siem Reap
KR: Seoul
LK: Colombo, Kandy
MY: Kuala Lumpur, Langkawi
NL: Amsterdam
NO: Oslo
NP: Kathmandu, Pokhara
NZ: Auckland, Queenstown
OM: Muscat
PT: Lisbon
QA: Doha
RU: Moscow
SE: Stockholm
TH: Bangkok, Phuket, Pattaya, Krabi, Chiang Mai
TR: Istanbul, Cappadocia
US: New York, New York City, Los Angeles, San Francisco, Las Vegas, Chicago, Seattle, Boston
VN: Hanoi, Ho Chi Minh City, Da Nang
ZA: Cape Town, Johannesburg
"""


def _key(text):
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.casefold()).split())


@lru_cache(maxsize=1)
def _world():
    data = json.loads(WORLD_FILE.read_text(encoding="utf-8"))
    countries = {row[0]: {"code": row[0], "name": row[2], "flag": row[3]} for row in data["countries"]}
    by_name = {_key(row[2]): row[0] for row in data["countries"]}
    by_iso3 = {row[1]: row[0] for row in data["countries"]}
    states, state_names = [], {}
    for country, code, name, lat, lng in data["states"]:
        state = {"country": country, "code": code, "name": name, "lat": lat, "lng": lng}
        states.append(state)
        state_names.setdefault(_key(name), []).append(state)
    return countries, by_name, by_iso3, states, state_names


@lru_cache(maxsize=1)
def _cities():
    """{city key: (country code, state row or None)}"""
    states = {(state["country"], state["name"]): state for state in _world()[3]}
    found = {}
    for line in _CITIES.strip().splitlines():
        place, names = line.split(": ", 1)
        code, _, state = place.partition("-")
        found.update({_key(name): (code, states[code, state] if state else states.get((code, name.strip()))) for name in names.split(",")})
    return found


def _result(country_code, state=None):
    countries = _world()[0]
    country = countries.get(country_code)
    if not country:
        return None
    return {
        "country_code": country["code"], "country": country["name"], "flag": country["flag"],
        "state_code": state["code"] if state else "", "state": state["name"] if state else "",
    }


def match_text(text):
    """Match a free-text place such as "Manali, Himachal Pradesh", "London, UK" or just "Paris"."""
    _, by_name, by_iso3, _, state_names = _world()
    raw_parts = [part.strip() for part in re.split(r"[,;/|\n]+", str(text or "")) if part.strip()]
    if not raw_parts:
        return None
    parts = [(raw, _key(raw)) for raw in raw_parts]
    if len(parts) > 1:
        parts.append((str(text), _key(text)))
    country, country_part = None, None
    for raw, key in reversed(parts):
        name = key.removeprefix("the ")
        country = (by_name.get(key) or by_name.get(name) or COUNTRY_ALIASES.get(name)
                   or ((by_iso3.get(raw) or ("US" if raw == "US" else None)) if raw.isupper() else None))
        if country:
            country_part = key
            break
    cities = _cities()
    if len(parts) == 1 and not country and parts[0][1] in cities:
        return _result(*cities[parts[0][1]])  # "Kochi" alone is the Indian city, not Japan's prefecture of that name
    for raw, key in reversed(parts):
        if key == country_part:
            continue
        candidates = [s for s in state_names.get(key, []) if not country or s["country"] == country]
        if len(candidates) == 1:  # an ambiguous name such as "Punjab" with no country stays unmatched
            return _result(candidates[0]["country"], candidates[0])
    for _, key in reversed(parts):
        if key in cities and country in (None, cities[key][0]):
            return _result(*cities[key])
    return _result(country) if country else None


def match_point(latitude, longitude):
    """Nearest state centroid to a coordinate."""
    # shortcut: centroid distance, not boundaries, so points near a border can land in the neighbour; use polygons if that matters.
    if latitude is None or longitude is None:
        return None
    lat, lng = radians(float(latitude)), radians(float(longitude))
    best, best_km = None, MAX_CENTROID_KM
    for state in _world()[3]:
        if state["lat"] is None or state["lng"] is None:
            continue
        b, c = radians(state["lat"]), radians(state["lng"])
        km = 6371 * 2 * asin(sqrt(sin((b - lat) / 2) ** 2 + cos(lat) * cos(b) * sin((c - lng) / 2) ** 2))
        if km < best_km:
            best, best_km = state, km
    return _result(best["country"], best) if best else None


def match_place(text="", latitude=None, longitude=None):
    """Prefer an exact name match; fall back to coordinates."""
    return match_text(text) or match_point(latitude, longitude)


def visited_regions(plans, logs):
    """Countries and states reached: every trip log, plus completed or ongoing plans."""
    places = [match_place(log.location_name, log.latitude, log.longitude) or match_text(log.travel_plan.destination) for log in logs]
    places += [match_text(plan.destination) for plan in plans if plan.status in {"completed", "on_trip"}]
    places = [place for place in places if place]
    return {
        "countries": len({place["country_code"] for place in places}),
        "states": len({(place["country_code"], place["state"]) for place in places if place["state"]}),
    }
