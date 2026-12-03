"""ASSIST2-003: today's briefing is read only, links each line to its page, and says when a part cannot be read."""
from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from alfred_ai.services.briefing import as_text, build
from apps.loans.models import Loan

TODAY = date(2027, 3, 10)


class BriefingTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.owner = users.create_user("synthetic-briefing-owner", password="unused-synthetic-pass-1")
        other = users.create_user("synthetic-briefing-other", password="unused-synthetic-pass-1")
        common = dict(loan_type="personal", principal="100000", interest_rate="12", tenure_months=24, remaining_balance="60000")
        Loan.objects.create(user=self.owner, lender="Synthetic Bank", emi="5000", start_date=date(2026, 1, 13), **common)
        Loan.objects.create(user=other, lender="Not Yours Bank", emi="7000", start_date=date(2026, 1, 12), **common)

    def test_lines_come_from_the_owners_records_with_links_and_write_nothing(self):
        before = list(Loan.objects.order_by("id").values())
        lines = build(self.owner, TODAY)
        due = [line for line in lines if line["section"] == "Due this week"]
        self.assertEqual(len(due), 1)
        self.assertIn("Synthetic Bank", due[0]["text"])
        self.assertIn("13 Mar", due[0]["text"])
        self.assertEqual(due[0]["url"], "/loans/")
        self.assertNotIn("Not Yours", as_text(lines))
        self.assertTrue(all(line["url"].startswith("/") for line in lines))
        self.assertEqual(list(Loan.objects.order_by("id").values()), before)

    def test_a_part_that_cannot_be_read_says_so(self):
        from apps.ml_engine.services import task_bots
        broken = dict(task_bots.BOTS, value_alerts=("Value alerts", 1, lambda user, today: 1 / 0, ""))
        with patch.object(task_bots, "BOTS", broken), self.assertLogs("alfred_ai.services.briefing", "ERROR"):
            lines = build(self.owner, TODAY)
        self.assertIn({"section": "Value alert", "text": "Value alerts could not be read just now.", "url": "/settings/diagnostics/"}, lines)
        self.assertTrue(any(line["section"] == "Due this week" for line in lines))

    def test_home_shows_the_briefing_and_reads_it_aloud(self):
        self.client.force_login(self.owner)
        with patch("django.utils.timezone.localdate", return_value=TODAY):
            response = self.client.get("/")
        self.assertContains(response, 'id="homeBriefing"')
        self.assertContains(response, "Due this week:")
        self.assertIn("Due this week: EMI", response.context["briefing"])


class TripOutlookTests(TestCase):
    """ASSIST2-003: the next trip's saved forecast and permit reference, only for the owner, with no provider call."""

    def setUp(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.mobility.models import TravelPlan
        users = get_user_model().objects
        self.owner = users.create_user("synthetic-outlook-owner", password="unused-synthetic-pass-1")
        other = users.create_user("synthetic-outlook-other", password="unused-synthetic-pass-1")
        now = timezone.now()
        self.itinerary = {"weather": {"summary": "Synthetic: clear mornings, 4 to 15 °C", "confidence": "LIKELY"},
                          "weather_result": {"success": True, "stale": False, "retrieved_at": now.isoformat(),
                                             "expires_at": (now + timedelta(hours=6)).isoformat()}}
        start = TODAY + timedelta(days=5)
        self.plan = TravelPlan.objects.create(user=self.owner, title="Synthetic Tawang ride", destination="Tawang",
                                              start_date=start, end_date=start + timedelta(days=4), itinerary=self.itinerary)
        TravelPlan.objects.create(user=other, title="Not yours", destination="Leh", start_date=start, itinerary=self.itinerary)

    def outlook(self):
        with patch("apps.mobility.services.travel.cache.query", side_effect=AssertionError("no provider call")):
            return [line for line in build(self.owner, TODAY) if line["text"].startswith(("Synthetic Tawang ride: Weather in", "Synthetic Tawang ride: Permit for"))]

    def test_saved_forecast_and_permit_reference_reach_the_briefing(self):
        lines = {("Weather in Tawang" if ": Weather in Tawang." in line["text"] else "Permit for Tawang"): line for line in self.outlook()}
        self.assertEqual(len(lines), 2)
        self.assertIn("Synthetic: clear mornings, 4 to 15 °C (forecast saved", lines["Weather in Tawang"]["text"])
        self.assertIn("Inner Line Permit", lines["Permit for Tawang"]["text"])
        self.assertIn("not a live check", lines["Permit for Tawang"]["text"])
        self.assertTrue(all(line["section"] == "Trip" and line["url"].startswith("/mobility/") for line in lines.values()))
        self.assertNotIn("Leh", as_text(build(self.owner, TODAY)))

    def test_an_expired_forecast_is_not_shown_as_current(self):
        self.plan.itinerary = {**self.itinerary, "weather_result": {**self.itinerary["weather_result"], "expires_at": "2020-01-01T00:00:00+00:00"}}
        self.plan.save()
        weather = [line["text"] for line in self.outlook() if "Weather in" in line["text"]]
        self.assertEqual(len(weather), 1)
        self.assertIn("No current forecast is saved", weather[0])
        self.assertNotIn("clear mornings", weather[0])

    def test_far_trips_get_no_forecast_line_and_places_without_a_permit_get_none(self):
        from datetime import timedelta
        self.plan.start_date, self.plan.destination = TODAY + timedelta(days=20), "Synthetic Beach"
        self.plan.save()
        self.assertEqual(self.outlook(), [])
