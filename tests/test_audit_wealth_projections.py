"""INV-06, 07, 10 to 14, 16 and L7 (audit 2026-12-30): growth, prices and risk of holdings. Expected figures are worked out by hand."""
from datetime import date, datetime, timedelta
from datetime import timezone as utc
from decimal import Decimal as D
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from apps.budgets.models import SavingsGoal
from apps.integrations.services.verified_intelligence import VerifiedIntelligenceService
from apps.investments.models import Investment
from apps.investments.services import beginner_guide, crypto_prices
from apps.investments.services.portfolio_intelligence import fund_category_risk, portfolio_intelligence_service
from apps.investments.views import _portfolio_risk, _project_position_money
from apps.ml_engine.services import task_bots

AS_OF = date(2026, 12, 15)


class GrowthTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = get_user_model().objects.create_user("synthetic-growth")
        self.client.force_login(self.user)

    def holding(self, **fields):
        return Investment.objects.create(user=self.user, **{"asset_type": "fixed_deposit", "asset_name": "Synthetic deposit", "invested_amount": 100000,
                                                            "current_value": 100000, "currency": "INR", **fields})

    def test_a_yearly_return_is_what_the_money_earns_in_a_year(self):
        # 12% on 1,00,000 for a year is 1,12,000; twelve months of 1% would give 1,12,682.50.
        value = _project_position_money(current_value=100000, monthly_sip=0, annual_return_rate=12, months=12)
        self.assertEqual(value.quantize(D("0.01")), D("112000.00"))
        self.assertEqual(_project_position_money(current_value=100, monthly_sip=0, annual_return_rate=-150, months=1), 0)  # never below nothing

    def test_growth_and_savings_stop_when_a_deposit_matures(self):
        # 7% for six months: 1,00,000 x 1.07^0.5 = 1,03,440.80, from June 2027 on.
        self.holding(annual_return_rate=7, matures_on=date(2027, 6, 15))
        with patch("apps.investments.views.timezone.localdate", return_value=AS_OF):
            data = self.client.get("/api/investments/growth/").json()
        self.assertEqual([data["values"][month] for month in (0, 6, 7, 12)], [100000.0, 103440.8, 103440.8, 103440.8])
        self.assertIn("matures", data["assumptions"]["note"])

    def test_a_goal_counts_a_deposit_only_until_it_matures(self):
        # A year at 7% is 1,07,000, although the goal is three years away; the SIP of a matured deposit stops too.
        goal = SavingsGoal.objects.create(user=self.user, name="Synthetic goal", target_amount=200000, saved_amount=0, target_date=date(2029, 12, 15))
        self.holding(annual_return_rate=7, matures_on=date(2027, 12, 15))
        with patch("apps.budgets.views.timezone.localdate", return_value=AS_OF):
            data = self.client.get(f"/api/budgets/goals/{goal.pk}/investments/").json()
        self.assertEqual(data["projected_total"], "107000.00")

    def test_holdings_without_a_value_have_no_known_risk(self):
        self.holding(asset_type="equity", asset_name="Synthetic share", current_value=0)
        found = portfolio_intelligence_service.analyze_portfolio_risk(self.user)
        self.assertEqual(found["risk_level"], "UNKNOWN")
        self.assertEqual(_portfolio_risk(list(Investment.objects.all())), "No data")
        self.holding()  # 1,00,000 in a deposit, beside a share with money in it and no value
        found = portfolio_intelligence_service.analyze_portfolio_risk(self.user)
        self.assertIn("1 holding(s) without a current value left out", found["risk_basis"])

    def test_money_spread_evenly_over_every_kind_scores_100(self):
        # Seven equal kinds of the eleven: ln 7 / ln 11 = 1.945910 / 2.397895 = 81.15, not 100.
        kinds = [label for _, label in Investment.ASSET_TYPES]
        score = lambda count: portfolio_intelligence_service._calculate_diversification_score({label: {"percentage": 100 / count} for label in kinds[:count]})
        self.assertAlmostEqual(score(11), 100, places=6)
        self.assertAlmostEqual(score(7), 81.15, places=2)
