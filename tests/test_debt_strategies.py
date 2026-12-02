"""FIN2-004: debt strategies on identical assumptions. Hand-checkable synthetic fixtures; the API proves it writes nothing."""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from apps.loans.models import Loan
from apps.loans.services.debt_strategies import compare
from apps.loans.services.prepayment import _monthly_rate, schedule

START = date(2027, 1, 1)


def by_key(result):
    return {item["key"]: item for item in result["strategies"]}


class DebtStrategyFixtureTests(SimpleTestCase):
    def test_zero_interest_loan_is_plain_arithmetic_for_every_strategy(self):
        result = by_key(compare([{"name": "Synthetic", "balance": "12000", "rate": "0", "emi": "1000"}], start=START,
                                monthly_extra="1000", lump_sum="6000", consolidation_rate="0"))
        self.assertEqual((result["as_scheduled"]["months"], result["as_scheduled"]["total_paid"]), (12, "12000.00"))
        for key in ("avalanche", "snowball", "higher_emi", "consolidation", "foreclosure_fund", "lump_sum"):
            with self.subTest(key=key):
                self.assertEqual((result[key]["months"], result[key]["total_interest"], result[key]["total_paid"]), (6, "0.00", "12000.00"))
        self.assertEqual(result["as_scheduled"]["debt_free"], "2027-12")
        self.assertEqual(result["avalanche"]["debt_free"], "2027-06")

    def test_as_scheduled_interest_matches_the_existing_loan_schedule_of_each_loan(self):
        loans = [{"name": "Card", "balance": "50000", "rate": "36", "emi": "5000"}, {"name": "Car", "balance": "200000", "rate": "9.5", "emi": "6500"}]
        expected = sum(interest for loan in loans for _, interest in
                       schedule(Decimal(loan["balance"]), Decimal(loan["emi"]), _monthly_rate(loan["rate"])))
        months = max(len(schedule(Decimal(loan["balance"]), Decimal(loan["emi"]), _monthly_rate(loan["rate"]))) for loan in loans)
        result = by_key(compare(loans, start=START))
        self.assertEqual((Decimal(result["as_scheduled"]["total_interest"]), result["as_scheduled"]["months"]), (expected, months))
        # With no extra money, avalanche spends exactly the EMIs, but rolls each freed EMI on, so it can only cost less.
        self.assertLessEqual(Decimal(result["avalanche"]["total_interest"]), expected)

    def test_avalanche_clears_the_dearest_loan_first_and_never_costs_more_than_snowball(self):
        loans = [{"name": "Dear card", "balance": "90000", "rate": "36", "emi": "4000"},
                 {"name": "Small cheap", "balance": "20000", "rate": "8", "emi": "1500"}]
        result = compare(loans, start=START, monthly_extra="6000")
        strategies = by_key(result)
        self.assertEqual(strategies["avalanche"]["order"][0]["name"], "Dear card")
        self.assertEqual(strategies["snowball"]["order"][0]["name"], "Small cheap")
        self.assertLess(Decimal(strategies["avalanche"]["total_interest"]), Decimal(strategies["snowball"]["total_interest"]))
        for key in ("avalanche", "snowball", "higher_emi"):
            self.assertLess(Decimal(strategies[key]["total_interest"]), Decimal(strategies["as_scheduled"]["total_interest"]))
        # One set of assumptions, echoed once for every strategy.
        self.assertEqual(result["assumptions"]["start"], "2027-01")
        self.assertEqual(result["assumptions"]["monthly_budget"], "11500.00")

    def test_foreclosure_fee_is_paid_on_top_and_shown(self):
        plain = by_key(compare([{"name": "L", "balance": "12000", "rate": "0", "emi": "1000"}], start=START, monthly_extra="1000"))
        fee = by_key(compare([{"name": "L", "balance": "12000", "rate": "0", "emi": "1000"}], start=START, monthly_extra="1000",
                             foreclosure_fee_percent="2"))
        # Month 7: 5,000 left after the EMI, the fund holds 7,000, so it closes 5,000 + 2% fee (100).
        self.assertEqual((fee["foreclosure_fund"]["months"], fee["foreclosure_fund"]["fees"], fee["foreclosure_fund"]["total_paid"]),
                         (7, "100.00", "12100.00"))
        self.assertEqual(plain["foreclosure_fund"]["fees"], "0.00")

    def test_unknowns_stay_unknown_and_unpayable_loans_are_flagged(self):
        result = compare([{"name": "Never", "balance": "100000", "rate": "24", "emi": "1000"},
                          {"name": "No rate", "balance": "5000", "rate": None, "emi": "500"}], start=START, monthly_extra="5000")
        self.assertEqual(result["left_out"], [{"name": "No rate", "reason": "rate not recorded"}])
        strategies = by_key(result)
        self.assertEqual((strategies["as_scheduled"]["status"], strategies["as_scheduled"]["loan"]), ("never_repaid", "Never"))
        self.assertEqual(strategies["avalanche"]["status"], "ok")
        self.assertEqual(strategies["consolidation"], {"key": "consolidation", "title": "Consolidate into one loan", "status": "unavailable",
                                                       "reason": "Needs the new lender's interest rate."})
        with self.assertRaises(ValueError):
            compare([], start=START, monthly_extra="-1")


class DebtStrategyApiTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("fin2_strategy_owner", password="unused-synthetic-pass-1")
        other = get_user_model().objects.create_user("fin2_strategy_other", password="unused-synthetic-pass-1")
        common = dict(loan_type="personal", principal="100000", interest_rate="12", tenure_months=24, start_date=date(2026, 1, 1))
        Loan.objects.create(user=self.owner, lender="Synthetic Bank", emi="5000", remaining_balance="60000", **common)
        Loan.objects.create(user=self.owner, lender="Estimated", emi="900", remaining_balance="9000", verification_status="estimated", **common)
        Loan.objects.create(user=self.owner, lender="Dollar", emi="100", remaining_balance="1000", currency="USD", **common)
        Loan.objects.create(user=other, lender="Not yours", emi="5000", remaining_balance="60000", **common)
        self.client.force_login(self.owner)

    def test_reads_only_the_owners_confirmed_rupee_loans_and_writes_nothing(self):
        before = list(Loan.objects.order_by("id").values())
        response = self.client.get("/api/loans/strategies/", {"monthly_extra": "2000", "consolidation_rate": "10.5"})
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual([loan["name"] for loan in data["loans"]], ["Synthetic Bank"])
        self.assertEqual((data["currency"], data["other_currency_loans"]), ("INR", 1))
        self.assertEqual(data["assumptions"]["monthly_budget"], "7000.00")
        self.assertEqual(list(Loan.objects.order_by("id").values()), before)

    def test_rejects_bad_input_and_needs_sign_in(self):
        self.assertEqual(self.client.get("/api/loans/strategies/", {"monthly_extra": "-5"}).status_code, 400)
        self.assertEqual(self.client.get("/api/loans/strategies/", {"consolidation_rate": "90"}).status_code, 400)
        self.assertEqual(self.client.get("/api/loans/strategies/", {"lump_sum": "abc"}).status_code, 400)
        self.client.logout()
        self.assertIn(self.client.get("/api/loans/strategies/").status_code, (401, 403))
