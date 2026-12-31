"""ALFRED 3.0 warnings for the person's city (L3-AIR): forecast, official alerts, advice, and what is not covered. Synthetic only."""
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from alfred_ai.services import briefing, daily_digest
from alfred_ai.services.public_http import PublicHTTPError, PublicResponse
from apps.integrations.models import VerifiedExternalInsight
from tests.test_daily_digest import PLACE
from tests.test_travel_providers import GOOGLE, google_day
from tests.test_travel_sachet import cap, feed, polygon

AROUND, AWAY = "18.4,73.7 18.4,74.0 18.7,74.0 18.7,73.7", "11.2,75.7 11.2,76.0 11.5,76.0 11.5,75.7"


class CityWarningTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user("synthetic-warned", city="Pune", country="India")
        self.client.force_login(self.user)
        self.enterContext(patch.dict("os.environ", GOOGLE))
        self.enterContext(patch("apps.mobility.services.travel.providers.geocoding.request_json", return_value=(PLACE, "h")))
        self.forecast = self.enterContext(patch("apps.mobility.services.travel.providers.weather.request_json"))
        self.sky(36, 0)
        self.files, self.sent = {"rss_maharashtra.xml": feed()}, []
        self.enterContext(patch("apps.mobility.services.travel.providers.safety.request", side_effect=self.sachet))

    def sky(self, high, rain, condition="CLEAR"):
        self.forecast.return_value = ({"forecastDays": [google_day(timezone.localdate(), high=high, low=24, rain=rain, condition=condition)]}, "h")
        VerifiedExternalInsight.objects.all().delete()

    def sachet(self, method, url, params=None, **kwargs):
        self.sent.append((url, params))
        body = self.files.get(url.rsplit("/", 1)[-1] + (f":{params['identifier']}" if params else ""))
        if body is None:
            raise PublicHTTPError("api_error")
        return PublicResponse(body.encode(), "text/xml")

    def lines(self):
        return [line["text"] for line in briefing.build(self.user) if line["section"] == "Weather"]

    def test_heat_has_advice_for_each_group_and_a_mild_day_none(self):
        found = daily_digest.warnings(self.user)
        self.assertEqual([row["title"] for row in found["rows"]], ["Hot in Pune today: up to 36 °C"])
        self.assertEqual([row["who"] for row in found["advice"]], ["Older people", "Children", "Asthma"])
        self.assertTrue(found["checked"])
        self.assertIn("not medical advice", found["note"])
        self.assertEqual(self.lines(), ["Hot in Pune today: up to 36 °C. Older people, children and anyone with asthma need extra care; the advice is under Weather and news."])
        self.sky(34, 19)
        self.assertEqual((daily_digest.warnings(self.user)["rows"], daily_digest.warnings(self.user)["advice"]), ([], []))
        self.sky(30, 20, "THUNDERSTORM")
        self.assertEqual([row["title"] for row in daily_digest.warnings(self.user)["rows"]], ["Heavy rain in Pune today: 20 mm", "Thunderstorm in Pune today"])

    def test_an_official_alert_shows_only_when_its_area_covers_the_city(self):
        self.sky(30, 0)
        self.files = {"rss_maharashtra.xml": feed(1, 2), "FetchXMLFile:1": cap(event="Heat Wave", sender="IMD"), "FetchPolygonXMLFile:1": polygon(AROUND),
                      "FetchXMLFile:2": cap(), "FetchPolygonXMLFile:2": polygon(AWAY)}
        self.assertEqual(self.lines(), [])  # not read yet: the page does not wait for the portal
        self.assertEqual(self.sent, [])
        self.assertEqual(daily_digest.refresh_warnings(), 1)
        lines = self.lines()
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("Severe alert: Heat Wave at Pune. Heavy rain likely over Kodagu. Area: Kodagu district. Valid until"), lines[0])
        self.assertIn("issued by IMD", lines[0])
        self.assertNotIn("18.5", repr(self.sent))  # the city's position stays on this PC

    def test_an_old_reading_is_not_shown_as_todays(self):
        self.sky(30, 0)
        self.files = {"rss_maharashtra.xml": feed(1), "FetchXMLFile:1": cap(expires=timezone.now() + timedelta(days=2)), "FetchPolygonXMLFile:1": polygon(AROUND)}
        daily_digest.refresh_warnings()
        kept = VerifiedExternalInsight.objects.get(source_name="ndma_sachet")
        kept.payload["retrieved_at"] = (timezone.now() - timedelta(hours=3, minutes=1)).isoformat()
        kept.save()
        found = daily_digest.warnings(self.user, stored=True)
        self.assertEqual((found["rows"], found["checked"]), ([], ""))

    def test_what_is_not_known_or_not_covered_is_said(self):
        self.files = {}
        body = self.client.get("/api/ai/digest/").json()["warnings"]
        self.assertIn("Official warnings not checked", [row["title"] for row in body["rows"]])
        self.assertEqual(body["checked"], "")
        self.assertIn("not covered", body["air"]["text"])
        self.assertTrue(body["air"]["url"].startswith("https://airquality.cpcb.gov.in/"))
        self.user.city = ""
        self.user.save()
        self.sent.clear()
        found = daily_digest.warnings(self.user)
        self.assertEqual((found["rows"], self.sent), ([], []))
        self.assertIn("Add your city", found["text"])
