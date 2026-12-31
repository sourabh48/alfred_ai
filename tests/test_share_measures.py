"""Measured facts about shares: checked against hand-worked numbers, offline and with made-up companies only."""
from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase

from alfred_ai.services.public_http import PublicHTTPError
from apps.investments.models import Investment
from apps.investments.services import share_measures as sm
from tests.test_research_packet import Y1, Y2, D, _fund

END = date(2025, 9, 5)
CASH = "CashCashEquivalentsAndShortTermInvestments"
URL = "/api/investments/research/"


def priced(closes, end=END, currency="INR"):
    first = datetime(end.year, end.month, end.day, 5, tzinfo=dt_timezone.utc) - timedelta(days=len(closes) - 1)
    return {"close": [Decimal(str(round(c, 6))) for c in closes], "timestamp": [int((first + timedelta(days=i)).timestamp()) for i in range(len(closes))],
            "currency": currency, "source": "Synthetic"}


def zigzag(count, up=0.02, down=-0.01, start=100.0):
    closes = [start]
    for i in range(count - 1):
        closes.append(closes[-1] * (1 + (up if i % 2 else down)))
    return closes


class MeasureTests(SimpleTestCase):
    def days(self, count):
        return [END - timedelta(days=count - 1 - i) for i in range(count)]

    def test_a_fall_names_its_dates_and_whether_it_recovered(self):
        found = sm.measure(self.days(6), [100, 120, 90, 96, 121, 110])
        self.assertEqual(found["worst_fall"], {"pct": -25.0, "peak": "2025-09-01", "trough": "2025-09-02", "recovered": "2025-09-04"})
        self.assertEqual((found["best_day"], found["worst_day"]), ({"on": "2025-09-04", "pct": 26.0}, {"on": "2025-09-02", "pct": -25.0}))
        self.assertIsNone(found["volatility_pct"])  # too few days to mean anything
        self.assertIsNone(found["bad_day_pct"])
        self.assertIsNone(sm.measure(self.days(3), [1, 2, 3])["worst_fall"])
        self.assertIsNone(sm.measure(self.days(3), [3, 2, 2.5])["worst_fall"]["recovered"])

    def test_bad_day_is_the_loss_reached_on_one_day_in_twenty(self):
        closes = [100.0]
        for i in range(100):  # five falls of 1 to 5 percent among 100 days
            closes.append(closes[-1] * (1 - (i // 20 + 1) / 100 if i % 20 == 0 else 1.001))
        found = sm.measure(self.days(101), closes)
        self.assertEqual((found["bad_day_pct"], found["bad_day_average_pct"]), (1.0, 3.0))

    def test_periods_use_the_last_close_on_or_before_their_start_and_skip_what_is_missing(self):
        days, closes = self.days(40), [100 + i for i in range(40)]
        rows = {row["label"]: row for row in sm.windows(days, closes)}
        self.assertEqual(rows["1 week"], {"label": "1 week", "from": "2025-08-29", "pct": round((139 / 132 - 1) * 100, 1)})
        self.assertEqual(rows["1 month"]["from"], "2025-08-05")
        self.assertNotIn("3 months", rows)
        self.assertEqual(sm._months_back(date(2025, 3, 31), 1), date(2025, 2, 28))

    def test_a_split_like_drop_is_flagged(self):
        self.assertIn("share split", sm.measure(self.days(3), [100, 50, 51])["notes"][-1])

    def test_a_share_that_moves_twice_the_index_has_a_beta_of_two(self):
        days = self.days(101)
        index, share = [100.0], [50.0]
        for i in range(100):
            move = 0.01 if i % 3 else -0.015
            index.append(index[-1] * (1 + move)); share.append(share[-1] * (1 + 2 * move))
        found = sm.against(dict(zip(days, share)), dict(zip(days, index)), "NIFTY 50")
        self.assertEqual((found["beta"], found["correlation"], found["days"]), (2.0, 1.0, 100))
        self.assertIsNone(sm.against(dict(zip(days[:50], share)), dict(zip(days, index)), "NIFTY 50"))

    def test_chart_series_line_up_and_stay_empty_until_there_is_enough_history(self):
        closes = [100 + i for i in range(210)]
        found = sm.chart(dict(zip(self.days(210), closes)), {})
        self.assertEqual({len(values) for values in found.values()}, {210})
        self.assertEqual((found["average50"][48], found["average50"][49], found["average200"][199]), (None, 124.5, 199.5))
        self.assertEqual((found["rsi"][13], found["rsi"][14], found["fall"][-1], found["index"][0]), (None, 100.0, 0.0, None))

    def value(self, price=100.0, **typed):
        fund = _fund(**{CASH: [(Y2, D(200))], "FreeCashFlow": [(Y2, D(100))]})  # debt 200 less cash 200: no net debt; 10 shares
        return sm.price_assumes("SYNTH.NS", fund, priced([price] * 3), today=END, **typed)

    def test_a_flat_cash_flow_for_ever_is_worth_cash_over_the_return_wanted(self):
        found = self.value(growth=D(0), wanted=D(10), later=D(0))  # 100 / 10% / 10 shares
        self.assertEqual((found["worth"], found["needs"]["pct"]), ("100.00", "0.0"))
        self.assertEqual(found["grid"]["wanted"], ["8", "10", "12"])
        self.assertEqual(found["grid"]["worth"][0][1], "125.00")  # 100 / 8% / 10
        self.assertGreater(D(self.value(price=200.0, growth=D(0), wanted=D(10), later=D(0))["needs"]["pct"]), 5)

    def test_past_growth_starts_the_sum_and_extreme_prices_are_not_given_a_false_number(self):
        found = self.value()
        self.assertEqual((found["past_growth"], found["growth"], found["wanted"], found["later"]), ("20.0", "15", "12", "5"))
        self.assertEqual(self.value(price=1_000_000.0)["needs"], {"beyond": "above", "pct": "40"})
        self.assertEqual(self.value(price=1.0)["needs"], {"beyond": "below", "pct": "-20"})
        with self.assertRaises(ValueError):
            self.value(wanted=D(6), later=D(5))
        for bad in ("abc", "NaN", "Infinity", "99"):
            with self.assertRaises(ValueError):
                sm.assumption("growth", bad)

    def test_a_missing_input_a_loss_or_another_currency_gives_no_value(self):
        prices = priced([100.0] * 3)
        self.assertIn("missing", sm.price_assumes("S", _fund(), prices, today=END)["reason"])  # cash not reported is unknown, not zero
        burning = _fund(**{CASH: [(Y2, D(1))], "FreeCashFlow": [(Y2, D(-5))]})
        self.assertIn("used more cash", sm.price_assumes("S", burning, prices, today=END)["reason"])
        dollars = _fund(currency="USD", **{CASH: [(Y2, D(1))]})
        self.assertIn("reports in", sm.price_assumes("S", dollars, prices, today=END)["reason"])
        self.assertEqual(sm.price_assumes("S", _fund(**{CASH: [(Y2, D(1))]}), prices, today=END + timedelta(days=900))["status"], "unavailable")


class ShareMeasuresApiTests(TestCase):
    def setUp(self):
        cache.clear()
        self.market = {"AAA.NS": priced(zigzag(300)), "BBB.NS": priced(zigzag(300, 0.01, -0.006)), "%5ENSEI": priced(zigzag(300, 0.012, -0.008, 20000))}
        self.enterContext(patch("apps.investments.services.research_packet.timezone.localdate", return_value=END))
        self.asked = []
        self.enterContext(patch.object(sm.research_packet, "fetch_prices", side_effect=self.prices))
        self.enterContext(patch.object(sm.research_packet, "fetch_fundamentals", side_effect=lambda s: _fund(**{CASH: [(Y2, D(50))]})))
        self.user = get_user_model().objects.create_user("synthetic-measures", password="Test12345!")
        self.client.force_login(self.user)

    def prices(self, symbol, *, years):
        self.asked.append(symbol)
        if symbol not in self.market:
            raise PublicHTTPError("api_error", status=404) if symbol == "GONE.NS" else PublicHTTPError("timeout")
        return self.market[symbol]

    def test_one_share_has_its_chart_facts_index_and_value_and_is_fetched_once(self):
        found = self.client.get(URL + "share/?symbol=aaa.ns").json()
        self.assertEqual((found["symbol"], found["against"]["index"], found["chart"]["index_name"]), ("AAA.NS", "NIFTY 50", "NIFTY 50"))
        self.assertEqual((len(found["chart"]["labels"]), found["value"]["status"]), (300, "estimated"))
        self.client.get(URL + "share/?symbol=AAA.NS&growth=3")
        self.assertEqual(self.asked, ["AAA.NS", "%5ENSEI"])
        del self.market["%5ENSEI"]
        cache.clear()
        self.assertIsNone(self.client.get(URL + "share/?symbol=AAA.NS").json()["against"])  # no index: the share still shows

    def test_bad_symbols_assumptions_and_an_outage_are_plain_errors(self):
        for query in ("", "?symbol=../x", "?symbol=AAA.NS&growth=900"):
            self.assertEqual(self.client.get(URL + "share/" + query).status_code, 400, query)
        self.assertEqual(self.client.get(URL + "share/?symbol=DOWN.NS").status_code, 502)
        self.client.logout()
        for kind in ("share/?symbol=AAA.NS", "compare/?symbols=AAA.NS,BBB.NS", "together/"):
            self.assertIn(self.client.get(URL + kind).status_code, (401, 403))

    def test_comparison_starts_every_share_at_100_and_names_what_it_skipped(self):
        found = self.client.get(URL + "compare/?symbols=AAA.NS, BBB.NS,GONE.NS").json()
        self.assertEqual([s["values"][0] for s in found["series"]], [100.0, 100.0])
        self.assertEqual({len(s["values"]) for s in found["series"]}, {len(found["labels"])})
        self.assertEqual(found["skipped"], [{"symbol": "GONE.NS", "reason": "No dated prices came back."}])
        self.assertEqual((found["rows"][0]["net_margin_pct"], found["rows"][0]["debt_to_equity"]), ("15.0", "0.20"))
        for symbols in ("AAA.NS", "AAA.NS,AAA.NS", "AAA.NS,GONE.NS", "A,B,C,D,E,F"):
            self.assertEqual(self.client.get(URL + f"compare/?symbols={symbols}").status_code, 400, symbols)

    def hold(self, name, value, user=None, **extra):
        return Investment.objects.create(user=user or self.user, asset_type=extra.pop("asset_type", "equity"), asset_name=name,
                                         invested_amount=value, current_value=value, **extra)

    def test_shares_together_split_the_risk_and_send_only_symbols(self):
        self.hold("AAA.NS", 6000); self.hold("BBB.NS", 4000); self.hold("Synthetic fund", 5000, asset_type="mutual_fund")
        self.hold("CCC.NS", 9000, currency="USD")
        other = get_user_model().objects.create_user("synthetic-measures-other", password="Test12345!")
        self.hold("ZZZ.NS", 1000, user=other)
        found = self.client.get(URL + "together/").json()
        self.assertEqual([row["money_pct"] for row in found["holdings"]], [60.0, 40.0])
        self.assertAlmostEqual(sum(row["risk_pct"] for row in found["holdings"]), 100, delta=0.2)
        self.assertGreater(found["holdings"][0]["risk_pct"], 60)  # it swings more, so it carries more than its share of money
        self.assertEqual((found["acts_like"], found["correlation"]["rows"][0][0]), (1.9, 1.0))
        self.assertEqual(found["left_out"], ["Synthetic fund"])
        self.assertEqual(set(self.asked), {"AAA.NS", "BBB.NS", "%5ENSEI"})

    def test_fewer_than_two_shares_says_what_is_needed_and_fetches_nothing(self):
        self.hold("Synthetic fund", 5000, asset_type="mutual_fund")
        found = self.client.get(URL + "together/").json()
        self.assertEqual((found["status"], self.asked), ("unavailable", []))
        self.assertIn("at least two shares", found["reason"])

    def test_the_risk_team_gets_the_same_measured_facts(self):
        facts = sm.risk_facts(self.market["AAA.NS"])
        self.assertIn("worst 1 in 20 days it lost 1.0% or more", facts[0])
        self.assertEqual(sm.risk_facts(priced([100.0, 101.0])), [])
