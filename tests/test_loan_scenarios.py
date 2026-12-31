"""FIN2-006: side-by-side scenarios. Hand-checkable synthetic fixtures; the API proves it writes nothing."""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from apps.loans.models import Loan
from apps.loans.services.prepayment import _monthly_rate, level_emi, schedule
from apps.loans.services.scenarios import compare

BASE = {"liquid_cash": "100000", "essential_monthly_outflow": "20000", "monthly_income": "50000", "recurring_emi_burden": "0"}
FLAT = [{"id": 1, "name": "Flat", "balance": "12000", "rate": "0", "emi": "1000"}]
SAME_FIELDS = {"title", "monthly_cash_flow", "total_interest", "total_repaid", "months", "fees", "cash_after", "emergency_months",
               "debt_to_income", "wealth_at_horizon", "risk", "notes"}


class ScenarioFixtureTests(SimpleTestCase):
    def test_new_loan_or_pay_from_savings(self):
        loan, pay = compare("new_loan_or_pay", {"amount": "12000", "rate": "0", "months": "12"}, baseline=BASE)["options"]
        self.assertEqual((loan["monthly_cash_flow"], loan["total_repaid"], loan["months"], loan["cash_after"]),
                         (Decimal("-1000.00"), Decimal("12000.00"), 12, Decimal("100000.00")))
        # 1,00,000 over 20,000 + 1,000 a month is 4.8 months; 1,000 of 50,000 income is 2%.
        self.assertEqual((loan["emergency_months"], loan["debt_to_income"]), (Decimal("4.8"), Decimal("2.0")))
        self.assertEqual((pay["cash_after"], pay["emergency_months"], pay["months"]), (Decimal("88000.00"), Decimal("4.4"), 0))
        self.assertIn("Leaves under 6 months of essential spending.", pay["risk"])
        self.assertEqual(set(loan), SAME_FIELDS); self.assertEqual(set(pay), SAME_FIELDS)

    def test_interest_matches_the_shared_loan_schedule_and_fees_are_counted(self):
        loan, _ = compare("new_loan_or_pay", {"amount": "500000", "rate": "11", "months": "60", "fee_percent": "1"}, baseline=BASE)["options"]
        emi = level_emi(Decimal("500000"), 60, _monthly_rate("11"))
        interest = sum(i for _, i in schedule(Decimal("500000"), emi, _monthly_rate("11")))
        self.assertEqual((loan["monthly_cash_flow"], loan["total_interest"], loan["fees"]), (-emi, interest, Decimal("5000.00")))
        self.assertEqual(loan["total_repaid"], Decimal("500000") + interest + Decimal("5000"))

    def test_consolidate_or_keep(self):
        loans = FLAT + [{"id": 2, "name": "Other", "balance": "6000", "rate": "0", "emi": "500"}]
        keep, merged = compare("consolidate_or_keep", {"rate": "0", "months": "9", "fee_percent": "1"}, baseline=BASE, loans=loans)["options"]
        self.assertEqual((keep["monthly_cash_flow"], keep["months"], keep["total_repaid"]), (Decimal("-1500.00"), 12, Decimal("18000.00")))
        # 18,000 plus a 1% fee (180) over 9 months: 2,020 a month.
        self.assertEqual((merged["monthly_cash_flow"], merged["fees"], merged["total_repaid"]), (Decimal("-2020.00"), Decimal("180.00"), Decimal("18180.00")))

    def test_prepay_or_invest_and_prepay_or_keep_cash(self):
        prepay, invest = compare("foreclose_or_invest", {"loan": "1", "amount": "6000", "expected_return": "0"}, baseline=BASE, loans=FLAT)["options"]
        self.assertEqual((prepay["months"], prepay["cash_after"], prepay["wealth_at_horizon"]), (6, Decimal("94000.00"), Decimal("6000.00")))
        self.assertEqual((invest["months"], invest["cash_after"], invest["wealth_at_horizon"]), (12, Decimal("100000.00"), Decimal("6000.00")))
        _, cash = compare("prepay_home_or_keep_cash", {"loan": "1", "amount": "6000"}, baseline=BASE, loans=FLAT)["options"]
        self.assertEqual(cash["title"], "Keep the cash")
        with self.assertRaises(ValueError):
            compare("foreclose_or_invest", {"loan": "99", "amount": "1", "expected_return": "0"}, baseline=BASE, loans=FLAT)

    def test_higher_emi_or_save_compares_at_the_same_horizon(self):
        higher, save = compare("higher_emi_or_save", {"loan": "1", "extra": "1000"}, baseline=BASE, loans=FLAT)["options"]
        # Loan closes in 6 months, then 2,000 a month is saved for 6 more; saving 1,000 for 12 months ties at 0%.
        self.assertEqual((higher["months"], higher["wealth_at_horizon"]), (6, Decimal("12000.00")))
        self.assertEqual((save["months"], save["wealth_at_horizon"]), (12, Decimal("12000.00")))
        dear = [{"id": 1, "name": "Dear", "balance": "120000", "rate": "14", "emi": "6000"}]
        higher, save = compare("higher_emi_or_save", {"loan": "1", "extra": "3000", "savings_rate": "6"}, baseline=BASE, loans=dear)["options"]
        self.assertLess(higher["total_interest"], save["total_interest"])

    def test_buy_now_or_later(self):
        now, later = compare("buy_now_or_later", {"price": "12000", "monthly_saving": "1000", "rate": "0", "months": "12"}, baseline=BASE)["options"]
        self.assertEqual((now["months"], later["months"], later["total_repaid"]), (12, 12, Decimal("12000.00")))
        _, never = compare("buy_now_or_later", {"price": "12000", "monthly_saving": "1", "rate": "0", "months": "12", "price_growth": "30"},
                           baseline=BASE)["options"]
        self.assertIn("The saving never catches the price at these rates", never["notes"][0])
        self.assertEqual((never["months"], never["total_repaid"]), (None, None))  # not a wait of 1,200 months

    def test_unknown_figures_stay_unknown_and_bad_input_is_refused(self):
        loan, _ = compare("new_loan_or_pay", {"amount": "1000", "rate": "0", "months": "1"})["options"]
        self.assertEqual((loan["cash_after"], loan["emergency_months"], loan["debt_to_income"], loan["risk"]),
                         (None, None, None, ["No flag from your recorded figures."]))
        unknown = {**BASE, "metric_states": {"liquid_cash": {"status": "unavailable"}}}
        loan, _ = compare("new_loan_or_pay", {"amount": "1000", "rate": "0", "months": "1"}, baseline=unknown)["options"]
        self.assertEqual((loan["cash_after"], loan["emergency_months"]), (None, None))
        for kind, params in (("nope", {}), ("new_loan_or_pay", {"amount": "-1", "rate": "0", "months": "1"}),
                             ("new_loan_or_pay", {"amount": "1", "rate": "90", "months": "1"}), ("consolidate_or_keep", {"rate": "1", "months": "1"})):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                compare(kind, params)


class ScenarioApiTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("fin2_scenario_owner", password="unused-synthetic-pass-1")
        other = get_user_model().objects.create_user("fin2_scenario_other", password="unused-synthetic-pass-1")
        common = dict(loan_type="personal", principal="100000", interest_rate="12", tenure_months=24, start_date=date(2026, 1, 1))
        self.loan = Loan.objects.create(user=self.owner, lender="Synthetic Bank", emi="5000", remaining_balance="60000", **common)
        self.estimated = Loan.objects.create(user=self.owner, lender="Estimated", emi="900", remaining_balance="9000", verification_status="estimated", **common)
        self.foreign = Loan.objects.create(user=other, lender="Not yours", emi="5000", remaining_balance="60000", **common)
        self.client.force_login(self.owner)

    def test_reads_only_the_owners_confirmed_loans_and_writes_nothing(self):
        before = list(Loan.objects.order_by("id").values())
        self.assertIn("higher_emi_or_save", self.client.get("/api/loans/scenarios/").json()["kinds"])
        response = self.client.get("/api/loans/scenarios/", {"kind": "foreclose_or_invest", "loan": self.loan.pk, "amount": "20000", "expected_return": "8"})
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual([loan["name"] for loan in data["loans"]], ["Synthetic Bank"])
        self.assertEqual(len(data["options"]), 2)
        self.assertIsInstance(data["options"][0]["total_interest"], str)
        self.assertEqual(list(Loan.objects.order_by("id").values()), before)

    def test_isolation_bad_input_and_sign_in(self):
        for loan in (self.foreign, self.estimated):
            self.assertEqual(self.client.get("/api/loans/scenarios/", {"kind": "higher_emi_or_save", "loan": loan.pk, "extra": "100"}).status_code, 400)
        self.assertEqual(self.client.get("/api/loans/scenarios/", {"kind": "new_loan_or_pay", "amount": "abc", "rate": "1", "months": "1"}).status_code, 400)
        self.client.logout()
        self.assertIn(self.client.get("/api/loans/scenarios/").status_code, (401, 403))
