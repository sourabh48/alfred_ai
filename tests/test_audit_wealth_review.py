"""Findings A to H of the independent review of 2026-12-31. Expected figures are worked out by hand."""
from datetime import date, datetime
from datetime import timezone as utc
from decimal import Decimal as D
from fractions import Fraction
from importlib import import_module
from types import SimpleNamespace

from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from apps.expenses.models import Expense
from apps.expenses.services.financial_intelligence import _build_home_ownership_positions
from apps.investments.models import Investment
from apps.investments.services import research_desk
from apps.investments.services.import_review import confirm_investment_review
from apps.investments.services.research_packet import split_since
from apps.investments.views import _months_growing, _project_position_money
from apps.loans.models import Loan, LoanPaymentHistory
from apps.loans.services.credit_cards import assess
from apps.loans.services.loan_intelligence import loan_intelligence_service
from apps.ml_engine.services import task_bots
from tests.test_audit_wealth_holdings import StatementImportTests


class Synthetic(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("synthetic-review")
        self.client.force_login(self.user)

    def loan(self, **fields):
        return Loan.objects.create(user=self.user, **{
            "loan_type": "home", "lender": "Synthetic Old Bank", "principal": 4000000, "remaining_balance": 3000000, "interest_rate": 8, "emi": 40000,
            "tenure_months": 240, "start_date": date(2018, 1, 1), "home_purchase_price": 5000000, "home_down_payment": 1000000,
            "verified_at": datetime(2026, 1, 1, tzinfo=utc.utc), **fields})

    def closed(self, **fields):
        return self.loan(**{"status": "foreclosed", "closure_reason": "foreclosed", "is_active": False, "remaining_balance": 0,
                            "closed_on": date(2026, 5, 1), **fields})

    def patch(self, loan, **body):
        return self.client.patch(f"/api/loans/{loan.pk}/", body, content_type="application/json")


class HomeQuestionTests(Synthetic):
    def homes(self):
        return sum(item["property_acquisition_cost"] for item in
                   _build_home_ownership_positions(loans=list(Loan.objects.filter(user=self.user)), payment_rows=[])[0])

    def question(self, loan):
        rows = self.client.get("/api/loans/summary/").json()["summary"]["manual_loans"]
        return next(row["home_question"] for row in rows if row["id"] == loan.pk)

    def test_a_loan_typed_by_hand_for_the_same_home_counts_it_once_until_the_owner_answers(self):
        # One home of 50,00,000 refinanced at another bank, which paid out two weeks before the old loan closed: 50,00,000, not 1,00,00,000.
        old = self.closed()
        self.loan(lender="Synthetic New Bank", start_date=date(2026, 4, 17), principal=3000000, home_down_payment=2000000)
        self.assertEqual(self.homes(), 5000000)
        self.assertIn("same home as on your Synthetic New Bank loan", self.question(old)["text"])
        self.assertIn(f"home:{old.pk}", [item["id"] for item in task_bots.reconciliation(self.user, date(2026, 12, 31))])
        self.assertEqual(self.patch(old, home_check="same").status_code, 200)
        self.assertEqual((self.homes(), self.question(old)), (5000000, None))
        self.assertEqual(self.patch(old, closure_reason="foreclosed", home_check="own").status_code, 200)  # two homes after all
        self.assertEqual((self.homes(), self.question(old)), (10000000, None))
        old.refresh_from_db()
        self.assertEqual((old.status, old.is_active, old.closed_on), ("foreclosed", False, date(2026, 5, 1)))

    def test_another_home_loan_from_long_before_raises_no_question(self):
        old = self.closed()
        self.loan(lender="Synthetic Second Home", start_date=date(2020, 1, 1))
        self.assertEqual((self.homes(), self.question(old)), (10000000, None))
        Loan.objects.all().delete()
        self.closed(closed_on=None), self.closed(closed_on=None)  # closing days not recorded: neither leaves the other out
        self.assertEqual(self.homes(), 10000000)

    def test_an_update_never_brings_a_home_back_without_asking(self):
        # Only homes that did not count before the update are asked about: a foreclosed loan's, not a prepaid one's and not one marked as sold.
        old, sold = self.closed(), self.closed(closure_reason="home_sold")
        prepaid = self.closed(status="prepaid", start_date=date(2010, 1, 1), closed_on=date(2017, 1, 1), home_check="")
        import_module("apps.loans.migrations.0021_loan_home_check").ask_about_closed_homes(django_apps, SimpleNamespace(connection=connection))
        self.assertEqual([Loan.objects.get(pk=loan.pk).home_check for loan in (old, sold, prepaid)], ["ask", "", ""])
        Loan.objects.filter(pk=prepaid.pk).delete()
        moved_to = self.loan(lender="Synthetic New Bank", start_date=date(2026, 5, 1))  # the home moved with the loan and counts there
        Loan.objects.filter(pk=old.pk).update(consolidated_into=moved_to)
        self.assertEqual((self.homes(), self.question(old)), (5000000, None))
        Loan.objects.filter(pk=old.pk).update(consolidated_into=None)
        moved_to.delete()
        self.assertEqual(self.homes(), 0)
        self.assertIn("Do you still own the home?", self.question(old)["text"])
        self.assertEqual(self.patch(old, closure_reason="foreclosed").status_code, 200)
        self.assertEqual((self.homes(), self.question(old)), (5000000, None))


class ReimportedPaymentTests(Synthetic):
    def test_each_of_two_equal_emis_goes_back_to_its_own_loan(self):
        # Both loans take 5,000 on 5 March and both records lost their statement. The debit of the second loan comes first and fits only by its
        # lender's name: 15 for the name, 30 for the amount and 10 for the word EMI, 55 in all.
        terms = dict(loan_type="personal", emi=5000, home_purchase_price=0, home_down_payment=0, start_date=date(2025, 1, 1))
        first = self.loan(lender="Alpha", loan_account_number="ALPHA-778899", **terms)
        second = self.loan(lender="Bravo", **terms)
        for loan in (first, second):
            LoanPaymentHistory.objects.create(loan=loan, payment_date=date(2026, 3, 5), amount=5000, match_status="matched", loan_effect_applied=True)
        debits = [Expense.objects.create(user=self.user, amount=5000, transaction_date=date(2026, 3, 5), direction="debit", classification="loan",
                                         category="loan", description=text, raw_description=text) for text in ("BRAVO EMI", "ALPHA EMI ALPHA-778899")]
        loan_intelligence_service.detect_loan_payments(self.user)
        self.assertEqual(sorted(LoanPaymentHistory.objects.values_list("loan_id", "expense_reference_id")),
                         [(first.pk, debits[1].pk), (second.pk, debits[0].pk)])
        self.assertEqual([loan.remaining_balance for loan in Loan.objects.order_by("id")], [D("3000000.00")] * 2)

    def test_a_loan_that_hardly_fits_never_takes_the_record(self):
        # Only the amount fits: 30 for it and 10 for the word EMI, 40 in all, under the 45 a match needs.
        loan = self.loan(loan_type="personal", lender="Alpha", emi=5000, home_purchase_price=0, home_down_payment=0)
        LoanPaymentHistory.objects.create(loan=loan, payment_date=date(2026, 3, 5), amount=5000, match_status="matched")
        text = "CHARLIE EMI"
        Expense.objects.create(user=self.user, amount=5000, transaction_date=date(2026, 3, 5), direction="debit", classification="loan",
                               category="loan", description=text, raw_description=text)
        loan_intelligence_service.detect_loan_payments(self.user)
        self.assertIsNone(LoanPaymentHistory.objects.get().expense_reference)


class LoanStatusTests(Synthetic):
    def test_only_an_ended_loan_needs_its_closing_letter(self):
        for status, code in (("foreclosed", 400), ("closed", 400), ("prepaid", 400), ("defaulted", 200)):
            with self.subTest(status=status):
                self.assertEqual(self.patch(self.loan(), status=status).status_code, code)
        self.assertEqual(self.patch(self.loan(), status="defaulted", is_active=False).status_code, 200)


class CardFeeTests(SimpleTestCase):
    def assess(self, **fields):
        return assess(SimpleNamespace(**{**dict(statement_balance=D("50000"), minimum_due=D("2500"), amount_paid=D("50000"), due_date=date(2026, 12, 5),
            apr=D("42"), late_fee=D("1000"), interest_free_days=50, unbilled_spend=None, paid_on=date(2026, 12, 20)), **fields}), today=date(2026, 12, 31))

    def test_one_late_day_does_not_prove_a_late_fee_when_more_than_the_minimum_was_paid(self):
        # The 2,500 may have been paid on 3 December and the rest on the 20th. Interest is certain: 50,000 x 42% / 12 = 1,750, and 315 GST.
        full = self.assess()
        self.assertEqual((full["late_fee_unknown"], full["late_fee"], full["cost_estimate"]), (True, None, D("2065.00")))
        part = self.assess(amount_paid=D("20000"))
        self.assertEqual((part["status"], part["late_fee"], part["cost_estimate"]), ("revolving", None, D("2065.00")))
        self.assertIn("late fee is not known", part["text"])
        only_the_minimum = self.assess(amount_paid=D("2500"))  # it was the minimum that came late: 2,065 + 1,000 + 180
        self.assertEqual((only_the_minimum["late_fee_unknown"], only_the_minimum["cost_estimate"]), (False, D("3245.00")))


class LockInTests(TestCase):
    def test_a_lock_in_that_opens_does_not_stop_the_growth(self):
        # 1,00,000 at 12% for a year is 1,12,000, although the lock-in opens after six months. A deposit that ends then stops at 1,00,000 x 1.12^0.5 = 1,05,830.05.
        user = get_user_model().objects.create_user("synthetic-lock-in")
        for kind, expected in (("ppf", "112000.00"), ("mutual_fund", "112000.00"), ("fixed_deposit", "105830.05"), ("debt", "105830.05")):
            holding = Investment(user=user, asset_type=kind, current_value=100000, annual_return_rate=12, matures_on=date(2027, 6, 30))
            grown = _project_position_money(current_value=100000, monthly_sip=0, annual_return_rate=12, months=_months_growing(holding, 12, date(2026, 12, 30)))
            self.assertEqual(grown.quantize(D("0.01")), D(expected), kind)


class SplitTests(SimpleTestCase):
    def split(self, then, now, source="Yahoo Finance"):
        return split_since({"close": [now], "timestamp": [1764547200], "source": "Yahoo Finance"}, date(2025, 12, 1), then, source)  # 1 December 2025

    def test_only_a_usual_split_seen_by_one_source_is_a_split(self):
        for then, now, expected in (("100", "20", 5), ("100", "20.2", 5), ("150", "100", Fraction(3, 2)), ("2", "100", Fraction(1, 50)), ("101", "100", 1)):
            self.assertEqual(self.split(then, now), expected, (then, now))
        self.assertIsNone(self.split("110", "100"))  # 10% apart: a correction or something else, never "11 for 10"
        self.assertIsNone(self.split("100", "20", "Alpha Vantage"))
        self.assertIsNone(self.split("100", "20", None))
        self.assertEqual(self.split("100", "100", "Alpha Vantage"), 1)


class LoanFigureTests(TestCase):
    def test_completion_is_principal_repaid_and_an_unknown_balance_is_estimated_everywhere(self):
        user = get_user_model().objects.create_user("synthetic-loan-figures")
        loan = Loan.objects.create(user=user, loan_type="personal", lender="Synthetic Bank", principal=1000000, remaining_balance=640000, interest_rate=12,
                                   emi=22244, tenure_months=60, start_date=timezone.localdate(), total_paid=533856, verified_at=timezone.now())
        # 10,00,000 - 6,40,000 = 3,60,000 repaid: 36%. The 5,33,856 paid so far is 53% only because interest is in it.
        self.assertEqual(loan_intelligence_service.calculate_loan_metrics(user)["completion_percentage"], 36.0)
        Loan.objects.filter(pk=loan.pk).update(remaining_balance=None)
        self.client.force_login(user)
        data = self.client.get("/api/loans/networth/").json()
        self.assertEqual((data["loan_breakdown"], data["liabilities"]["total"]), ({"Personal Loan": 1000000}, 1000000))  # started today: nothing repaid yet


class NextRunTests(SimpleTestCase):
    def test_after_midnight_in_india_the_next_check_is_that_evening(self):
        # 20:00 UTC on 30 December is 01:30 on the 31st in India; the job runs at 13:00 UTC, 18:30 there.
        with timezone.override("Asia/Kolkata"):
            self.assertEqual(research_desk.next_run({"enabled": True}, None, datetime(2026, 12, 30, 20, 0, tzinfo=utc.utc)), "2026-12-31T18:30:00+05:30")
        with timezone.override("Pacific/Auckland"):  # 02:00 there, so at 01:00 on the 31st it is an hour away
            self.assertEqual(research_desk.next_run({"enabled": True}, None, datetime(2026, 12, 30, 12, 0, tzinfo=utc.utc)), "2026-12-31T02:00:00+13:00")


class StatementAgeTests(StatementImportTests):
    def test_units_from_an_older_file_never_replace_newer_ones(self):
        mine = self.held(asset_name="Synthetic Focused Fund - Direct Plan - Growth", institution="Synthetic Mutual Fund", account_number="12345678/90",
                         nav=D("100"), nav_date=date(2026, 12, 30))
        document = self.statement({"units": "1050"})  # the file of 30 November; no date is recorded for the units held
        preview = self.choose(document, action="update")
        self.assertTrue(preview["rows"][0]["undated"])
        self.assertContains(self.client.get(f"/investments/import-uploads/{document.pk}/review/"), "data-undated")
        confirm_investment_review(document, token=preview["token"])
        mine.refresh_from_db()
        self.assertEqual((mine.units, mine.value_date, mine.current_value), (D("1050"), date(2026, 11, 30), D("105000")))
        self.client.patch(f"/api/investments/{mine.pk}/", {"monthly_sip": 500}, content_type="application/json")  # says nothing about the units
        row = self.choose(self.statement({"units": "1000", "value_date": "2026-10-31"}), action="update")["rows"][0]
        self.assertIn("older than the figures you already have, which are from 2026-11-30", row["errors"]["value_date"])
        row = self.choose(self.statement({"units": "1100", "value_date": "2026-12-15"}), action="update")["rows"][0]
        self.assertEqual((row["errors"], row["undated"]), ({}, False))


for name in [name for name in dir(StatementImportTests) if name.startswith("test_")]:  # only its helpers are wanted here
    setattr(StatementAgeTests, name, None)
del StatementImportTests
