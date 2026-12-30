"""LOAN-01 to LOAN-06 (audit 2026-12-30): a loan's balance and home stay right when records change over time.
Every expected figure is worked out by hand, not taken from ALFRED's own functions."""
from datetime import date, datetime, timedelta
from datetime import timezone as utc
from decimal import Decimal as D
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.expenses.models import Expense
from apps.expenses.services.financial_intelligence import _build_home_ownership_positions
from apps.loans.models import Loan, LoanClosureDocument, LoanForeclosureSnapshot, LoanPaymentHistory
from apps.loans.services.loan_foreclosure_service import loan_foreclosure_service
from apps.loans.services.loan_intelligence import loan_intelligence_service
from apps.loans.services.payment_review import review_loan_payment_match


class Synthetic(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("synthetic-posting")
        self.client.force_login(self.user)

    def loan(self, **fields):
        return Loan.objects.create(user=self.user, **{
            "loan_type": "personal", "lender": "Synthetic Fincorp", "loan_account_number": "SYNTH-778899", "principal": 500000,
            "remaining_balance": 500000, "interest_rate": 12, "emi": 20000, "tenure_months": 60, "start_date": date(2026, 1, 1),
            "verified_at": datetime(2026, 1, 1, tzinfo=utc.utc), **fields})

    def debit(self, on, amount=20000, text="SYNTHETIC FINCORP EMI SYNTH-778899"):
        return Expense.objects.create(user=self.user, amount=amount, transaction_date=on, direction="debit", classification="loan",
                                      category="loan", description=text, raw_description=text, merchant="Synthetic Fincorp",
                                      company_name="Synthetic Fincorp")

    def detect(self):
        return loan_intelligence_service.detect_loan_payments(self.user)


class PaymentOrderTests(Synthetic):
    # 12% a year is 1% a month. 5,00,000: interest 5,000, principal 15,000, left 4,85,000; then 4,850 and 15,150, left 4,69,850;
    # then 4,698.50 and 15,301.50, left 4,54,548.50.
    def reviewed(self, days):
        """EMIs that wait for the owner, as a low-confidence match does."""
        loan = self.loan()
        with patch.object(loan_intelligence_service, "match_expense_to_loan", return_value={"loan": loan, "confidence": 50.0, "reason": "synthetic"}):
            for on in days:
                self.debit(on)
            self.detect()
        payments = {p.payment_date: p for p in LoanPaymentHistory.objects.all()}
        self.assertEqual({p.match_status for p in payments.values()}, {"review"})
        return loan, payments

    def decide(self, payment, decision="accept"):
        return review_loan_payment_match(user=self.user, payment_id=payment.pk, decision=decision)

    def figures(self, loan):
        loan.refresh_from_db()
        return loan.remaining_balance, loan.total_paid, loan.last_payment_date

    def test_three_reviewed_emis_each_lower_the_balance_in_any_order_of_accepting(self):
        days = [date(2026, 2, 5), date(2026, 3, 5), date(2026, 4, 5)]
        for order in ([0, 1, 2], [2, 0, 1]):
            with self.subTest(order=order):
                Loan.objects.all().delete()
                Expense.objects.all().delete()
                loan, payments = self.reviewed(days)
                for index in order:
                    self.decide(payments[days[index]])
                self.assertEqual(self.figures(loan), (D("454548.50"), D("60000.00"), days[2]))
                rows = [LoanPaymentHistory.objects.get(pk=payments[day].pk) for day in days]
                self.assertEqual([(r.interest_paid, r.principal_paid, r.remaining_balance) for r in rows],
                                 [(D("5000.00"), D("15000.00"), D("485000.00")), (D("4850.00"), D("15150.00"), D("469850.00")),
                                  (D("4698.50"), D("15301.50"), D("454548.50"))])

    def test_rejecting_a_payment_that_was_never_applied_leaves_the_others(self):
        days = [date(2026, 2, 5), date(2026, 3, 5)]
        loan, payments = self.reviewed(days)
        self.decide(payments[days[1]])
        self.decide(payments[days[0]], "reject")
        self.assertEqual(self.figures(loan), (D("485000.00"), D("20000.00"), days[1]))

    def test_an_older_statement_found_later_is_placed_in_date_order(self):
        loan = self.loan()
        self.debit(date(2026, 3, 5))
        self.detect()
        self.debit(date(2026, 2, 5))
        self.detect()
        self.assertEqual(self.figures(loan), (D("469850.00"), D("40000.00"), date(2026, 3, 5)))

    def posted(self, loan, on, principal, left, **fields):
        """A payment as an earlier ALFRED stored it."""
        return LoanPaymentHistory.objects.create(loan=loan, payment_date=on, amount=20000, principal_component=principal, principal_paid=principal,
                                                 interest_component=20000 - principal, interest_paid=20000 - principal, remaining_balance=left,
                                                 **{"is_auto_detected": True, "match_status": "matched", "loan_effect_applied": True, **fields})

    def test_payments_an_earlier_version_posted_out_of_order_come_right_with_the_next_one(self):
        loan = self.loan(remaining_balance=469850, total_paid=40000, last_payment_date=date(2026, 2, 5))
        self.posted(loan, date(2026, 3, 5), 15000, 485000)
        self.posted(loan, date(2026, 2, 5), 15150, 469850)
        self.debit(date(2026, 4, 5))
        self.detect()
        self.assertEqual(self.figures(loan), (D("454548.50"), D("60000.00"), date(2026, 4, 5)))

    def test_a_payment_already_taken_off_is_not_taken_off_again_when_accepted(self):
        for decision, left, paid in (("accept", "469850.00", "40000.00"), ("reject", "485000.00", "20000.00")):
            with self.subTest(decision=decision):
                Loan.objects.all().delete()
                loan = self.loan(remaining_balance=469850, total_paid=40000, last_payment_date=date(2026, 3, 5))
                early = self.posted(loan, date(2026, 2, 5), 15000, 485000, match_status="review")
                self.posted(loan, date(2026, 3, 5), 15150, 469850)
                self.decide(early, decision)
                self.assertEqual(self.figures(loan)[:2], (D(left), D(paid)))

    def test_a_payment_taken_off_but_still_in_review_stays_taken_off(self):
        loan = self.loan(remaining_balance=469850, total_paid=20000, last_payment_date=date(2026, 3, 5))
        self.posted(loan, date(2026, 2, 5), 15000, 485000)
        self.posted(loan, date(2026, 3, 5), 15150, 469850, match_status="review")
        self.debit(date(2026, 4, 5))
        self.detect()
        self.assertEqual(self.figures(loan)[0], D("454548.50"))

    def test_an_earlier_payment_without_a_stored_balance_still_counts(self):
        # 5,05,000 less 5,000 principal, then 15,000: 4,85,000 left. The next EMI: interest 4,850, principal 15,150.
        loan = self.loan(remaining_balance=485000)
        self.posted(loan, date(2026, 2, 5), 5000, None, is_auto_detected=False)
        self.posted(loan, date(2026, 3, 5), 15000, 485000)
        self.debit(date(2026, 4, 5))
        self.detect()
        self.assertEqual(self.figures(loan)[0], D("469850.00"))

    def test_accepting_an_old_payment_never_reopens_a_loan_joined_into_another(self):
        days = [date(2026, 2, 5)]
        loan, payments = self.reviewed(days)
        new = self.loan(lender="Synthetic Bank")
        Loan.objects.filter(pk=loan.pk).update(status="prepaid", is_active=False, consolidated_into=new, closed_on=date(2026, 5, 1))
        self.decide(payments[days[0]])
        loan.refresh_from_db()
        self.assertEqual((loan.status, loan.is_active), ("prepaid", False))

    def test_the_last_payment_never_takes_the_balance_below_zero(self):
        loan = self.loan(remaining_balance=10000)
        self.debit(date(2026, 2, 5))
        self.detect()
        payment = LoanPaymentHistory.objects.get()
        self.assertEqual(self.figures(loan)[0], D("0.00"))
        self.assertEqual((payment.interest_paid, payment.principal_paid), (D("100.00"), D("10000.00")))


class ReimportTests(Synthetic):
    def test_a_statement_deleted_and_imported_again_posts_each_emi_once(self):
        loan = self.loan()
        first = self.debit(date(2026, 2, 5))
        self.detect()
        before = Loan.objects.values().get()
        first.delete()
        again = self.debit(date(2026, 2, 5))
        result = self.detect()
        self.assertEqual((result["new_payments"], result["balances_changed"]), (0, 0))
        payment = LoanPaymentHistory.objects.get()
        self.assertEqual((payment.expense_reference, payment.loan), (again, loan))
        after = Loan.objects.values().get()
        self.assertEqual((after["remaining_balance"], after["total_paid"]), (before["remaining_balance"], before["total_paid"]))
        self.assertEqual((after["remaining_balance"], after["total_paid"]), (D("485000.00"), D("20000.00")))

    def test_two_equal_payments_on_one_day_both_come_back(self):
        self.loan()
        for _ in range(2):
            self.debit(date(2026, 2, 5))
        self.detect()
        Expense.objects.all().delete()
        for _ in range(3):  # the new file holds one more
            self.debit(date(2026, 2, 5))
        self.assertEqual(self.detect()["new_payments"], 1)
        self.assertEqual(LoanPaymentHistory.objects.filter(expense_reference__isnull=False).count(), 3)

    def test_a_first_import_never_takes_another_loan_s_payment(self):
        first = self.loan()
        self.debit(date(2026, 2, 5))
        self.detect()
        Expense.objects.all().delete()
        second = self.loan(lender="Other Housing", loan_account_number="OTHER-112233")
        Expense.objects.create(user=self.user, amount=20000, transaction_date=date(2026, 2, 5), direction="debit", classification="loan", category="loan",
                               description="OTHER HOUSING EMI OTHER-112233", raw_description="OTHER HOUSING EMI OTHER-112233",
                               merchant="Other Housing", company_name="Other Housing")
        self.assertEqual(self.detect()["new_payments"], 1)
        second.refresh_from_db()
        self.assertEqual(second.remaining_balance, D("485000.00"))
        self.assertIsNone(LoanPaymentHistory.objects.get(loan=first).expense_reference)

    def test_a_loan_joined_into_another_at_the_same_lender_keeps_its_payment(self):
        old = self.loan()
        self.debit(date(2026, 2, 5))
        self.detect()
        new = self.loan(loan_account_number="", principal=900000, remaining_balance=900000, verified_at=None)
        Loan.objects.filter(pk=old.pk).update(status="prepaid", is_active=False, consolidated_into=new, closure_reason="consolidated")
        Expense.objects.all().delete()
        again = self.debit(date(2026, 2, 5))
        self.assertEqual(self.detect()["new_payments"], 0)
        self.assertEqual(LoanPaymentHistory.objects.get().expense_reference, again)
        new.refresh_from_db()
        self.assertEqual(new.remaining_balance, D("900000.00"))

    def test_a_rejected_match_stays_rejected_and_another_person_s_payment_is_never_taken(self):
        loan = self.loan()
        self.debit(date(2026, 2, 5))
        with patch.object(loan_intelligence_service, "match_expense_to_loan", return_value={"loan": loan, "confidence": 50.0, "reason": "synthetic"}):
            self.detect()
        review_loan_payment_match(user=self.user, payment_id=LoanPaymentHistory.objects.get().pk, decision="reject")
        Expense.objects.all().delete()
        self.debit(date(2026, 2, 5))
        self.assertEqual(self.detect()["new_payments"], 0)
        self.assertEqual(LoanPaymentHistory.objects.get().match_status, "rejected")
        other = get_user_model().objects.create_user("synthetic-posting-other")
        Expense.objects.all().delete()
        Expense.objects.create(user=other, amount=20000, transaction_date=date(2026, 2, 5), direction="debit", classification="loan", merchant="Synthetic Fincorp")
        loan_intelligence_service.detect_loan_payments(other)
        self.assertIsNone(LoanPaymentHistory.objects.get().expense_reference)

    def test_a_failure_halfway_changes_nothing(self):
        self.loan()
        self.debit(date(2026, 2, 5))
        self.debit(date(2026, 3, 5))
        real, calls = loan_intelligence_service._create_payment_record, []

        def breaks_on_the_second(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError("synthetic power cut")
            return real(*args, **kwargs)
        with patch.object(loan_intelligence_service, "_create_payment_record", side_effect=breaks_on_the_second), self.assertRaises(RuntimeError):
            self.detect()
        self.assertEqual((LoanPaymentHistory.objects.count(), Loan.objects.get().remaining_balance), (0, D("500000.00")))


class ClosingLetterTests(Synthetic):
    def letter(self, loan, status):
        document = LoanClosureDocument.objects.create(loan=loan, uploaded_file="synthetic.pdf", file_name="synthetic.pdf", verification_status=status,
                                                      closure_amount=450000, closure_date=date(2026, 3, 1))
        return LoanForeclosureSnapshot.objects.create(loan=loan, closure_document=document, total_amount_payable=450000,
                                                      effective_closure_date=date(2026, 3, 1))

    def reconcile(self):
        loan_foreclosure_service.reconcile_pending_foreclosures(user=self.user)
        loan = Loan.objects.get()
        return loan.status, loan.remaining_balance

    def test_only_a_verified_letter_closes_a_loan(self):
        for status in ("rejected", "pending"):
            with self.subTest(status=status):
                Loan.objects.all().delete()
                Expense.objects.all().delete()
                loan = self.loan(status="foreclosure_pending", is_active=False)
                snapshot = self.letter(loan, status)
                self.debit(date(2026, 3, 1), 450000, "SYNTHETIC FINCORP FORECLOSURE SYNTH-778899")
                self.assertEqual(self.reconcile(), ("foreclosure_pending", D("500000.00")))
                self.assertFalse(loan_foreclosure_service.reconcile_snapshot(snapshot))
        LoanClosureDocument.objects.update(verification_status="verified")
        self.assertEqual(self.reconcile(), ("foreclosed", D("0.00")))

    def test_a_second_letter_never_reopens_a_closed_loan(self):
        loan = self.loan(status="closed", is_active=False, remaining_balance=0, closed_on=date(2026, 2, 1))
        self.assertFalse(loan_foreclosure_service.reconcile_snapshot(self.letter(loan, "verified")))
        loan.refresh_from_db()
        self.assertEqual((loan.status, loan.closed_on), ("closed", date(2026, 2, 1)))


class HomeAssetTests(Synthetic):
    def home(self, **fields):  # price 60,00,000 with 20,00,000 paid down; 38,00,000 still owed
        return self.loan(loan_type="home", principal=4000000, remaining_balance=3800000, emi=40000, home_purchase_price=6000000,
                         home_down_payment=2000000, **fields)

    def net(self):
        loans = list(Loan.objects.filter(user=self.user))
        homes = sum(p["property_acquisition_cost"] for p in _build_home_ownership_positions(loans=loans, payment_rows=[])[0])
        return homes, homes - sum(float(loan.remaining_balance) for loan in loans if loan.status == "active")

    def consolidate(self, *loans, **body):
        return self.client.post("/api/loans/consolidate/", {
            "loan_ids": [loan.pk for loan in loans], "lender": "Synthetic Bank", "loan_type": "home", "interest_rate": 8, "emi": 45000,
            "tenure_months": 180, "start_date": "2026-05-01", **body}, content_type="application/json")

    def test_paying_a_home_loan_off_early_keeps_the_home(self):
        loan = self.home()
        self.assertEqual(self.net(), (6000000.0, 2200000.0))
        Loan.objects.filter(pk=loan.pk).update(status="foreclosed", closure_reason="foreclosed", is_active=False, remaining_balance=0)
        self.assertEqual(self.net(), (6000000.0, 6000000.0))

    def test_a_sold_home_leaves_net_worth_when_the_owner_says_so(self):
        loan = self.home()
        LoanClosureDocument.objects.create(loan=loan, uploaded_file="synthetic.pdf", file_name="synthetic.pdf", verification_status="verified")
        Loan.objects.filter(pk=loan.pk).update(status="foreclosed", closure_reason="foreclosed", is_active=False, remaining_balance=0, closed_on=date(2026, 5, 1))
        for reason, homes in (("home_sold", 0), ("foreclosed", 6000000.0)):
            response = self.client.patch(f"/api/loans/{loan.pk}/", {"closure_reason": reason}, content_type="application/json")
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(self.net()[0], homes)
        loan.refresh_from_db()
        self.assertEqual((loan.status, loan.is_active, loan.remaining_balance), ("foreclosed", False, D("0.00")))

    def test_a_home_passed_on_through_another_loan_counts_once(self):
        last = self.home(lender="Last Bank")
        middle = self.loan(status="foreclosed", is_active=False, remaining_balance=0, consolidated_into=last)
        first = self.home(status="prepaid", is_active=False, consolidated_into=middle, closure_reason="consolidated", closed_on=date(2026, 5, 1))
        self.assertEqual(self.net()[0], 6000000.0)
        Loan.objects.filter(pk=last.pk).update(transferred_balance=3800000, top_up_amount=0, home_purchase_price=0, home_down_payment=0)
        self.assertEqual(self.net()[0], 6000000.0)  # the last loan has no price recorded, so the first one's still counts
        response = self.client.patch(f"/api/loans/{first.pk}/", {"closure_reason": "home_sold"}, content_type="application/json")
        self.assertEqual((response.status_code, self.net()[0]), (200, 0))  # joined, so it never had a closing letter
        self.assertEqual(self.client.patch(f"/api/loans/{first.pk}/", {"closure_reason": "x", "closed_on": "2026-05-02"},
                                           content_type="application/json").status_code, 400)

    def test_consolidating_a_home_loan_keeps_one_home_at_its_price(self):
        home, personal = self.home(), self.loan(remaining_balance=300000)
        self.assertEqual(self.net(), (6000000.0, 1900000.0))
        response = self.consolidate(home, personal)
        self.assertEqual(response.status_code, 201, response.content)
        merged = Loan.objects.get(lender="Synthetic Bank")
        self.assertEqual((merged.principal, merged.home_purchase_price), (D("4100000.00"), D("6000000.00")))
        self.assertEqual(self.net(), (6000000.0, 1900000.0))

    def test_consolidating_a_home_loan_into_another_type_keeps_the_home(self):
        self.assertEqual(self.consolidate(self.home(), self.loan(remaining_balance=300000), loan_type="other").status_code, 201)
        self.assertEqual(self.net(), (6000000.0, 1900000.0))

    def test_bad_terms_are_refused_and_change_nothing(self):
        loans = self.home(), self.loan(remaining_balance=300000)
        for bad in ({"interest_rate": "abc"}, {"interest_rate": -5}, {"interest_rate": "nan"}, {"interest_rate": 101}, {"tenure_months": "abc"},
                    {"tenure_months": 0}, {"tenure_months": 10 ** 9}, {"loan_type": "castle"}, {"loan_ids": ["x", "y"]}, {"loan_ids": "12"},
                    {"start_date": 5}, {"lender": 7}):
            with self.subTest(bad=bad):
                self.assertEqual(self.consolidate(*loans, **bad).status_code, 400)
        self.assertEqual((Loan.objects.count(), Loan.objects.filter(is_active=True).count()), (2, 2))

    def test_a_failure_halfway_or_a_loan_closed_meanwhile_changes_nothing(self):
        home, personal = self.home(), self.loan(remaining_balance=300000)
        terms = dict(user=self.user, consolidated_loan_type="home", lender="Synthetic Bank", loan_account_number="", principal=4100000,
                     interest_rate=8, emi=45000, tenure_months=180, start_date=date(2026, 5, 1))
        real, saves = Loan.save, []

        def breaks_on_the_third(loan, *args, **kwargs):
            saves.append(1)
            if len(saves) == 3:
                raise RuntimeError("synthetic power cut")
            return real(loan, *args, **kwargs)
        with patch.object(Loan, "save", breaks_on_the_third), self.assertRaises(RuntimeError):
            loan_intelligence_service.consolidate_loans(source_loans=[home, personal], **terms)
        self.assertEqual(Loan.objects.filter(is_active=True).count(), 2)
        stale = [Loan.objects.get(pk=home.pk), Loan.objects.get(pk=personal.pk)]
        Loan.objects.filter(pk=home.pk).update(is_active=False, status="closed")  # another request won
        with self.assertRaises(ValueError):
            loan_intelligence_service.consolidate_loans(source_loans=stale, **terms)
        self.assertEqual(Loan.objects.count(), 2)
