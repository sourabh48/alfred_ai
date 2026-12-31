"""LOAN-07 to LOAN-16 (audit 2026-12-30). Every expected figure is worked out by hand, not taken from ALFRED's own functions."""
from datetime import date, datetime
from datetime import timezone as utc
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from apps.expenses.models import Expense
from apps.loans.models import Loan, LoanClosureDocument, LoanForeclosureSnapshot, LoanPaymentHistory
from apps.loans.services.credit_cards import assess, balance_transfer
from apps.loans.services.debt_strategies import compare as strategies
from apps.loans.services.loan_foreclosure_service import loan_foreclosure_service
from apps.loans.services.loan_intelligence import loan_intelligence_service
from apps.loans.services.scenarios import compare as scenario


class Synthetic(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("synthetic-wealth-loans")
        self.client.force_login(self.user)

    def loan(self, **fields):
        return Loan.objects.create(user=self.user, **{
            "loan_type": "personal", "lender": "Synthetic Fincorp", "loan_account_number": "SYNTH-778899", "principal": 1000000,
            "remaining_balance": 1000000, "interest_rate": 12, "emi": 20000, "tenure_months": 60, "start_date": date(2026, 1, 1),
            "verified_at": datetime(2026, 11, 20, tzinfo=utc.utc), **fields})

    def debit(self, on, amount=20000, text="SYNTHETIC FINCORP EMI SYNTH-778899"):
        return Expense.objects.create(user=self.user, amount=amount, transaction_date=on, direction="debit", classification="loan",
                                      category="loan", description=text, raw_description=text, merchant="Synthetic Fincorp",
                                      company_name="Synthetic Fincorp")

    def letter(self, loan, payable, on=date(2026, 12, 10), kind="foreclosure_statement"):
        document = LoanClosureDocument.objects.create(loan=loan, file_name="synthetic.pdf", verification_status="verified", parser_status="parsed")
        return LoanForeclosureSnapshot.objects.create(loan=loan, closure_document=document, document_type=kind, statement_date=on,
                                                      total_amount_payable=payable, outstanding_principal=payable)


class InterestByDaysTests(Synthetic):
    def post(self, loan, *payments):
        with patch.object(loan_intelligence_service, "match_expense_to_loan", return_value={"loan": loan, "confidence": 95.0, "reason": "synthetic"}):
            for on, amount in payments:
                self.debit(on, amount)
            loan_intelligence_service.detect_loan_payments(self.user)
        loan.refresh_from_db()
        return [(row.interest_paid, row.remaining_balance) for row in LoanPaymentHistory.objects.filter(loan=loan).order_by("payment_date")]

    def test_a_part_payment_carries_only_the_days_since_the_emi(self):
        # 5 Dec: one month on 10,00,000 at 12% is 10,000, so 10,000 of the EMI is principal: 9,90,000 left.
        # 10 Dec: five days on 9,90,000 = 9,90,000 x 12% x 5 / 365 = 1,627.40; 2,00,000 - 1,627.40 leaves 7,91,627.40 (not 6,99,900).
        # 5 Jan: the month from 5 Dec has 31 days and 26 are left: 7,916.274 x 26 / 31 = 6,639.46; 13,360.54 of principal; 7,78,266.86 left.
        rows = self.post(self.loan(), (date(2026, 12, 5), 20000), (date(2026, 12, 10), 200000), (date(2027, 1, 5), 20000))
        self.assertEqual(rows, [(D("10000.00"), D("990000.00")), (D("1627.40"), D("791627.40")), (D("6639.46"), D("778266.86"))])

    def test_an_emi_a_few_days_early_or_late_still_carries_one_month(self):
        # 10,000 -> 9,90,000; 9,900 -> 9,79,900; 9,799 -> 9,69,699. The bank debited on the 5th, the 7th and the 4th.
        rows = self.post(self.loan(), (date(2026, 12, 5), 20000), (date(2027, 1, 7), 20000), (date(2027, 2, 4), 20000))
        self.assertEqual(rows, [(D("10000.00"), D("990000.00")), (D("9900.00"), D("979900.00")), (D("9799.00"), D("969699.00"))])

    def test_a_first_part_payment_counts_from_the_day_the_balance_was_recorded(self):
        # Recorded 20 Nov, 2,00,000 paid on 30 Nov: ten days on 10,00,000 = 3,287.67; 8,03,287.67 left.
        rows = self.post(self.loan(), (date(2026, 11, 30), 200000))
        self.assertEqual(rows, [(D("3287.67"), D("803287.67"))])


class ClosingLetterTests(Synthetic):
    def patch_loan(self, loan, **body):
        response = self.client.patch(f"/api/loans/{loan.pk}/", body, content_type="application/json")
        loan.refresh_from_db()
        return response.status_code

    def test_no_field_ends_a_loan_without_its_letter(self):
        for body in ({"status": "closed"}, {"status": "foreclosed"}, {"remaining_balance": 0}, {"is_active": False}, {"closed_on": "2026-12-01"}):
            with self.subTest(body=body):
                loan = self.loan()
                self.assertEqual(self.patch_loan(loan, **body), 400)
                self.assertEqual((loan.status, loan.is_active, loan.remaining_balance), ("active", True, D("1000000.00")))
        with_letter = self.loan()
        self.letter(with_letter, 1000)
        self.assertEqual(self.patch_loan(with_letter, status="closed"), 200)
        self.assertEqual((with_letter.status, with_letter.is_active), ("closed", False))

    def test_editing_a_loan_that_is_paid_off_or_waiting_to_close_leaves_it_as_it_is(self):
        paid = self.loan(remaining_balance=0)
        self.assertEqual(self.patch_loan(paid, notes="synthetic", is_active=True), 200)
        self.assertTrue(paid.is_active)
        waiting = self.loan(status="foreclosure_pending", is_active=False)
        for body in ({"notes": "synthetic"}, {"notes": "synthetic", "is_active": True}):  # the page's edit form always sends is_active
            with self.subTest(body=body):
                self.assertEqual(self.patch_loan(waiting, **body), 200)
                self.assertEqual((waiting.status, waiting.is_active), ("foreclosure_pending", False))

    def test_a_loan_waiting_for_its_closing_payment_accepts_a_corrected_letter_and_a_closed_one_does_not(self):
        waiting = self.loan(status="foreclosure_pending", is_active=False)
        response = self.client.post(f"/api/loans/{waiting.pk}/payoff/", {})
        self.assertNotIn("already paid off", response.content.decode())
        closed = self.loan(status="closed", is_active=False)
        self.assertIn("already paid off", self.client.post(f"/api/loans/{closed.pk}/payoff/", {}).content.decode())


class ClosingPaymentTests(Synthetic):
    def state(self, loan, snapshot):
        closed = loan_foreclosure_service.reconcile_snapshot(snapshot)
        loan.refresh_from_db()
        return closed, loan.status

    def test_last_months_emi_does_not_close_the_loan(self):
        # The letter of 10 Dec asks for 10,300. The 10,000 EMI of 5 Dec was paid before it; the one of 5 Jan is an EMI, 300 short.
        for day in (date(2026, 12, 5), date(2027, 1, 5)):
            with self.subTest(day=day):
                Expense.objects.all().delete()
                loan = self.loan(remaining_balance=10300, emi=10000)
                self.debit(day, 10000)
                self.assertEqual(self.state(loan, self.letter(loan, 10300)), (False, "foreclosure_pending"))

    def test_a_payment_short_of_the_letter_does_not_close_the_loan(self):
        loan = self.loan(remaining_balance=500000)
        self.debit(date(2026, 12, 12), 493000, "SYNTHETIC FINCORP FORECLOSURE SYNTH-778899")
        snapshot = self.letter(loan, 500000)
        self.assertEqual(self.state(loan, snapshot), (False, "foreclosure_pending"))
        # The missing 7,000 arrives two days later: 4,93,000 + 7,000 = 5,00,000.
        self.debit(date(2026, 12, 14), 7000, "SYNTHETIC FINCORP FORECLOSURE SYNTH-778899")
        self.assertEqual(self.state(loan, snapshot), (True, "foreclosed"))

    def test_the_corrected_letter_decides_what_is_still_to_be_paid(self):
        loan = self.loan(remaining_balance=500000)
        self.letter(loan, 480000)
        self.letter(loan, 500000)
        Loan.objects.filter(pk=loan.pk).update(status="foreclosure_pending", is_active=False)
        self.debit(date(2026, 12, 12), 480000, "SYNTHETIC FINCORP FORECLOSURE SYNTH-778899")
        self.assertEqual(loan_foreclosure_service.reconcile_pending_foreclosures(user=self.user), [])
        loan.refresh_from_db()
        self.assertEqual(loan.status, "foreclosure_pending")


class CardTests(SimpleTestCase):
    def assess(self, **fields):
        base = dict(statement_balance=D("50000"), minimum_due=D("2500"), amount_paid=D("50000"), due_date=date(2026, 12, 5), apr=D("42"),
                    late_fee=D("1000"), interest_free_days=50, unbilled_spend=None, paid_on=date(2026, 12, 20))
        return assess(SimpleNamespace(**{**base, **fields}), today=date(2026, 12, 31))

    def test_paying_in_full_after_the_due_date_still_costs_interest(self):
        # 50,000 x 42% / 12 = 1,750; GST 18% = 315; 2,065 in all. A late fee is not known: the minimum may have been paid on time.
        late = self.assess()
        self.assertEqual((late["status"], late["interest_estimate"], late["gst_on_interest"], late["cost_estimate"]),
                         ("paid_late", D("1750.00"), D("315.00"), D("2065.00")))
        self.assertNotIn("no interest", late["text"])
        self.assertEqual(self.assess(late_fee=None)["cost_estimate"], D("2065.00"))
        on_time = self.assess(paid_on=date(2026, 12, 5))
        self.assertEqual((on_time["status"], on_time["cost_estimate"]), ("paid_in_full", D("0")))

    def test_an_unrecorded_payment_day_is_not_called_free(self):
        unknown = self.assess(paid_on=None)
        self.assertEqual((unknown["status"], unknown["cost_estimate"]), ("paid_in_full", None))
        self.assertIn("Add the day you paid", unknown["text"])

    def test_a_balance_that_outgrows_the_payment_after_the_offer_ends_never_clears(self):
        # At 48% a month costs 4% + 18% GST = 4.72%. Seventeen months at 2% leave far more than 6,257 / 4.72% = 1,32,564.
        result = balance_transfer("481710", card_apr="48", monthly_payment="6257", fee_percent="0", promo_rate="2", promo_months="17")
        self.assertEqual([item["status"] for item in result["options"]], ["never_repaid", "never_repaid"])
        self.assertIsNone(result["better"])

    def test_a_dear_first_month_does_not_mean_the_balance_never_clears(self):
        # First month at 18%: 2,40,750 x 1.5% = 3,611.25 + 650.03 GST, more than the 3,708 paid, so the debt grows to 2,41,303.28.
        # From then 12%, 1.18% a month with GST: n = -ln(1 - 2,41,303.28 x 0.0118 / 3,708) / ln 1.0118 = 124.5, so 1 + 125 months.
        result = balance_transfer("240750", card_apr="12", monthly_payment="3708", fee_percent="0", promo_rate="18", promo_months="1")
        self.assertEqual((result["options"][1]["status"], result["options"][1]["months"]), ("ok", 126))


class PlannerTests(SimpleTestCase):
    def test_a_higher_emi_repays_a_loan_its_own_emi_does_not(self):
        # 1,00,000 at 24%: interest 2,000 a month, the whole EMI. With 5,000 more, 7,000 a month:
        # n = -ln(1 - 1,00,000 x 0.02 / 7,000) / ln 1.02 = 0.33647 / 0.0198026 = 16.99, so 17 months.
        rows = {item["key"]: item for item in strategies([{"name": "Dear", "balance": "100000", "rate": "24", "emi": "2000"}],
                                                         start=date(2027, 1, 1), monthly_extra="5000")["strategies"]}
        self.assertEqual(rows["as_scheduled"]["status"], "never_repaid")
        self.assertEqual((rows["higher_emi"]["status"], rows["higher_emi"].get("months")), ("ok", 17))

    def test_a_debt_that_outgrows_every_budget_is_said_to_never_end(self):
        rows = strategies([{"name": "Dear", "balance": "1000000", "rate": "60", "emi": "1000"}], start=date(2027, 1, 1), monthly_extra="100")
        for item in rows["strategies"]:
            if item["status"] != "unavailable":
                self.assertEqual(item["status"], "never_repaid", item["key"])

    def test_prepaying_counts_the_lenders_charge(self):
        # 1,00,000 at 12%, EMI 40,000. Prepaying 20,000 costs 2% (400) + 18% GST (72) = 472.
        # Then 80,000: interest 800, 408 and 12.08 = 1,220.08; paid in all 1,00,000 + 1,220.08 + 472 = 1,01,692.08.
        # At 0% return, 20,472 kept is 20,472; prepaying frees 21,826.10 - 1,220.08 = 20,606.02 in month 3.
        loan = {"id": 1, "name": "Synthetic", "balance": "100000", "rate": "12", "emi": "40000",
                "terms": {"percent": D("2"), "gst_percent": D("18"), "source": "Synthetic terms."}}
        prepay, keep = scenario("foreclose_or_invest", {"loan": "1", "amount": "20000", "expected_return": "0"},
                                baseline={"liquid_cash": "100000"}, loans=[loan])["options"]
        self.assertEqual((prepay["fees"], prepay["total_interest"], prepay["total_repaid"], prepay["cash_after"], prepay["wealth_at_horizon"]),
                         (D("472.00"), D("1220.08"), D("101692.08"), D("79528.00"), D("20606.02")))
        self.assertEqual((keep["wealth_at_horizon"], keep["cash_after"]), (D("20472.00"), D("100000.00")))


class ScenarioChargeTests(Synthetic):
    def test_the_page_uses_the_same_charge_as_the_foreclosure_planner(self):
        # No lender terms on file: the assumed 4% + 18% GST. 1,00,000 x 4% = 4,000 + 720 = 4,720.
        loan = self.loan()
        data = self.client.get("/api/loans/scenarios/", {"kind": "foreclose_or_invest", "loan": loan.pk, "amount": "100000", "expected_return": "8"}).json()
        self.assertEqual(data["options"][0]["fees"], "4720.00")
        self.assertIn("Assumed 4%", data["options"][0]["notes"][0])


class MonthsLeftTests(SimpleTestCase):
    def test_months_left_are_calendar_months(self):
        # 240 months from January 2010 end in January 2030, 37 months after December 2026; 240 x 30 days would end in September 2029.
        with patch("apps.loans.models.timezone.localdate", return_value=date(2026, 12, 30)):
            self.assertEqual(Loan(start_date=date(2010, 1, 15), tenure_months=240).months_remaining, 37)
            self.assertEqual(Loan(start_date=date(2006, 1, 15), tenure_months=240).months_remaining, 0)
