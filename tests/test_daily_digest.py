"""ASSIST2-015: Home weather and news come only from Google's weather/places (own key) and Google News RSS, and fail soft."""
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from alfred_ai.services.public_http import PublicHTTPError
from tests.test_assistant_web_lookup import RSS
from tests.test_travel_providers import GOOGLE, google_day

URL = "/api/ai/digest/"
PLACE = {"places": [{"id": "synthetic-pune", "displayName": {"text": "Pune"}, "formattedAddress": "Pune, India",
                     "location": {"latitude": 18.52, "longitude": 73.86}}]}


class DailyDigestTests(TestCase):
    def setUp(self):
        cache.delete("alfred:news-digest")
        self.user = get_user_model().objects.create_user("synthetic-digest", city="Pune", country="India")
        self.client.force_login(self.user)
        self.places = self.enterContext(patch("apps.mobility.services.travel.providers.geocoding.request_json", return_value=(PLACE, "synthetic-hash")))
        self.weather = self.enterContext(patch("apps.mobility.services.travel.providers.weather.request_json", return_value=({
            "forecastDays": [google_day(timezone.localdate(), high=33, low=21, rain=4, condition="LIGHT_RAIN")]}, "synthetic-hash")))
        self.enterContext(patch("apps.mobility.services.travel.providers.safety.request", side_effect=PublicHTTPError("synthetic outage")))
        self.news = self.enterContext(patch("alfred_ai.services.public_http.request", return_value=RSS))

    def test_weather_for_the_profile_city_and_news_headlines_with_sources(self):
        with patch.dict("os.environ", GOOGLE):
            body = self.client.get(URL).json()
        weather, news = body["weather"], body["news"]
        self.assertTrue(weather["ok"], weather)
        self.assertIn("Pune: 21–33 °C, light rain, rain 4 mm.", weather["text"])
        self.assertEqual(self.places.call_args.kwargs["json"]["textQuery"], "Pune, India")  # only the city name leaves this PC
        self.assertIn("Forecast", weather["note"])
        self.assertEqual(news["items"], [{"title": "Central bank holds repo rate at 6.5%", "url": "https://news.example.org/repo",
                                          "source": "Synthetic News", "published": "Thu, 12 Nov 2026 10:00:00 GMT"}])
        self.assertTrue(news["source"].startswith("Google News"))
        self.assertTrue(self.news.call_args.args[1].startswith("https://news.google.com/rss"))
        with patch.dict("os.environ", GOOGLE):
            self.client.get(URL)
        self.assertEqual((self.places.call_count, self.weather.call_count, self.news.call_count), (1, 1, 1))  # cached

    def test_weather_carries_high_low_humidity_sun_times_and_a_sky_for_day_and_night(self):
        day = google_day(timezone.localdate(), high=33, low=21, rain=4, condition="LIGHT_RAIN")
        day["daytimeForecast"] = {**day["daytimeForecast"], "relativeHumidity": 62}
        day["nighttimeForecast"] = {**day["nighttimeForecast"], "relativeHumidity": 140, "weatherCondition": {"type": "MOSTLY_CLEAR"}}
        day["sunEvents"] = {"sunriseTime": "2026-12-22T01:22:35.703929582Z"}  # no sunset, as in the far north
        self.weather.return_value = ({"forecastDays": [day]}, "synthetic-hash")
        with patch.dict("os.environ", GOOGLE):
            weather = self.client.get(URL + "?part=weather").json()["weather"]
        self.assertEqual((weather["city"], weather["high"], weather["low"], weather["rain_mm"]), ("Pune", 33, 21, 4))
        self.assertEqual(weather["day"], {"sky": "rain", "label": "light rain", "humidity": 62})
        self.assertEqual(weather["night"], {"sky": "clear", "label": "mostly clear", "humidity": None})  # 140% is not a reading
        self.assertEqual((weather["sunrise"], weather["sunset"]), ("2026-12-22T01:22:35Z", ""))
        from alfred_ai.services.daily_digest import sky
        self.assertEqual([sky(kind) for kind in ("SCATTERED_THUNDERSTORMS", "HAIL_SHOWERS", "CHANCE_OF_SHOWERS", "MOSTLY_CLOUDY", "PARTLY_CLOUDY", "WINDY", "FOG", "CLEAR", "")],
                         ["thunder", "snow", "rain", "cloudy", "partly", "partly", "fog", "clear", ""])

    def test_each_part_fails_on_its_own_with_a_reason_and_nothing_is_invented(self):
        with patch.dict("os.environ", {"TRAVEL_GOOGLE_MAPS_API_KEY": ""}):
            weather = self.client.get(URL).json()["weather"]
        self.assertEqual((weather["ok"], weather["url"]), (False, "/settings/#onlineServicesForm"))
        self.assertIn("Google Maps key", weather["text"])
        self.places.assert_not_called()
        self.user.city = ""; self.user.save(update_fields=["city"])
        cache.delete("alfred:news-digest")
        self.news.side_effect = PublicHTTPError("synthetic outage")
        with patch.dict("os.environ", GOOGLE):
            body = self.client.get(URL).json()
        self.assertIn("Add your city", body["weather"]["text"])
        self.assertEqual(body["news"], {"ok": False, "text": "The news could not be read just now.", "items": []})
        self.weather.assert_not_called()
        self.client.logout()
        self.assertIn(self.client.get(URL).status_code, (401, 403))


class BriefingTextTests(TestCase):
    """ASSIST2-014: hands-free "Good morning" gets the exact words Home's Read my briefing speaks; read only."""

    def test_the_briefing_text_matches_home_and_is_owner_only(self):
        from alfred_ai.views import briefing_text
        user = get_user_model().objects.create_user("synthetic-morning", first_name="Asha")
        self.client.force_login(user)
        with patch("alfred_ai.services.public_http.request", side_effect=AssertionError("no outside call")):
            text = self.client.get("/api/ai/briefing/").json()["text"]
        self.assertRegex(text, r"^Good (morning|afternoon|evening), Asha\.")
        self.assertEqual(text, briefing_text(user))
        self.client.logout()
        self.assertIn(self.client.get("/api/ai/briefing/").status_code, (401, 403))
