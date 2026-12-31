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
       "refresh_not_requested": "Today's weather has not been read yet.",
       "invalid_location": "The city in your Profile could not be found; check its spelling."}


def sky(condition: str) -> str:
    """Which of Home's seven skies a Google condition type looks like; "" when Google gave none."""
    for words, name in ((("THUNDER",), "thunder"), (("SNOW", "HAIL"), "snow"), (("RAIN", "SHOWER"), "rain"), (("FOG", "HAZE", "MIST"), "fog"),
                        (("PARTLY",), "partly"), (("CLOUDY",), "cloudy"), (("WIND",), "partly"), (("CLEAR",), "clear")):
        if any(word in condition for word in words):
            return name
    return ""


def _place(user, cache_only=False):
    """(the person's city on the map or None, the provider's answer); only the city and country names are sent."""
    from apps.mobility.services.travel.cache import query
    from apps.mobility.services.travel.providers.geocoding import GooglePlaceSearch
    place = query(GooglePlaceSearch(), {"name": ", ".join(filter(None, ((user.city or "").strip(), (user.country or "").strip())))}, cache_only=cache_only)
    return ((place.payload.get("locations") or [None])[0] if place.success else None), place


def weather(user, cache_only=False) -> dict:
    from apps.mobility.services.travel.cache import query
    from apps.mobility.services.travel.providers.weather import GoogleWeather

    city = (user.city or "").strip()
    if not city:
        return {"ok": False, "text": "Add your city in Profile to see today's weather.", "url": "/settings/#settingsProfile"}
    found, place = _place(user, cache_only)
    if not found:
        return {"ok": False, "text": WHY.get(place.error, f"Weather could not be read just now ({place.error or 'no place found'})."),
                "url": "/settings/#onlineServicesForm" if place.error.startswith("missing_") else "/settings/#settingsProfile"}
    today = timezone.localdate().isoformat()
    result = query(GoogleWeather(), {"latitude": found["lat"], "longitude": found["lon"], "start_date": today, "end_date": today}, cache_only=cache_only)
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


# L3-AIR. Plain advice in ALFRED's own words from public health pages, read 2026-12-31: WHO "Heat and health" (31 Jul 2026), CDC flood
# water safety (24 Aug 2026), CDC mold and health (26 Sep 2024), Asthma + Lung UK weather and asthma (reviewed 31 Mar 2024).
ADVICE = {
    "heat": ("Hot", (("Older people", "Look in on them during the day. Water often, a cool room, and no hard work in the afternoon."),
                     ("Children", "Shade and water, no play in the afternoon sun. Never leave a child in a parked vehicle."),
                     ("Asthma", "Heat can bring on symptoms. Keep the reliever inhaler close and rest indoors in the hottest hours."))),
    "rain": ("Heavy rain", (("Older people", "Put off trips on wet and flooded roads. Keep medicines and a charged phone at hand."),
                            ("Children", "Keep them out of flood water, even shallow, and wash hands after getting wet."),
                            ("Asthma", "Dry wet rooms and clothes soon: damp and mould can bring on symptoms."))),
    "thunderstorm": ("Thunderstorm", (("Older people", "Stay indoors until it has passed."), ("Children", "Bring them indoors at the first thunder."),
                                      ("Asthma", "Storms can bring on symptoms. Stay in with the windows closed and keep the reliever inhaler close."))),
}
ADVICE_NOTE = "General advice from public health pages (WHO, CDC, Asthma + Lung UK), not medical advice. For someone unwell, ask a doctor; in an emergency in India call 112."
AIR = {"text": "Air quality is not covered here: ALFRED has no free official source it may read without a key. India's pollution board shows it on its own page.",
       "url": "https://airquality.cpcb.gov.in/AQI_India/", "label": "Open CPCB's air quality page"}
ALERTS_FRESH = 3 * 3600


def warnings(user, *, stored=False) -> dict:
    """L3-AIR: heat, heavy rain and official alerts for the person's city today. stored: a page that must not wait for the weather service or the
    alert portal gets the last reading, of alerts only one under three hours old; the background job keeps one."""
    from datetime import datetime
    from apps.mobility.services.travel.proactive import official_alerts
    from apps.mobility.services.travel.providers.safety import SACHET_PORTAL
    found = weather(user, cache_only=stored)
    answer = {"rows": [], "advice": [], "note": ADVICE_NOTE, "air": AIR, "portal": SACHET_PORTAL, "checked": "", "text": "" if found["ok"] else found["text"]}
    if found["ok"]:
        for risk in found["risks"]:
            if risk in ADVICE:
                name, advice = ADVICE[risk]
                figure = {"heat": f": up to {found['high']:g} °C", "rain": f": {found['rain_mm']:g} mm"}.get(risk, "")
                answer["rows"].append({"id": f"weather:{risk}", "title": f"{name} in {found['city']} today{figure}", "detail": "Forecast, not an official warning."})
                answer["advice"] += [{"risk": name, "who": who, "text": text} for who, text in advice]
    place, _ = _place(user, stored) if (user.city or "").strip() else (None, None)
    if place:
        read = official_alerts((round(place["lat"], 3), round(place["lon"], 3)), place["name"] or user.city, stored=stored)
        if read is None:
            answer["text"] = " ".join(filter(None, (answer["text"], "Official alerts are read for India only.")))
        else:
            checked, alerts = read
            old = bool(checked) and (timezone.now() - datetime.fromisoformat(checked)).total_seconds() > ALERTS_FRESH
            if stored and old:
                alerts = []
            answer["checked"] = "" if old else checked
            answer["rows"] += [{"id": f"alert:{key}", "title": title, "detail": f"{detail} {basis}."} for key, title, detail, basis in alerts if not (stored and key in ("unread", "not_read", "unplaced"))]  # the page says those
    return answer


def refresh_warnings() -> int:
    """In the background, so that the briefing never waits for the alert portal."""
    from django.contrib.auth import get_user_model
    from alfred_ai.services import personal_keys
    read = 0
    for user in get_user_model().objects.filter(is_active=True).exclude(city=""):
        with personal_keys.acting_for(user):
            if personal_keys.get("TRAVEL_GOOGLE_MAPS_API_KEY"):
                warnings(user)
                read += 1
    return read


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
