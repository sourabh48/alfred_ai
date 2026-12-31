"""ASSIST2-007: Diagnostics lists each outside service, whether it is on, and what it may receive, from settings only."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from alfred_ai.services.data_boundary import report

NAMES = ("TRAVEL_GOOGLE_MAPS_API_KEY", "TRAVEL_SERPAPI_API_KEY", "TRAVEL_SKYSCANNER_API_KEY", "TRAVEL_AMADEUS_API_KEY", "ALFRED_AERODATABOX_API_KEY",
         "ALFRED_FRED_API_KEY", "ALFRED_ALPHA_VANTAGE_API_KEY", "ALFRED_FINNHUB_API_KEY", "ALFRED_TAVILY_API_KEY", "ALFRED_REDDIT_CLIENT_ID", "ALFRED_TELEGRAM_BOT_TOKEN",
         "ALFRED_POSTHOG_PROJECT_KEY", "ALFRED_GOOGLE_CLIENT_ID", "ALFRED_GOOGLE_CLIENT_SECRET", "ALFRED_GITHUB_CLIENT_ID",
         "ALFRED_GITHUB_CLIENT_SECRET", "ALFRED_MICROSOFT_CLIENT_ID", "ALFRED_MICROSOFT_CLIENT_SECRET")


class DataBoundaryTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-boundary-synthetic-")))
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": str(root)}))
        for name in NAMES:
            os.environ.pop(name, None)
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault"), ALFRED_MEMORY_R2_ACCOUNT_ID="", ALFRED_MEMORY_R2_BUCKET="",
                                            ALFRED_MEMORY_R2_ACCESS_KEY="", ALFRED_MEMORY_R2_SECRET_KEY=""))
        self.user = get_user_model().objects.create_user("synthetic-boundary", password="unused-synthetic-pass-1")

    def on(self):
        return {row["service"] for row in report(self.user) if row["on"] and not row["service"].startswith("Public figures")}

    def test_a_fresh_pc_sends_nothing_and_every_service_says_what_it_would_receive(self):
        rows = report(self.user)
        self.assertEqual(self.on(), set())
        self.assertEqual([row["service"][:14] for row in rows if row["on"]], ["Public figures"])  # rates and lists, fetched by themselves
        self.assertTrue(all(row["receives"] for row in rows))
        receives = next(row for row in rows if row["service"] == "Gemini (Google AI)")["receives"]
        self.assertIn("Never your records", receives)
        settings_page = (Path(__file__).resolve().parents[1] / "templates/settings/gemini.html").read_text(encoding="utf-8")
        for same in ("up to three saved facts that fit the question and are marked Not private (findings you save from a research run are marked that way)",
                     "public web results and law text for", "Practice and comparison runs send made-up questions"):
            self.assertIn(same, receives)
            self.assertIn(same, settings_page)

    def test_services_turn_on_from_settings_and_keys(self):
        os.environ.update(TRAVEL_AMADEUS_API_KEY="synthetic-amadeus-key", ALFRED_TELEGRAM_BOT_TOKEN="12345:" + "a" * 35,
                          ALFRED_POSTHOG_PROJECT_KEY="phc_synthetic", ALFRED_GOOGLE_CLIENT_ID="synthetic-id", ALFRED_GOOGLE_CLIENT_SECRET="synthetic-secret")
        self.user.email = "synthetic@example.test"
        self.assertEqual(self.on(), {"Amadeus Travel Builder", "Telegram", "PostHog usage counts", "Google sign-in", "SEC EDGAR"})
        os.environ["ALFRED_USAGE_ANALYTICS"] = "false"
        self.assertNotIn("PostHog usage counts", self.on())

    def test_lookups_that_run_by_themselves_are_listed(self):
        from apps.investments.models import Investment
        Investment.objects.create(user=self.user, asset_type="equity", asset_name="Synthetic share", currency="INR")
        with override_settings(ALFRED_ASSISTANT_AUTO_WEB=True):
            rows = {row["service"]: row for row in report(self.user)}
        self.assertTrue(rows["Wikipedia and Google News lookups"]["on"])
        self.assertTrue(next(row for name, row in rows.items() if "Yahoo Finance" in name)["on"])
        self.assertIn("with its amounts if you switched that on", rows["Telegram"]["receives"])

    def test_diagnostics_shows_the_card_to_the_signed_in_person(self):
        self.client.force_login(self.user)
        with patch("alfred_ai.diagnostics_views.benchmark_local_ai") as probe:
            response = self.client.get("/settings/diagnostics/")
        self.assertContains(response, "What leaves this PC")
        self.assertContains(response, "Cloudflare R2 backup")
        probe.assert_not_called()
