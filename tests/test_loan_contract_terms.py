"""FIN2-002: loan contract terms are recorded with their source, never guessed, and used by the foreclosure planner."""
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.db import connection, connections
from django.db.migrations.executor import MigrationExecutor
from django.test import SimpleTestCase, TestCase, TransactionTestCase

from apps.loans.models import Loan
from apps.loans.services.foreclosure_planner import fee_terms, plan
from scripts.rehearse_money_migrations import copy_database, read_database, table_digest

LOAN = dict(loan_type="personal", lender="Synthetic Bank", principal="250000", interest_rate=14, emi="6000", tenure_months=48,
            remaining_balance="200000", start_date="2026-01-01")


class LockInFixtureTests(SimpleTestCase):
    def test_closing_inside_the_lock_in_is_flagged_and_never_recommended(self):
        loan = {"name": "Personal", "balance": "200000", "rate": "14", "emi": "6000"}
        free = plan(loan, start=date(2027, 1, 1), savings=["20000"], terms=fee_terms(entered_percent="1"))
        locked = plan(loan, start=date(2027, 1, 1), savings=["20000"], terms=fee_terms(entered_percent="1"), lock_in_ends="2030-01")
        self.assertEqual(free["recommendation"]["plan"], "save_and_close")
        self.assertTrue(locked["options"][0]["before_lock_in"])
        self.assertEqual(locked["recommendation"]["plan"], "wait_for_lock_in")
        self.assertIn("2030-01", locked["recommendation"]["text"])
        after = plan(loan, start=date(2027, 1, 1), savings=["20000"], terms=fee_terms(entered_percent="1"), lock_in_ends="2027-02")
        self.assertEqual(after["recommendation"]["plan"], "save_and_close")


class LoanContractTermsApiTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("fin2_terms_owner", password="unused-synthetic-pass-1")
        self.client.force_login(self.owner)

    def create(self, **extra):
        return self.client.post("/api/loans/", {**LOAN, **extra}, content_type="application/json")

    def test_terms_are_recorded_with_their_source_and_blank_stays_not_recorded(self):
        plain = self.create()
        self.assertEqual(plain.status_code, 201, plain.content)
        loan = Loan.objects.get(pk=plain.json()["id"])
        self.assertEqual((loan.apr, loan.rate_type, loan.processing_fee, loan.lock_in_months, loan.terms_source), (None, "", None, None, ""))
        response = self.client.patch(f"/api/loans/{loan.pk}/", {"apr": "15.25", "rate_type": "floating", "processing_fee": "2950", "insurance_charges": "4100",
                                                                 "lock_in_months": 12, "prepayment_restrictions": "Part-payment once a year"},
                                     content_type="application/json")
        self.assertEqual(response.status_code, 200, response.content)
        loan.refresh_from_db()
        self.assertEqual((loan.apr, loan.rate_type, loan.processing_fee, loan.insurance_charges, loan.lock_in_months, loan.terms_source),
                         (Decimal("15.25"), "floating", Decimal("2950.00"), Decimal("4100.00"), 12, "user"))
        self.assertEqual(self.client.patch(f"/api/loans/{loan.pk}/", {"terms_source": "document"}, content_type="application/json").status_code, 200)
        loan.refresh_from_db()
        self.assertEqual(loan.terms_source, "user")  # only a reviewed document import may say "document"
        row = next(item for item in self.client.get("/api/loans/summary/").json()["summary"]["manual_loans"] if item["id"] == loan.pk)
        self.assertEqual((row["apr"], row["rate_type"], row["lock_in_months"], row["terms_source"]), (15.25, "floating", 12, "user"))

    def test_bad_terms_are_refused(self):
        for bad in ({"apr": "150"}, {"processing_fee": "-1"}, {"insurance_charges": "abc"}, {"lock_in_months": 700}, {"rate_type": "teaser"}):
            with self.subTest(bad=bad):
                self.assertEqual(self.create(**bad).status_code, 400)

    def test_recorded_lock_in_and_restrictions_feed_the_foreclosure_plan(self):
        loan = Loan.objects.get(pk=self.create(lock_in_months=600, prepayment_restrictions="No foreclosure in the lock-in").json()["id"])
        data = self.client.get(f"/api/loans/{loan.pk}/foreclosure-plan/", {"saving": "10000"}).json()
        self.assertNotIn("lock-in period", data["missing"])
        self.assertNotIn("prepayment restrictions", data["missing"])
        self.assertEqual((data["lock_in_ends"], data["recommendation"]["plan"]), ("2076-01", "wait_for_lock_in"))
        self.assertEqual(data["contract"]["source"], "Entered by you")


