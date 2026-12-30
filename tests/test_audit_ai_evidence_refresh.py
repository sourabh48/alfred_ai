"""EVID-01: rows the scheduled refresh cannot renew must not keep the renewable ones waiting."""
from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from apps.integrations.models import VerifiedExternalInsight
from apps.integrations.services.verified_intelligence import verified_intelligence


class RefreshQueueTests(TestCase):
    def setUp(self):
        cache.clear()
        self.now = timezone.now()

    def row(self, scope, key, hours_overdue, **extra):
        return VerifiedExternalInsight.objects.create(
            scope=scope, cache_key=key, title=key, source_name="Made up", source_url=verified_intelligence.FX_SOURCE_URL,
            status="stale", fetched_at=self.now, verified_at=self.now,
            stale_after=self.now - timedelta(hours=hours_overdue), **extra)

    def test_history_and_travel_rows_do_not_hold_back_a_due_record(self):
        # 40 + 36 = 76 older rows, one more than the batch of 75, and one record that is really due.
        for number in range(40):
            self.row("fx-history", f"ecb:made-up-{number}", 100)
        for number in range(36):
            self.row("travel_provider", f"travel-{number}", 100)
        self.row("fx", "ecb-daily", 1)
        with patch.object(verified_intelligence, "_fetch_exchange_rates",
                          return_value=({"base": "EUR", "rates": {}}, "made up", "")):
            result = verified_intelligence.refresh_due_records()
        self.assertEqual((result["candidate_records"], result["refreshed"], result["capacity_gap_records"]), (1, 1, 0))
        health = verified_intelligence.refresh_health_snapshot()
        self.assertEqual((health["active_records"], health["watchlist_records"]), (1, 0))
        self.assertEqual(VerifiedExternalInsight.objects.filter(scope="fx-history", is_active=True).count(), 40)

    def test_sources_that_keep_failing_take_turns(self):
        for number in range(2):
            self.row("unknown", f"never-{number}", 100, last_refresh_attempt_at=self.now)
        self.row("news", "google-news:made-up", 1, query="made up", last_refresh_attempt_at=self.now - timedelta(hours=6))
        with patch.object(verified_intelligence, "_fetch_google_news", return_value=({"items": []}, "made up", "")):
            self.assertEqual(verified_intelligence.refresh_due_records(batch_size=2)["refreshed"], 1)
