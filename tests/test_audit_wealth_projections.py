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

    def test_small_units_and_prices_are_kept_whole(self):
        # 12.34567 x 1,000 = 12,345.67: nothing to correct. 1,00,00,000 x 0.00215 = 21,500, which 0.0022 would make 22,000.
        response = self.client.post("/api/investments/", {"asset_type": "crypto", "asset_name": "Synthetic coin", "coingecko_id": "synthetic-coin",
                                                          "currency": "INR", "units": "0.01234567", "invested_amount": 1, "current_value": 1},
                                    content_type="application/json")
        self.assertEqual((response.status_code, response.json()["units"]), (201, "0.01234567"))
        priced = self.holding(asset_type="mutual_fund", units="1000", nav="12.34567", nav_date=AS_OF, current_value="12345.67")
        self.assertEqual([item["id"] for item in task_bots.reconciliation(self.user, AS_OF) if item["id"] == f"holding:{priced.pk}"], [])
        coin = self.holding(asset_type="crypto", asset_name="Tiny coin", coingecko_id="tiny-coin", units="10000000")
        with patch.object(crypto_prices, "_prices", return_value={("tiny-coin", "INR"): (D("0.00215"), timezone.localdate())}):
            crypto_prices.refresh_crypto_values()
        coin.refresh_from_db()
        self.assertEqual((coin.current_value, coin.nav), (D("21500.00"), D("0.00215")))
        self.assertEqual(self.client.get(f"/api/investments/{coin.pk}/").json()["units"], "10000000")


class PriceDayTests(SimpleTestCase):
    def chart(self, now):
        # Two sessions, stamped at 09:15 IST as Yahoo stamps them; the second one trades until 15:30 IST (10:00 UTC).
        stamps = [int(datetime(2026, 12, day, 3, 45, tzinfo=utc.utc).timestamp()) for day in (29, 30)]
        end = int(datetime(2026, 12, 30, 10, 0, tzinfo=utc.utc).timestamp())
        body = {"chart": {"error": None, "result": [{"meta": {"symbol": "SYNTH.NS", "currency": "INR", "currentTradingPeriod": {"regular": {"start": stamps[1], "end": end}}},
                                                     "timestamp": stamps, "indicators": {"quote": [{"close": [100, 90]}]}}]}}
        reply = type("Reply", (), {"status": 200, "json": lambda self: body})()
        with patch("apps.integrations.services.verified_intelligence.public_http.request", return_value=reply), \
                patch("apps.integrations.services.verified_intelligence.timezone.now", return_value=now):
            return VerifiedIntelligenceService()._fetch_yahoo_chart("SYNTH.NS", "1y", "1d")["close"]

    def test_a_price_from_the_middle_of_the_day_is_not_a_close(self):
        self.assertEqual(self.chart(datetime(2026, 12, 30, 5, 30, tzinfo=utc.utc)), [D(100)])  # 11:00 IST
        self.assertEqual(self.chart(datetime(2026, 12, 30, 10, 0, tzinfo=utc.utc)), [D(100), D(90)])  # 15:30 IST, closed


class FundKindTests(SimpleTestCase):
    def test_an_index_fund_of_bonds_is_not_weighed_as_shares(self):
        for name in ("Synthetic Nifty SDL Dec 2028 Index Fund", "Synthetic Nifty 5 yr Benchmark G-Sec ETF", "Synthetic BHARAT Bond ETF April 2032",
                     "Synthetic CRISIL IBX Gilt Index Fund"):
            category = "Other Scheme - Other ETFs" if "ETF" in name else "Other Scheme - Index Funds"
            with self.subTest(name=name):
                self.assertEqual(fund_category_risk(category, name), 20)
                self.assertEqual(portfolio_intelligence_service._watchlist_family(category, name), "debt")
        self.assertEqual(fund_category_risk("Other Scheme - Index Funds", "Synthetic Nifty 50 Index Fund"), 80)
        self.assertEqual(portfolio_intelligence_service._watchlist_family("Other Scheme - Index Funds", "Synthetic Nifty 50 Index Fund"), "equity_core")
        self.assertEqual(fund_category_risk("Equity Scheme - Large Cap Fund", "Synthetic Bond Street Large Cap Fund"), 80)

    def test_no_row_of_a_statement_is_dropped_without_a_word(self):
        lines = "\n".join(f"Synthetic Holding {chr(65 + n // 26)}{chr(65 + n % 26)} Limited Equity 1,000.00 {1100 + n}.00" for n in range(45))
        self.assertEqual(len(portfolio_intelligence_service._parse_line_items(lines, institution="Synthetic")), 45)


class PayoutPlanTests(TestCase):
    def test_a_payout_is_not_called_a_big_fall(self):
        # The price goes from 100 to 84 on the day the plan paid out 16: the person lost nothing.
        user, today = get_user_model().objects.create_user("synthetic-payout"), timezone.localdate()
        for name, code in (("Synthetic Fund - Direct Plan - IDCW", "111111"), ("Synthetic Fund - Direct Plan - Growth", "222222")):
            Investment.objects.create(user=user, asset_type="mutual_fund", asset_name=name, amfi_scheme_code=code, currency="INR", current_value=1)
        rows = [{"scheme_code": code, "scheme_name": name, "isin_growth": code, "isin_reinvestment": "", "nav_date": today - timedelta(days=back),
                 "nav": D("84") if back < 5 else D("100")}
                for name, code in (("Synthetic Fund - Direct Plan - IDCW", "111111"), ("Synthetic Fund - Direct Plan - Growth", "222222")) for back in range(45)]
        with patch.object(portfolio_intelligence_service, "_get_amfi_history_report", return_value={"series": rows}):
            found = {item["name"][-4:]: item for item in beginner_guide.beginner_guide(user, {"available": False, "summary": ""})["holdings"]}
        self.assertEqual((found["IDCW"]["action"], found["owth"]["action"]), ("unknown", "check"))
        self.assertIn("each payout lowers its price", found["IDCW"]["text"])
