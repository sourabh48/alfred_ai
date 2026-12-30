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
