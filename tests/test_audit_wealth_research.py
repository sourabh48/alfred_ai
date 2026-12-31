"""INV-05, 08, 09, 17, 18 and L3 to L5 (audit 2026-12-30): the research desk's checks. Expected figures are worked out by hand."""
from datetime import date, datetime, timedelta
from datetime import timezone as utc
from decimal import Decimal as D
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from apps.investments.models import Investment, ResearchDecision
from apps.investments.services import research_backtest, research_desk, research_paper, research_sources
from tests import test_research_desk as desk_tests
from tests.test_research_desk import RISING, TODAY
from tests.test_research_packet import _fund, _prices


class DeskChecks(TestCase):
    """GOOD.NS closes at 224.50 on 7 September 2025; the call is accepted on 8 September and checked on 8 December."""
    setUp = desk_tests.ResearchDeskTests.setUp
    data = desk_tests.ResearchDeskTests.data
    suggestions = desk_tests.ResearchDeskTests.suggestions

    def accepted(self, **kwargs):
        research_desk.refresh(self.user, TODAY)
        research_desk.accept(self.user, self.suggestions()["GOOD.NS"]["id"], TODAY, **kwargs)
        return ResearchDecision.objects.get(user=self.user)

    def settle(self, decision, closes, level="25000.0000"):
        cache.clear()
        with patch.object(research_desk, "research_data", return_value={"fundamentals": {}, "prices": _prices(closes)}), \
                patch.object(research_desk, "benchmark", return_value={"level": level, "as_of": "2025-12-08"}):
            count = research_desk.settle_due(TODAY + timedelta(days=100))
        decision.refresh_from_db()
        return count

    def test_a_share_split_is_not_counted_as_a_loss(self):
        # A 1:5 split: Yahoo restates every old close, so 224.50 now reads 44.90. A close of 47.145 is 235.725 for five shares:
        # 235.725 / 224.50 = 1.05, up 5%, not down 79%.
        decision = self.accepted()
        self.assertEqual(self.settle(decision, [close / 5 for close in RISING] + [47.145] * 110), 1)
        self.assertEqual((decision.exit_price, decision.settled_on), (D("235.7250"), date(2025, 12, 8)))
        self.assertIn("the price moved 5.00%", decision.lesson)
        self.assertIn("One share of the day of the call is 5 now", decision.lesson)

    def test_a_call_too_old_to_know_of_a_split_is_left_to_the_owner(self):
        decision = self.accepted()
        with patch.object(research_desk, "research_data", return_value={"fundamentals": {}, "prices": {
                "close": [47.0] * 60, "timestamp": [1764547200 + 86400 * i for i in range(60)], "currency": "INR"}}):  # starts 1 Dec 2025
            self.assertEqual(research_desk.settle_due(TODAY + timedelta(days=100)), 0)
        decision.refresh_from_db()
        self.assertIsNone(decision.settled_on)

    def test_a_call_is_checked_at_the_first_close_on_its_date_not_the_day_alfred_ran(self):
        # 91 days after 8 September is 8 December, 92 closes after the last of the fixture. That day closed at 235.725 (+5%); a week later at 213.275 (-5%).
        decision = self.accepted()
        self.settle(decision, RISING + [230.0] * 91 + [235.725] + [213.275] * 8)
        self.assertEqual((decision.settled_on, decision.exit_price), (date(2025, 12, 8), D("235.7250")))
        self.assertIn("the price moved 5.00%", decision.lesson)

    def test_the_index_is_read_for_the_day_of_the_check(self):
        chart = {"close": [D("100"), D("110"), D("120")], "timestamp": [1765152000, 1765238400, 1765324800]}  # 8, 9 and 10 December 2025
        from apps.integrations.services.verified_intelligence import VerifiedIntelligenceService
        cache.clear()
        with patch.object(VerifiedIntelligenceService, "_fetch_yahoo_chart", return_value=chart):
            real = REAL_BENCHMARK
            self.assertEqual(real("NIFTY 50", date(2025, 12, 9)), {"level": "110.0000", "as_of": "2025-12-09"})
            self.assertEqual(real("NIFTY 50"), {"level": "120.0000", "as_of": "2025-12-10"})

    def test_paper_shares_grow_with_a_split(self):
        # 1,00,000 of pretend money, 5% in one call: 5,000 / 224.50 = 22 shares for 4,939.00. After 1:5 they are 110 shares;
        # at 47.145 each they are worth 5,185.95 (+5%), not 22 x 47.145 = 1,037.19.
        research_paper.open_account(self.user, "100000")
        self.accepted(paper=True)
        cache.clear()
        split = [close / 5 for close in RISING] + [47.145]
        self.market["GOOD.NS"] = (_fund(NetIncome=[(date(2024, 3, 31), D(150)), (date(2025, 3, 31), D(190))]), _prices(split))
        for _ in range(2):  # a second day's run does not count the split again
            with patch("apps.investments.services.research_packet.timezone.localdate", return_value=TODAY + timedelta(days=1)):
                suggestion = research_desk.analyse("GOOD.NS", "GOOD.NS")
                research_desk._store(self.user, {**suggestion, "why": "", "latest_period_end": "2025-06-30"}, TODAY + timedelta(days=1))
        position = research_paper.portfolio(self.user)["positions"][0]
        self.assertEqual((position["quantity"], position["cost"], position["value"]), (110, "4939.00", "5185.95"))

    def test_a_call_is_not_accepted_once_a_newer_close_is_known(self):
        research_desk.refresh(self.user, TODAY)
        call = self.suggestions()["GOOD.NS"]["id"]
        self.market["GOOD.NS"] = (_fund(), _prices(RISING + [260.0]))  # 8 September closed at 260: the rise is already over
        cache.clear()
        with self.assertRaisesMessage(ValueError, "There is a newer closing price, of 2025-09-08"):
            research_desk.accept(self.user, call, TODAY + timedelta(days=1))
        self.assertEqual(ResearchDecision.objects.count(), 0)

    def test_a_dollar_share_is_weighed_against_dollar_holdings(self):
        # 100 of 1,000 dollars is 10%, under the 20% limit; against 200 rupees it would have read 50%.
        self.market["AAPL"] = (_fund(currency="USD"), _prices(RISING, "USD"))
        for name, value, currency in (("AAPL", 100, "USD"), ("Synthetic dollar fund", 900, "USD"), ("Synthetic rupee fund", 200, "INR")):
            Investment.objects.create(user=self.user, asset_type="equity" if name == "AAPL" else "mutual_fund", asset_name=name,
                                      invested_amount=value, current_value=value, currency=currency)
        research_desk.save_settings(self.user, include_holdings=True, watch=[{"symbol": "AAPL", "name": "AAPL"}])
        with patch.object(research_desk, "listed", side_effect=lambda text: "AAPL" if str(text).strip().upper() == "AAPL" else None):
            research_desk.refresh(self.user, TODAY)
        call = self.suggestions()["AAPL"]
        self.assertTrue(call["held"])
        self.assertNotIn("It is already more than a fifth of your holdings.", call["risks"])


