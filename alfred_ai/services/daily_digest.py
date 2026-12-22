"""ASSIST2-015: today's weather for the person's city and a short general news digest, for Home. Read only.

Only providers ALFRED already uses: Google's weather and place search (each person's own Google Maps key, the Travel
cache and limits) and Google News' public RSS feed. Nothing about the person is sent except the city name they saved in
Profile. Each part shows its source and time and fails on its own with a reason; nothing is invented.
"""
from __future__ import annotations

from django.core.cache import cache
from django.utils import timezone

NEWS_URL = "https://news.google.com/rss?hl=en-IN&gl=IN&ceid=IN:en"
NEWS_SECONDS = 3600
WHY = {"missing_TRAVEL_GOOGLE_MAPS_API_KEY": "Add your Google Maps key in Settings (Online services) to see the weather.",
       "invalid_location": "The city in your Profile could not be found; check its spelling."}


def sky(condition: str) -> str:
    """Which of Home's seven skies a Google condition type looks like; "" when Google gave none."""
    for words, name in ((("THUNDER",), "thunder"), (("SNOW", "HAIL"), "snow"), (("RAIN", "SHOWER"), "rain"), (("FOG", "HAZE", "MIST"), "fog"),
                        (("PARTLY",), "partly"), (("CLOUDY",), "cloudy"), (("WIND",), "partly"), (("CLEAR",), "clear")):
        if any(word in condition for word in words):
            return name
    return ""


def weather(user) -> dict:
    from apps.mobility.services.travel.cache import query
    from apps.mobility.services.travel.providers.geocoding import GooglePlaceSearch
    from apps.mobility.services.travel.providers.weather import GoogleWeather

    city = (user.city or "").strip()
    if not city:
        return {"ok": False, "text": "Add your city in Profile to see today's weather.", "url": "/settings/#settingsProfile"}
    place = query(GooglePlaceSearch(), {"name": ", ".join(filter(None, (city, (user.country or "").strip())))})
    found = (place.payload.get("locations") or [None])[0] if place.success else None
    if not found:
        return {"ok": False, "text": WHY.get(place.error, f"Weather could not be read just now ({place.error or 'no place found'})."),
                "url": "/settings/#onlineServicesForm" if place.error.startswith("missing_") else "/settings/#settingsProfile"}
    today = timezone.localdate().isoformat()
    result = query(GoogleWeather(), {"latitude": found["lat"], "longitude": found["lon"], "start_date": today, "end_date": today})
    days = (result.payload.get("days") or []) if result.success else []
    if not days:
        return {"ok": False, "text": WHY.get(result.error, f"Weather could not be read just now ({result.error or 'no forecast'})."),
                "url": "/settings/#onlineServicesForm" if result.error.startswith("missing_") else "/"}
    day = days[0]
    condition = str(day.get("condition") or "").replace("_", " ").lower()
    text = (f"{found['name'] or city}: {day['min_temp_c']:g}–{day['max_temp_c']:g} °C"
            + (f", {condition}" if condition else "") + f", rain {day['rain_mm']:g} mm.")
    risks = [str(risk) for risk in day.get("risks") or []][:2]

    def part(kind, humidity):  # a forecast cached before 2026-12-22 has no night part or humidity: the day's condition, humidity unknown
        return {"sky": sky(kind), "label": kind.replace("_", " ").lower(), "humidity": day.get(humidity)}
    shown = {"city": found["name"] or city, "high": day["max_temp_c"], "low": day["min_temp_c"], "rain_mm": day["rain_mm"], "risks": risks,
             "sunrise": day.get("sunrise_at") or "", "sunset": day.get("sunset_at") or "",
             "day": part(str(day.get("condition") or ""), "humidity_day"),
             "night": part(str(day.get("condition_night") or day.get("condition") or ""), "humidity_night")}
    return {"ok": True, **shown, "text": text + (" Watch for: " + ", ".join(risks) + "." if risks else ""), "source": result.attribution or "Weather by Google",
            "as_of": result.retrieved_at, "stale": result.stale, "note": "Forecast, not an official warning."}


def news() -> dict:
    import feedparser

    from alfred_ai.services import public_http

    cached = cache.get("alfred:news-digest")
    if cached:
        return cached
    try:
        response = public_http.request("GET", NEWS_URL, headers={"User-Agent": "ALFRED/2.0 news digest"},
                                       content_types=("application/rss+xml", "application/xml", "text/xml"), max_bytes=2_000_000)
        entries = feedparser.parse(response.content).entries
    except (public_http.PublicHTTPError, ValueError, OSError):
        return {"ok": False, "text": "The news could not be read just now.", "items": []}
    items = []
    for entry in entries:
        link, title = str(entry.get("link") or ""), " ".join(str(entry.get("title") or "").split())[:200]
        if link.startswith("https://") and title:
            items.append({"title": title, "url": link, "source": str((entry.get("source") or {}).get("title") or "")[:80],
                          "published": str(entry.get("published") or "")[:40]})
        if len(items) == 5:
            break
    digest = {"ok": bool(items), "items": items, "source": "Google News top stories (India)",
              "as_of": timezone.now().isoformat(timespec="minutes"), "text": "" if items else "No news items were found."}
    if items:
        cache.set("alfred:news-digest", digest, NEWS_SECONDS)
    return digest