class ContractTermsMigrationTests(TransactionTestCase):
    """loans 0018 and 0019 and budgets 0005: forward keeps every existing value and records nothing; reverse refuses to drop recorded data."""

    def test_forward_keeps_every_value_and_reverse_refuses_to_erase(self):
        leaves = MigrationExecutor(connection).loader.graph.leaf_nodes()
        before_state = [{"loans": ("loans", "0017_loan_currency"), "budgets": ("budgets", "0004_budget_and_goal_currency")}.get(app, (app, name))
                        for app, name in leaves]
        new_columns = {"apr", "rate_type", "processing_fee", "insurance_charges", "prepayment_restrictions", "lock_in_months", "terms_source",
                       "transferred_balance", "top_up_amount", "home_check"}  # the last three are loans 0020 and 0021
        with TemporaryDirectory(prefix="alfred-loan-terms-synthetic-") as directory:
            source, candidate = Path(directory) / "source.sqlite3", Path(directory) / "candidate.sqlite3"
            alias = "loan_terms_rehearsal"
            db = connection.copy(alias=alias)
            db.settings_dict["NAME"] = str(source)
            connections[alias] = db
            try:
                executor = MigrationExecutor(db)
                executor.migrate(before_state)
                apps = executor.loader.project_state(before_state).apps
                owner = apps.get_model("users", "User").objects.using(alias).create(username="synthetic-loan-terms-rehearsal")
                apps.get_model("loans", "Loan").objects.using(alias).create(
                    user_id=owner.pk, principal="10000.01", interest_rate=9.5, emi="500.25", remaining_balance="8000.10", start_date=date(2026, 1, 1))
                db.close()
                before = read_database(source)[0]
                copy_database(source, candidate)
                db.settings_dict["NAME"] = str(candidate)
                MigrationExecutor(db).migrate(leaves)
                db.close()
                after = read_database(candidate)[0]
                row = after["loans_loan"][0]
                self.assertEqual({key: row.pop(key) for key in new_columns},
                                 {"apr": None, "rate_type": "", "processing_fee": None, "insurance_charges": None, "prepayment_restrictions": "",
                                  "lock_in_months": None, "terms_source": "", "transferred_balance": None, "top_up_amount": None, "home_check": ""})
                self.assertEqual((after["budgets_declareditem"], after["loans_creditcardstatement"]), ([], []))
                for table, rows in before.items():
                    if table != "django_migrations":
                        self.assertEqual(table_digest(rows), table_digest(after[table]), table)
                MigrationExecutor(db).migrate(before_state)  # nothing recorded yet: reverse is allowed
                db.close()
                MigrationExecutor(db).migrate(leaves)
                state = MigrationExecutor(db).loader.project_state(leaves).apps
                state.get_model("loans", "Loan").objects.using(alias).update(apr="11.50", terms_source="user")
                with self.assertRaisesRegex(RuntimeError, "verified pre-migration backup"):
                    MigrationExecutor(db).migrate(before_state)
                db.close()
                self.assertEqual(read_database(candidate)[0]["loans_loan"][0]["terms_source"], "user")
                MigrationExecutor(db).migrate(leaves)  # the empty declared-items table may have been reversed before the loan guard stopped it
                state.get_model("budgets", "DeclaredItem").objects.using(alias).create(user_id=owner.pk, kind="rental", name="Synthetic", amount="1000")
                with self.assertRaisesRegex(RuntimeError, "verified pre-migration backup"):
                    MigrationExecutor(db).migrate([("budgets", "0004_budget_and_goal_currency") if app == "budgets" else (app, name) for app, name in leaves])
                card = state.get_model("expenses", "BankAccount").objects.using(alias).create(user_id=owner.pk, account_number="SYN1", account_type="credit")
                state.get_model("loans", "CreditCardStatement").objects.using(alias).create(
                    user_id=owner.pk, card_id=card.pk, statement_date=date(2026, 1, 1), due_date=date(2026, 1, 20), statement_balance="100", minimum_due="5")
                with self.assertRaisesRegex(RuntimeError, "verified pre-migration backup"):
                    MigrationExecutor(db).migrate([("loans", "0018_loan_contract_terms") if app == "loans" else (app, name) for app, name in leaves])
                MigrationExecutor(db).migrate(leaves)  # the guards above let loans 0020 reverse while it was empty
                state.get_model("loans", "Loan").objects.using(alias).update(transferred_balance="5000", top_up_amount="100")
                with self.assertRaisesRegex(RuntimeError, "removing recorded loan transfers"):
                    MigrationExecutor(db).migrate([("loans", "0019_credit_card_statements") if app == "loans" else (app, name) for app, name in leaves])
                MigrationExecutor(db).migrate(leaves)
                state.get_model("loans", "Loan").objects.using(alias).update(home_check="own")
                with self.assertRaisesRegex(RuntimeError, "removing recorded answers about a home"):
                    MigrationExecutor(db).migrate([("loans", "0020_loan_balance_transfer") if app == "loans" else (app, name) for app, name in leaves])
            finally:
                db.close()
                del connections[alias]
