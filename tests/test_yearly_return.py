"""Dated instalments and the yearly return of a holding. Synthetic records only."""
import csv
from datetime import date, timedelta
from decimal import Decimal as D
from io import BytesIO, StringIO
from unittest.mock import patch
import zipfile

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.investments.models import Investment, InvestmentInstalment
from apps.investments.services.yearly_return import monthly_dates, solve, yearly_return


class YearlyReturnMathsTests(SimpleTestCase):
    def test_known_rates(self):
        self.assertEqual(solve([(365, 1000.0)], 1100.0), 10.0)
        self.assertEqual(solve([(730, 1000.0), (365, 1000.0)], 2310.0), 10.0)  # 1000 x 1.21 + 1000 x 1.1
        self.assertEqual(solve([(730, 1000.0)], 810.0), -10.0)
        self.assertEqual(solve([(365, 1000.0)], 0.0), -100.0)

    def test_no_rate_is_unknown_not_zero(self):
        self.assertIsNone(solve([(365, 1000.0), (0, 500.0)], 400.0))  # worth less than what went in that same day

    def test_money_taken_out_counts_on_its_date(self):
        self.assertEqual(solve([(730, D(1000)), (365, D(-600))], D(550)), 10.0)  # 1000 x 1.21 - 600 x 1.1
        self.assertEqual(solve([(730, D(1000)), (365, D(-550))], D(0)), -45.0)  # all sold, at a loss
        self.assertEqual(solve([(730, D(1000)), (365, D("0.1")), (365, D("0.2")), (365, D("-0.3"))], D(1210)), 10.0)  # one day's entries cancel exactly

    def test_more_than_one_possible_rate_is_unknown(self):
        flows = [(730, D(100)), (365, D(-230))]
        self.assertIsNone(solve(flows, D(-132)))  # both 10% and 20% balance it
        self.assertIsNone(solve(flows, D(-140)))  # and here none does
        self.assertEqual(solve([(1095, D(1000)), (730, D(-500)), (365, D(1000))], D(1826)), 10.0)  # in, out, in again: still one rate

    def test_monthly_dates_stay_on_the_day_and_end_short_months_on_their_last(self):
        self.assertEqual(monthly_dates(date(2025, 11, 30), date(2026, 3, 29)),
                         [date(2025, 11, 30), date(2025, 12, 30), date(2026, 1, 30), date(2026, 2, 28)])


class InstalmentTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("instalment-owner")
        self.other = get_user_model().objects.create_user("instalment-other")
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.today = timezone.localdate()
        self.fund = Investment.objects.create(user=self.user, asset_type="mutual_fund", asset_name="Synthetic fund", currency="INR",
            invested_amount=D("2000"), current_value=D("2310"), value_date=self.today)
        self.url = f"/api/investments/{self.fund.pk}/instalments/"

    def add(self, days, amount="1000", **extra):
        return self.client.post(self.url, {"paid_on": self.today - timedelta(days=days), "amount": amount, **extra}, format="json")

    def result(self):
        return self.client.get("/api/investments/").json()[0]["yearly_return"]

    def test_return_appears_only_when_the_instalments_match_and_changes_no_amount(self):
        self.assertEqual(self.result()["state"], "none")
        self.assertEqual(self.add(730).json(), {"added": 1})
        self.assertGreater(Investment.objects.get().updated_at, self.fund.updated_at)  # so the cached page is drawn again
        self.assertEqual((self.result()["state"], self.result()["missing"], self.result()["percent"]), ("incomplete", 1000.0, None))
        self.add(365)
        self.assertEqual((self.result()["state"], self.result()["percent"]), ("ready", 10.0))
        self.fund.refresh_from_db()
        self.assertEqual((self.fund.invested_amount, self.fund.current_value, self.fund.units), (D("2000"), D("2310"), None))

    def test_stamp_duty_left_out_of_the_invested_amount_still_matches(self):
        Investment.objects.filter(pk=self.fund.pk).update(invested_amount=D("1999.90"))
        self.add(730); self.add(365)
        self.assertEqual(self.result()["state"], "ready")

    def take(self, days, amount, cost, **extra):
        return self.add(days, amount, taken_out=True, cost=cost, **extra)

    def test_a_part_sale_and_a_dividend_count_without_changing_any_figure(self):
        self.add(1095, "3000")
        self.assertEqual((self.result()["state"], self.result()["missing"]), ("incomplete", -1000.0))
        before = Investment.objects.values().get()
        summary = lambda: {key: value for key, value in self.client.get("/api/investments/summary/").json()["summary"].items() if key != "yearly_return"}
        shown = summary()
        self.assertEqual(self.take(730, "1300", "1000").status_code, 201)
        self.assertEqual(self.take(730, "100", "0").status_code, 201)  # a dividend on the same day
        self.assertEqual((self.result()["state"], self.result()["total"], self.result()["taken_out"]), ("ready", 2000.0, 2))
        self.assertEqual(self.result()["percent"], 10.1)  # 3000 r^3 - 1400 r^2 = 2310
        self.assertEqual({**Investment.objects.values().get(), "updated_at": None}, {**before, "updated_at": None})
        self.assertEqual(summary(), shown)
        self.assertEqual([(row["amount"], row["cost"]) for row in self.client.get(self.url).json()["instalments"]], [(3000.0, None), (-1300.0, 1000.0), (-100.0, 0.0)])

    def test_a_holding_sold_completely_still_has_its_return(self):
        Investment.objects.filter(pk=self.fund.pk).update(invested_amount=0, current_value=0)
        self.add(730, "2000.10"); self.take(365, "2200", "2000")  # the stamp duty is not in the statement's cost
        self.assertEqual((self.result()["state"], self.result()["percent"]), ("ready", 10.0))

    def test_money_taken_out_before_it_was_paid_in_shows_no_return(self):
        self.take(800, "100", "0"); self.add(730, "2000")
        self.assertEqual(self.result()["state"], "early")
        self.client.delete(self.url)
        self.add(730); self.take(600, "1500", "1500"); self.add(500, "2500")
        self.assertEqual((self.result()["state"], self.result()["percent"]), ("early", None))

    def test_entries_that_fit_no_single_rate_say_so(self):
        Investment.objects.filter(pk=self.fund.pk).update(invested_amount=0, current_value=0)
        self.add(1095, "100"); self.take(730, "230", "100"); self.add(365, "132"); self.take(364, "0.01", "132")
        self.assertEqual((self.result()["state"], self.result()["percent"]), ("unavailable", None))
        self.assertEqual(self.client.get("/api/investments/summary/").json()["summary"]["yearly_return"], {"percent": None, "counted": 0, "of": 1})

    def test_wrong_withdrawals_are_refused(self):
        for extra in ({"taken_out": True}, {"taken_out": True, "cost": None}, {"taken_out": True, "cost": "-1"}, {"taken_out": True, "cost": "NaN"}, {"cost": "5"}):
            self.assertEqual(self.add(10, "10", **extra).status_code, 400, extra)
        self.assertEqual(self.take(10, "-10", "5").status_code, 400)
        self.assertEqual(self.take(10, "10", "5").status_code, 201)
        self.assertEqual(self.take(10, "10", "5").json(), {"added": 0})
        self.assertEqual(self.take(10, "10", "6").status_code, 400)  # the same sale with another cost: which one is right is not guessed
        self.assertEqual(self.fund.instalments.get().cost, D("5"))

    def test_remove_my_data_takes_the_withdrawals_too(self):
        from apps.users.services import clear_user_fed_data
        self.take(10, "10", "5")
        clear_user_fed_data(self.user)
        self.assertFalse(InvestmentInstalment.objects.exists())

    def test_missing_date_newer_instalment_and_short_time_give_the_reason(self):
        self.add(200, "2000")
        self.assertEqual(self.result()["state"], "short")
        self.fund.value_date = self.today - timedelta(days=300)
        self.fund.save()
        self.assertEqual(self.result()["state"], "newer")
        self.fund.value_date = None
        self.fund.save()
        self.assertEqual(self.result()["state"], "undated")

    def test_a_monthly_series_is_added_once(self):
        until = self.today.isoformat()
        first = self.add(400, "100", monthly_until=until).json()["added"]
        self.assertGreaterEqual(first, 13)
        self.assertEqual(self.add(400, "100", monthly_until=until).json(), {"added": 0})
        self.assertEqual(self.fund.instalments.count(), first)

    def test_wrong_entries_are_refused(self):
        for days, amount, extra in ((-1, "10", {}), (10, "0", {}), (10, "-5", {}), (10, "NaN", {}), (10, None, {}),
                                    (10, "10", {"monthly_until": self.today - timedelta(days=20)}),
                                    (10, "10", {"monthly_until": self.today + timedelta(days=20)}),
                                    (365 * 60, "10", {"monthly_until": self.today})):
            self.assertEqual(self.add(days, amount, **extra).status_code, 400, (days, amount, extra))
        self.assertFalse(InvestmentInstalment.objects.exists())

    def test_another_person_can_neither_read_add_nor_remove(self):
        self.add(730)
        row = self.fund.instalments.get()
        self.client.force_authenticate(self.other)
        self.assertEqual([self.client.get(self.url).status_code, self.add(10).status_code, self.client.delete(self.url).status_code,
                          self.client.delete(f"{self.url}{row.pk}/").status_code], [404] * 4)
        self.assertEqual(self.fund.instalments.count(), 1)

    def test_remove_one_or_all(self):
        self.add(730); self.add(365)
        first = self.client.get(self.url).json()["instalments"][0]
        self.assertEqual((first["paid_on"], first["amount"]), ((self.today - timedelta(days=730)).isoformat(), 1000.0))
        self.assertEqual(self.client.delete(f"{self.url}{first['id']}/").status_code, 204)
        self.assertEqual(self.result()["count"], 1)
        self.assertEqual(self.client.delete(self.url).status_code, 204)
        self.assertEqual(self.result()["state"], "none")

    def test_the_data_export_holds_only_the_owners_instalments(self):
        self.add(730); self.take(10, "10", "5")
        foreign = Investment.objects.create(user=self.other, asset_type="gold", asset_name="Foreign")
        InvestmentInstalment.objects.create(user=self.other, investment=foreign, paid_on=self.today, amount=D("7"))
        archive = zipfile.ZipFile(BytesIO(self.client.get("/api/expenses/export/financial/").content))
        rows = list(csv.DictReader(StringIO(archive.read("investment-instalments.csv").decode())))
        self.assertEqual([(row["investment_id"], row["amount"], row["cost"]) for row in rows], [(str(self.fund.pk), "1000.00", ""), (str(self.fund.pk), "-10.00", "5.00")])


class PpfYearTests(TestCase):
    def test_only_a_ppf_account_says_what_was_paid_in_since_april(self):
        user = get_user_model().objects.create_user("synthetic-ppf")
        holding = Investment.objects.create(user=user, asset_type="ppf", asset_name="Synthetic PPF", currency="INR", invested_amount=60000, current_value=60000)
        for day, amount in ((date(2026, 3, 31), 10000), (date(2026, 4, 1), 20000), (date(2027, 3, 31), 30000)):
            holding.instalments.create(user=user, paid_on=day, amount=amount)
        with patch("apps.investments.services.yearly_return.timezone.localdate", return_value=date(2027, 3, 31)):
            self.assertEqual(yearly_return(holding)["ppf_this_year"], 50000)
        holding.asset_type = "epf"
        self.assertNotIn("ppf_this_year", yearly_return(holding))
