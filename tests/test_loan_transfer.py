"""Owner 2026-12-23: a home loan foreclosed by a new bank and moved there with a top-up."""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.expenses.models import Expense
from apps.expenses.services.financial_intelligence import _build_home_ownership_positions
from apps.loans.models import Loan
from apps.loans.services.loan_intelligence import loan_intelligence_service
from apps.ml_engine.services.task_bots import bills_due


class LoanTransferTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("synthetic-transfer")
        self.client.force_login(self.user)
        self.old = self.loan(lender="Synthetic Housing Finance", principal=600000, remaining_balance=400000, emi=20000, start_date=date(2025, 4, 2),
                             last_payment_date=date(2026, 3, 2), verification_status="needs_review", verification_source="legacy_inference")
        self.new = self.loan(lender="Synthetic Bank", principal=1650000, remaining_balance=1573236, emi=19457, start_date=date(2026, 3, 9))

    def loan(self, **fields):
        return Loan.objects.create(user=fields.pop("user", self.user), **{"loan_type": "home", "interest_rate": 7.6, "tenure_months": 120, **fields})

    def move(self, **body):
        return self.client.post(f"/api/loans/{self.old.pk}/move/", {"new_loan_id": self.new.pk, "paid_to_old": "1200000", "other_costs": "10000",
                                                                    "moved_on": "2026-03-12", **body}, content_type="application/json")

    def test_the_old_loan_closes_and_the_new_one_records_the_top_up(self):
        self.assertEqual(bills_due(self.user, date(2026, 3, 30)), [])  # a loan still waiting for review is no bill (audit F8)
        Loan.objects.filter(pk=self.old.pk).update(verification_status="confirmed")
        self.assertEqual(len(bills_due(self.user, date(2026, 3, 30))), 1)
        response = self.move()
        self.assertEqual(response.status_code, 200, response.content)
        self.old.refresh_from_db(); self.new.refresh_from_db()
        self.assertEqual((self.old.status, self.old.closure_reason, self.old.closed_on, self.old.is_active, self.old.remaining_balance, self.old.consolidated_into),
                         ("foreclosed", "balance_transfer", date(2026, 3, 12), False, Decimal("0.00"), self.new))
        self.assertIn("Balance ALFRED had before: 400000.00", self.old.notes)
        self.assertEqual((self.new.transferred_balance, self.new.top_up_amount, self.new.remaining_balance),
                         (Decimal("1200000.00"), Decimal("440000.00"), Decimal("1573236.00")))
        self.assertEqual(bills_due(self.user, date(2026, 3, 30)), [])
        self.assertEqual(self.move().status_code, 400)  # pressed twice

    def test_the_loan_amount_never_becomes_the_price_of_the_home(self):
        self.move()
        self.new.refresh_from_db()
        self.assertEqual((self.new.resolved_home_purchase_price, self.new.resolved_home_property_acquisition_cost), (0.0, 0.0))
        self.assertEqual(self.positions(), [])

    def positions(self):
        return _build_home_ownership_positions(loans=list(Loan.objects.filter(user=self.user)), payment_rows=[])[0]

    def test_a_recorded_price_gives_ownership_as_cost_minus_what_is_owed(self):
        self.assertEqual(self.move(home_purchase_price="3000000").status_code, 200)
        position, = self.positions()
        self.assertEqual((position["purchase_price"], position["equity_built"]), (3000000.0, 1426764.0))
        # The price may be below the loan plus top-up, and editing never derives a down payment from the loan.
        body = {"loan_type": "home", "home_purchase_price": 1500000, "home_down_payment": 250000}
        self.assertEqual(self.client.patch(f"/api/loans/{self.new.pk}/", body, content_type="application/json").status_code, 200)
        self.new.refresh_from_db()
        self.assertEqual((self.new.home_purchase_price, self.new.resolved_home_down_payment), (Decimal("1500000.00"), 250000.0))
        self.assertEqual(self.client.patch(f"/api/loans/{self.new.pk}/", {"principal": 1500000}, content_type="application/json").status_code, 400)

    def test_a_confirmed_old_loan_carries_its_price_and_down_payment(self):
        Loan.objects.filter(pk=self.old.pk).update(verification_status="confirmed", principal=1300000, home_purchase_price=2000000, home_other_upfront_payments=50000)
        self.move()
        self.new.refresh_from_db()
        self.assertEqual((self.new.home_purchase_price, self.new.home_down_payment, self.new.home_other_upfront_payments),
                         (Decimal("2000000.00"), Decimal("700000.00"), Decimal("50000.00")))

    def test_wrong_input_changes_nothing(self):
        other = get_user_model().objects.create_user("synthetic-other")
        theirs = self.loan(user=other, principal=1650000, remaining_balance=1500000, emi=1, start_date=date(2026, 3, 9))
        unconfirmed = self.loan(principal=1650000, remaining_balance=1500000, emi=1, start_date=date(2026, 3, 9), verification_status="estimated")
        dollars = self.loan(principal=1650000, remaining_balance=1500000, emi=1, start_date=date(2026, 3, 9), currency="USD")
        for body in ({"new_loan_id": theirs.pk}, {"new_loan_id": self.old.pk}, {"new_loan_id": unconfirmed.pk}, {"new_loan_id": dollars.pk}, {"new_loan_id": "x"},
                     {"paid_to_old": "1645000"}, {"paid_to_old": "0"}, {"paid_to_old": "abc"}, {"paid_to_old": None}, {"other_costs": "-1"},
                     {"moved_on": "2025-01-01"}, {"moved_on": "2099-01-01"}, {"moved_on": ""}, {"home_purchase_price": "-5"}):
            with self.subTest(body=body):
                self.assertEqual(self.move(**body).status_code, 400)
        self.client.force_login(other)
        self.assertEqual(self.move(new_loan_id=theirs.pk).status_code, 400)
        self.old.refresh_from_db(); self.new.refresh_from_db()
        self.assertEqual((self.old.status, self.old.remaining_balance, self.new.transferred_balance), ("active", Decimal("400000.00"), None))

    def test_a_top_up_filed_as_income_is_pointed_out_and_not_changed(self):
        credit = Expense.objects.create(user=self.user, amount=435000, direction="credit", category="income", merchant="Synthetic Bank",
                                        transaction_date=date(2026, 3, 14))
        self.assertIn("14 Mar 2026 looks like your top-up", self.move().json()["message"])
        credit.refresh_from_db()
        self.assertEqual(credit.category, "income")

    def test_an_older_statement_does_not_bring_the_moved_loan_back(self):
        self.move()
        for month in (1, 2):
            Expense.objects.create(user=self.user, amount=20000, direction="debit", classification="loan", category="loan", merchant=self.old.lender,
                                   company_name=self.old.lender, transaction_date=date(2026, month, 2))
        loan_intelligence_service.detect_loan_payments(self.user)
        self.assertEqual(Loan.objects.filter(user=self.user, lender=self.old.lender, is_active=True).count(), 0)
