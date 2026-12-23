from alfred_ai.services import personal_keys
from datetime import timedelta
import os
import re

from .base import Provider, ProviderError, number, request_json
from .web import public_place

GOOGLE_KEY = "TRAVEL_GOOGLE_MAPS_API_KEY"


def google_headers(field_mask):
    return {"X-Goog-Api-Key": personal_keys.get(GOOGLE_KEY), "Content-Type": "application/json", "X-Goog-FieldMask": field_mask}


def google_unavailable():
    return "" if personal_keys.get(GOOGLE_KEY) else "missing_TRAVEL_GOOGLE_MAPS_API_KEY"


class GooglePlaceSearch(Provider):
    """Place names to map positions with Google Places text search (owner decision 2026-11-14: Google only)."""
    name = "google_places"
    category = "geocoding"
    source_url = "https://www.google.com/maps"
    attribution = "Powered by Google"
    ttl = timedelta(days=1)  # it answers with names and addresses too; only the coordinates may stay longer (google_keep)
    allowed_parameters = {"name", "country_code"}
    limits = {"minute": 10, "hour": 60, "day": 200, "month": 3000}

    def unavailable_reason(self):
        return google_unavailable()

    def parameters(self, parameters):
        # Rejected before query() logs a network call, so a bad name never uses budget or backs off the provider.
        clean = super().parameters(parameters)
        if not public_place(clean.get("name")):
            raise ProviderError("invalid_location")
        return clean

    def fetch(self, p):
        body = {"textQuery": public_place(p.get("name")), "pageSize": 5}
        if p.get("country_code"):
            body["regionCode"] = p["country_code"]
        return request_json("POST", "https://places.googleapis.com/v1/places:searchText", json=body,
                            headers=google_headers("places.id,places.displayName,places.formattedAddress,places.location"))

    def normalize(self, raw, p):
        places = []
        for item in (raw.get("places") or [])[:5]:
            places.append({"id": str(item["id"])[:200], "name": str((item.get("displayName") or {}).get("text") or "")[:160],
                "lat": number(item["location"]["latitude"], low=-90, high=90), "lon": number(item["location"]["longitude"], low=-180, high=180),
                "region": str(item.get("formattedAddress") or "")[:200], "country": "", "country_code": ""})
        return {"locations": places, "ambiguous": len(places) > 1}


class _ByPlaceID(Provider):
    category = "geocoding"
    source_url = "https://www.google.com/maps"
    attribution = "Powered by Google"
    allowed_parameters = {"place_id"}
    min_interval = 0  # a trip's sights are looked up one after another in the background

    def unavailable_reason(self):
        return google_unavailable()

    def parameters(self, parameters):
        clean = super().parameters(parameters)
        if not re.fullmatch(r"[A-Za-z0-9_-]{4,200}", str(clean.get("place_id") or "")):  # it goes into the address path
            raise ProviderError("invalid_parameters")
        return clean


class GooglePlaceName(_ByPlaceID):
    """The current name and position of a place whose ID a saved trip kept."""
    name = "google_place_names"
    ttl = timedelta(days=1)
    limits = {"minute": 40, "hour": 120, "day": 300, "month": 3000}

    def fetch(self, p):
        return request_json("GET", f"https://places.googleapis.com/v1/places/{p['place_id']}", headers=google_headers("id,displayName,location"))

    def normalize(self, raw, p):
        name = str((raw.get("displayName") or {}).get("text") or "")[:160]
        if not name:
            raise ProviderError("malformed_response")
        return {"locations": [{"id": p["place_id"], "name": name, "lat": number(raw["location"]["latitude"], low=-90, high=90),
                               "lon": number(raw["location"]["longitude"], low=-180, high=180)}]}


class GoogleAddress(_ByPlaceID):
    """The Geocoding API's address and position for one place ID. Google allows one user's own copy to stay for good, so the
    answer never enters the cache that everyone on this PC shares."""
    name = "google_geocoding"
    cacheable = False
    limits = {"minute": 40, "hour": 200, "day": 500, "month": 5000}

    def fetch(self, p):
        return request_json("GET", f"https://geocode.googleapis.com/v4/geocode/places/{p['place_id']}", params={"languageCode": "en"},
                            headers=google_headers("formattedAddress,location"))

    def normalize(self, raw, p):
        address = str(raw.get("formattedAddress") or "")[:300]
        if not address:
            raise ProviderError("malformed_response")
        return {"address": address, "lat": number(raw["location"]["latitude"], low=-90, high=90),
                "lon": number(raw["location"]["longitude"], low=-180, high=180)}
