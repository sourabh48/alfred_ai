"""Audit 2026-12-30, investments: suitability, statement imports and labels. Expected figures are worked out by hand."""
from datetime import timedelta
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.investments import views
from apps.investments.models import Investment
from apps.investments.services import beginner_guide as guide, research_desk
from apps.investments.services.import_review import (
    InvestmentReviewConflict, confirm_investment_review, edit_investment_review, investment_preview, stage_investment_document)
from scripts.exercise_materialized_cache_traffic import _offline_fixture_patches


def figures(**changes):
    """Income 1,00,000; needs 90,000 a month; cash 5,40,000, so exactly 6 months; EMIs 30,000 = 30% of income."""
    states = {name: {"status": "derived"} for name in ("liquid_cash", "liquid_runway_months", "loan_dti")}
    return {"metric_states": states, "liquid_cash": D("540000"), "essential_monthly_outflow": D("90000"), "loan_dti": 30.0, **changes}


class SuitabilityTests(TestCase):
    """INV-03: the 40% EMI rule holds for single shares and the ranked fund list, not only for the picks."""

    def setUp(self):
        self.user = get_user_model().objects.create_user("synthetic-emi-rule")
        research_desk.save_settings(self.user, profile={"loss": "high", "horizon": "over_5"})

    def fit(self, baseline):
        with patch("apps.ml_engine.services.affordability.safe_baseline", return_value=baseline):
            return research_desk.personal_fit(self.user, research_desk.desk_settings(self.user), timezone.localdate())

    def test_emis_of_60_percent_never_fit_and_an_unknown_share_is_unknown(self):
        self.assertEqual(self.fit(figures())["state"], "fits")
        self.assertEqual(self.fit(figures(loan_dti=40.0))["state"], "fits")  # the limit itself is allowed, as for the picks
        heavy = self.fit(figures(loan_dti=60.0))  # 60,000 of 1,00,000
        self.assertEqual(heavy["state"], "does_not_fit")
        self.assertIn("60% of your income", heavy["reasons"][0])
        unknown = figures()
        unknown["metric_states"]["loan_dti"] = {"status": "unavailable"}
        self.assertEqual(self.fit(unknown)["state"], "unknown")

    def test_the_fund_list_is_not_ranked_for_someone_told_to_bring_loans_down(self):
        cache.clear()
        self.client.force_login(self.user)
        fund = {"scheme_code": "1", "scheme_name": "Synthetic Fund - Direct Plan - Growth", "fund_house": "Synthetic AMC", "family_label": "Core equity",
                "nav_source_value": "10", "nav_date": "2026-12-29", "realized_volatility_pct": 4.0, "return_30d_pct": 2.0, "history_days": 58,
                "max_drawdown_pct": -5.0, "short_horizon_score": 80}
        payload = {"summary": {"total_value": 0, "other_currencies": []}, "market_context": {},
                   "watchlist": {"available": True, "items": [fund], "summary": "One fund.", "evidence": [{}, {}, {}]}}
        for share, ranked in ((60.0, 0), (30.0, 1)):
            with patch.object(views, "materialize_payload", return_value={**payload}), patch.object(guide, "safe_baseline", return_value=figures(loan_dti=share)), \
                    patch.object(views, "freshness_snapshot", return_value={"proof_complete": True}):
                data = self.client.get("/api/investments/summary/").json()
            self.assertEqual((len(data["watchlist"]["items"]), len(data["beginner"]["picks"])), (ranked, ranked))
        with patch.object(views, "materialize_payload", return_value={**payload}), patch.object(guide, "safe_baseline", return_value=figures(loan_dti=60.0)), \
                patch.object(views, "freshness_snapshot", return_value={"proof_complete": True}):
            self.assertIn("Bring your loans down first", self.client.get("/api/investments/summary/").json()["watchlist"]["summary"])
