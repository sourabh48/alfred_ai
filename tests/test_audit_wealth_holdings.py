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


class StatementImportTests(TestCase):
    """INV-04 and INV-15: a statement never doubles a fund by default, and can bring a holding up to date when the owner says so."""

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-wealth-import-")))
        self.enterContext(override_settings(MEDIA_ROOT=root / "media", ALFRED_ABUSE_THROTTLE_DIR=str(root / "limits")))
        self.enterContext(_offline_fixture_patches())
        self.user = get_user_model().objects.create_user("synthetic-wealth-import")
        self.client.force_login(self.user)

    def statement(self, *rows):
        base = dict(asset_name="Synthetic Focused Fund - Direct Plan - Growth", asset_type="mutual_fund", institution="Synthetic Mutual Fund",
                    account_number="12345678/90", invested_amount="50000", current_value="50000", monthly_sip="0", annual_return_rate="0",
                    currency="INR", units="1000", amfi_scheme_code="123456", value_date="2026-11-30")
        return stage_investment_document(user=self.user, upload_file=SimpleUploadedFile("synthetic.pdf", b"%PDF-1.4 synthetic"),
            parsed=dict(broker="Synthetic", confidence=.9, extracted_text="Synthetic", investments=[{**base, **row} for row in rows or ({},)]))

    def held(self, **fields):
        return Investment.objects.create(user=self.user, **{"asset_type": "mutual_fund", "asset_name": "Focused fund I bought", "currency": "INR",
            "invested_amount": 50000, "current_value": 50000, "amfi_scheme_code": "123456", "units": D("1000"), **fields})

    def choose(self, document, **edit):
        edit_investment_review(document, revision=investment_preview(document)["revision"], edits=[{"index": 0, **edit}])
        document.refresh_from_db()
        return investment_preview(document)

    def test_a_fund_saved_without_its_source_makes_the_owner_choose(self):
        mine = self.held()
        document = self.statement()
        preview = investment_preview(document)
        self.assertEqual((preview["rows"][0]["action"], preview["rows"][0]["target_id"], preview["can_confirm"]), ("", mine.pk, False))
        page = self.client.get(f"/investments/import-uploads/{document.pk}/review/")
        self.assertContains(page, "it would be counted twice")
        self.assertContains(page, '<option value="" selected>Choose one</option>', html=True)
        with self.assertRaises(InvestmentReviewConflict):
            confirm_investment_review(document, token=preview["token"])
        confirm_investment_review(document, token=self.choose(document, action="link")["token"])
        self.assertEqual(sum(row.current_value for row in Investment.objects.all()), D("50000"))  # not 1,00,000

    def test_the_owner_may_still_say_it_is_separate_and_another_code_is_not_asked_about(self):
        self.held()
        document = self.statement()
        confirm_investment_review(document, token=self.choose(document, action="create")["token"])
        self.assertEqual(Investment.objects.count(), 2)
        self.assertEqual(investment_preview(self.statement({"amfi_scheme_code": "999999", "account_number": "87654321/09"}))["rows"][0]["action"], "create")

    def test_new_units_are_pointed_out_and_taken_only_when_asked(self):
        # 1,000 units at NAV 100 = 1,00,000. The new statement has 1,050 units that cost 85,000 in all: 1,050 x 100 = 1,05,000.
        mine = self.held(asset_name="Synthetic Focused Fund - Direct Plan - Growth", institution="Synthetic Mutual Fund", account_number="12345678/90",
                         invested_amount=80000, current_value=100000, nav=D("100"), nav_date=timezone.localdate() - timedelta(days=1))
        new = {"units": "1050", "invested_amount": "85000", "current_value": "103950"}
        document = self.statement(new)
        preview = investment_preview(document)
        self.assertEqual(preview["rows"][0]["action"], "link")
        self.assertContains(self.client.get(f"/investments/import-uploads/{document.pk}/review/"), "data-units-differ")
        confirm_investment_review(document, token=preview["token"])
        mine.refresh_from_db()
        self.assertEqual((mine.units, mine.current_value), (D("1000"), D("100000")))  # keeping the figures changes nothing

        document = self.statement(new)
        confirm_investment_review(document, token=self.choose(document, action="update")["token"])
        mine.refresh_from_db()
        self.assertEqual((mine.units, mine.invested_amount, mine.current_value, mine.nav), (D("1050"), D("85000"), D("105000"), D("100")))
        self.assertEqual(Investment.objects.count(), 1)

    def test_an_update_refuses_an_older_file_another_currency_and_two_rows_for_one_holding(self):
        mine = self.held(institution="Synthetic Mutual Fund", account_number="12345678/90", value_date=timezone.localdate(),
                         asset_name="Synthetic Focused Fund - Direct Plan - Growth")
        row = self.choose(self.statement(), action="update")["rows"][0]
        self.assertIn("older than the figures", row["errors"]["value_date"])
        row = self.choose(self.statement({"currency": "USD", "value_date": None}), action="update")["rows"][0]
        self.assertIn("currency", row["errors"])
        document = self.statement({"value_date": None}, {"value_date": None, "account_number": "11111111/11"})
        edit_investment_review(document, revision=0, edits=[{"index": index, "action": "update", "target_id": mine.pk} for index in (0, 1)])
        document.refresh_from_db()
        errors = [row["errors"] for row in investment_preview(document)["rows"]]
        self.assertEqual((errors[0], list(errors[1])), ({}, ["target_id"]))
        self.assertIn("units", self.choose(self.statement({"units": "abc", "value_date": None}), action="update")["rows"][0]["errors"])