REAL_BENCHMARK = research_desk.benchmark  # read before any setUp replaces it


class ClockAndPriceTests(SimpleTestCase):
    def test_the_next_check_is_shown_at_the_hour_the_job_runs(self):
        # The job runs at 13:00 UTC, 18:30 in India. At 10:00 in India it is still to come today; at 19:00 it is due now.
        with timezone.override("Asia/Kolkata"):
            shown = lambda hour, minute: research_desk.next_run({"enabled": True}, None, datetime(2026, 12, 30, hour, minute, tzinfo=utc.utc))
            self.assertEqual(shown(4, 30), "2026-12-30T18:30:00+05:30")
            self.assertEqual(shown(13, 30), "2026-12-30T19:00:00+05:30")

    def test_prices_that_were_not_restated_for_a_split_are_refused(self):
        bar = lambda close: {"2. high": close, "3. low": close, "4. close": close}
        series = {"2025-09-03": bar("1000"), "2025-09-04": bar("1010"), "2025-09-05": bar("205")}

        class Reply:
            def json(self):
                return {"Time Series (Daily)": series}

        with patch.dict("os.environ", {"ALFRED_ALPHA_VANTAGE_API_KEY": "SYNTHETICKEY1234"}), \
                patch.object(research_sources.public_http, "request", return_value=Reply()), \
                patch.object(research_sources.timezone, "localdate", return_value=TODAY):
            with self.assertRaisesMessage(ValueError, "split or bonus"):
                research_sources.alpha_vantage_prices("GOOD.NS")
            series["2025-09-05"] = bar("900")  # a bad day, not a split
            self.assertEqual(research_sources.alpha_vantage_prices("GOOD.NS")["close"], [D("1000"), D("1010"), D("900")])

    def test_past_calls_are_measured_against_the_shares_own_market(self):
        # A London share has no index here and is judged on its own move.
        histories = {name: {"fundamentals": {}, "prices": {"name": name}} for name in ("AAPL", "GOOD.NS", "TSCO.L", *research_desk.INDEXES.values())}
        with patch.object(research_backtest, "_history", side_effect=histories.__getitem__), \
                patch.object(research_backtest, "replay", return_value=[]) as replay:
            research_backtest.replay_all([("AAPL", "a"), ("GOOD.NS", "b"), ("TSCO.L", "c")], TODAY)
        self.assertEqual([call.args[3] and call.args[3]["name"] for call in replay.call_args_list],
                         [research_desk.INDEXES["S&P 500"], research_desk.INDEXES["NIFTY 50"], None])
