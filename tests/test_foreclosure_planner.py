"""FIN2-005: monthly foreclosure-fund planner. Hand-checkable synthetic fixtures; the API proves it writes nothing."""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from apps.loans.models import Loan
from apps.loans.services.foreclosure_planner import fee_terms, plan
from apps.loans.services.prepayment import _monthly_rate, schedule

START = date(2027, 1, 1)
NO_FEE = {"basis": "estimated", "percent": Decimal("0"), "gst_percent": Decimal("18"), "source": "test"}


class ForeclosurePlannerFixtureTests(SimpleTestCase):
    def test_zero_interest_loan_closes_when_the_fund_meets_the_balance_and_is_not_worth_it(self):
        result = plan({"name": "Synthetic", "balance": "12000", "rate": "0", "emi": "1000"}, start=START, savings=["1000"], terms=NO_FEE)
        option = result["options"][0]
        # Month 6: 6,000 left after the EMI, 6,000 saved.
        self.assertEqual((option["months"], option["closes"], option["left_after_closing"]), (6, "2027-06", Decimal("0.00")))
        self.assertEqual(result["recommendation"]["plan"], "do_not_foreclose")
        self.assertEqual(result["keep_emi"]["closes"], "2027-12")

    def test_foreclosure_is_never_assumed_free(self):
        terms = fee_terms()
        self.assertEqual((terms["basis"], terms["percent"], terms["gst_percent"]), ("estimated", Decimal("4"), Decimal("18")))
        self.assertIn("Not your lender's figure", terms["source"])
        result = plan({"name": "L", "balance": "100000", "rate": "0", "emi": "10000"}, start=START, savings=["10000"], terms=terms)
        option = result["options"][0]
        # Month 6: 40,000 left; 4% is 1,600 and GST 288, so 1,888; the fund holds 60,000 and keeps 18,112.
        self.assertEqual((option["months"], option["fee"], option["left_after_closing"]), (6, Decimal("1888.00"), Decimal("18112.00")))
        self.assertEqual(option["net_saving"], Decimal("-1888.00"))
        self.assertEqual(result["recommendation"]["plan"], "do_not_foreclose")

    def test_the_lenders_verified_quote_beats_an_entered_estimate(self):
        terms = fee_terms({"principal": "100000", "charges": "3000", "tax": "540", "date": "2026-11-30"}, entered_percent="1")
        self.assertEqual((terms["basis"], terms["percent"], terms["gst_percent"]), ("verified", Decimal("3.00"), Decimal("18.00")))
        self.assertEqual(fee_terms(entered_percent="2")["basis"], "estimated")

    def test_interest_bearing_loan_saves_net_of_fees_and_recommends_one_plan(self):
        loan = {"name": "Personal", "balance": "200000", "rate": "14", "emi": "6000"}
        terms = fee_terms(entered_percent="2")
        result = plan(loan, start=START, savings=["5000", "10000", "20000"], terms=terms)
        keep = schedule(Decimal("200000"), Decimal("6000"), _monthly_rate("14"))
        self.assertEqual(result["keep_emi"]["interest"], sum(interest for _, interest in keep))
        best = max(result["options"], key=lambda item: item["net_saving"])
        self.assertEqual(result["recommendation"], {"plan": "save_and_close", "saving": best["saving"], "closes": best["closes"],
                                                    "text": f"Save {best['saving']} a month and close the loan in {best['closes']}."})
        for option in result["options"]:
            with self.subTest(saving=option["saving"]):
                rows = option["rows"]
                self.assertTrue(rows[-1]["closes"]); self.assertFalse(any(row["closes"] for row in rows[:-1]))
                self.assertEqual(option["net_saving"], option["interest_avoided"] - option["fee"])
                self.assertEqual(rows[-1]["fund"], option["saving"] * option["months"])  # saving is kept, never paid to the lender early
                self.assertGreater(option["fee"], 0)
        self.assertLess(result["options"][2]["months"], result["options"][0]["months"])

    def test_dearer_loan_emergency_fund_and_affordability_shape_the_recommendation(self):
        loan, terms = {"name": "Personal", "balance": "200000", "rate": "14", "emi": "6000"}, fee_terms(entered_percent="1")
        dearer = plan(loan, start=START, savings=["10000"], terms=terms, other_loans=[{"name": "Card", "rate": "36"}])
        self.assertEqual(dearer["recommendation"]["plan"], "clear_another_first")
        self.assertIn("Card", dearer["recommendation"]["text"])
        thin = plan(loan, start=START, savings=["10000"], terms=terms,
                    baseline={"monthly_income": 80000, "savings_capacity": 30000, "liquid_cash": 20000, "essential_monthly_outflow": 40000})
        self.assertEqual((thin["recommendation"]["plan"], thin["emergency"]["runway_months"]), ("build_emergency_fund_first", Decimal("0.5")))
        capped = plan(loan, start=START, savings=["5000", "10000", "20000"], terms=terms,
                      baseline={"monthly_income": 80000, "savings_capacity": 12000, "liquid_cash": 400000, "essential_monthly_outflow": 40000})
        self.assertEqual(capped["emergency"]["status"], "kept")
        self.assertEqual(capped["recommendation"]["saving"], Decimal("10000.00"))  # 20,000 is more than the usual monthly surplus

    def test_no_recorded_bank_account_is_unknown_cash_not_an_empty_emergency_fund(self):
        loan = {"name": "Personal", "balance": "200000", "rate": "14", "emi": "6000"}
        result = plan(loan, start=START, savings=["10000"], terms=fee_terms(entered_percent="1"),
                      baseline={"liquid_cash": 0, "essential_monthly_outflow": 40000, "metric_states": {"liquid_cash": {"status": "unavailable"}}})
        self.assertEqual((result["emergency"]["status"], result["emergency"]["runway_months"]), ("unknown", None))
        self.assertNotEqual(result["recommendation"]["plan"], "build_emergency_fund_first")

    def test_an_emi_below_the_interest_is_flagged(self):
        self.assertEqual(plan({"name": "L", "balance": "100000", "rate": "24", "emi": "1000"}, start=START, savings=["1"], terms=NO_FEE)["status"],
                         "never_repaid")


class ForeclosurePlanApiTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("fin2_plan_owner", password="unused-synthetic-pass-1")
        other = get_user_model().objects.create_user("fin2_plan_other", password="unused-synthetic-pass-1")
        common = dict(loan_type="personal", principal="250000", interest_rate="14", tenure_months=48, start_date=date(2026, 1, 1))
        self.loan = Loan.objects.create(user=self.owner, lender="Synthetic Bank", emi="6000", remaining_balance="200000", **common)
        self.blank = Loan.objects.create(user=self.owner, lender="No balance", emi="6000", remaining_balance=None, **common)
        self.foreign = Loan.objects.create(user=other, lender="Not yours", emi="6000", remaining_balance="200000", **common)
        self.client.force_login(self.owner)

    def test_plan_reads_only_and_lists_missing_contract_details(self):
        before = list(Loan.objects.order_by("id").values())
        response = self.client.get(f"/api/loans/{self.loan.pk}/foreclosure-plan/", {"saving": "10000", "fee_percent": "2"})
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual([option["saving"] for option in data["options"]], ["5000.00", "10000.00", "20000.00"])
        self.assertEqual(data["fees"]["basis"], "estimated")
        self.assertIn("lock-in period", data["missing"])
        self.assertIn("the lender's foreclosure terms (no verified foreclosure statement on file)", data["missing"])
        self.assertEqual(data["tracking"]["suggested_goal_name"], "Foreclose Synthetic Bank")
        self.assertEqual(list(Loan.objects.order_by("id").values()), before)

    def test_paid_this_year_counts_only_accepted_payments(self):
        """Audit 2026-12-22: payments waiting for review, and rejected ones, were counted as paid."""
        from decimal import Decimal
        from django.utils import timezone
        from apps.loans.models import LoanPaymentHistory
        for status, amount in (("matched", "6000"), ("review", "700"), ("rejected", "80")):
            LoanPaymentHistory.objects.create(loan=self.loan, payment_date=timezone.localdate(), amount=amount, match_status=status)
        tracking = self.client.get(f"/api/loans/{self.loan.pk}/foreclosure-plan/", {"saving": "10000"}).json()["tracking"]
        self.assertEqual((tracking["payments_this_year"], Decimal(str(tracking["paid_this_year"]))), (1, Decimal("6000")))

    def test_unknown_balance_isolation_and_bad_input(self):
        self.assertEqual(self.client.get(f"/api/loans/{self.blank.pk}/foreclosure-plan/", {"saving": "1000"}).json()["status"], "needs_details")
        self.assertEqual(self.client.get(f"/api/loans/{self.foreign.pk}/foreclosure-plan/", {"saving": "1000"}).status_code, 404)
        self.assertEqual(self.client.get(f"/api/loans/{self.loan.pk}/foreclosure-plan/").status_code, 400)
        self.assertEqual(self.client.get(f"/api/loans/{self.loan.pk}/foreclosure-plan/", {"saving": "1000", "fee_percent": "50"}).status_code, 400)
