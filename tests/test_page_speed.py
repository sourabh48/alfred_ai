"""Pages and APIs do the same number of database reads for one record as for many. Synthetic data only."""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.budgets.models import Budget
from apps.expenses.models import BankAccount, Expense, StatementUpload
from apps.mobility.models import BikeDocument, BikeProfile, TravelPlan


class PageSpeedTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("synthetic-speed", first_name="Synthetic")
        self.client.force_login(self.user)
        self.today = timezone.localdate()

    def add(self, count):
        bike = BikeProfile.objects.get_or_create(user=self.user, display_name="Synthetic bike")[0]
        for n in range(count):
            bank = BankAccount.objects.create(user=self.user, bank_name="Synthetic bank", account_number=f"{Expense.objects.count():08d}", currency="INR")
            upload = StatementUpload.objects.create(user=self.user, bank_account=bank, file_name="synthetic.pdf")
            Expense.objects.create(user=self.user, bank_account=bank, statement_upload=upload, amount=Decimal("10"), currency="INR", merchant="Synthetic shop",
                                   transaction_date=self.today - timedelta(days=n))
            TravelPlan.objects.create(user=self.user, title="Synthetic trip", destination="Coorg", start_date=self.today, end_date=self.today)
            BikeDocument.objects.create(user=self.user, bike_profile=bike, bike_name="Synthetic bike", document_type="invoice", issue_date=self.today - timedelta(days=n + 1))

    def queries(self, path):
        cache.clear()
        with CaptureQueriesContext(connection) as found:
            self.assertEqual(self.client.get(path).status_code, 200)
        return [query["sql"] for query in found]

    def test_more_records_never_mean_more_reads(self):
        paths = ("/api/expenses/", "/api/expenses/uploads/", "/api/expenses/timeline/", "/api/mobility/bike-service-dashboard/", "/api/mobility/travel-plans/")
        self.add(2)
        self.client.get("/family/")  # the first visit of the day renews the sign-in
        few = {path: len(self.queries(path)) for path in paths}
        self.add(6)
        self.assertEqual({path: len(self.queries(path)) for path in paths}, few)

    def test_money_pages_do_not_inspect_the_database_layout(self):
        self.add(1)
        for path in ("/", "/api/loans/networth/", "/api/expenses/dashboard/"):
            with self.subTest(path=path):
                self.assertEqual([sql for sql in self.queries(path) if "sqlite_master" in sql or "PRAGMA" in sql], [])

    def test_a_budget_row_does_not_read_its_owner_again(self):
        for month in ("Jan 2026", "Feb 2026", "Mar 2026"):
            Budget.objects.create(user=self.user, month=month, base_budget=1, inflation_adjusted=1, currency="INR")
        self.assertEqual(sum('FROM "users_user"' in sql for sql in self.queries("/api/budgets/")), 1)

    def test_the_sign_in_is_renewed_once_a_day_not_on_every_request(self):
        writes = lambda path: sum(sql.startswith("UPDATE") and "django_session" in sql for sql in self.queries(path))
        self.assertEqual([writes("/family/"), writes("/family/"), writes("/api/family/")], [1, 0, 0])
        session = Session.objects.get()
        old = timezone.now() + timedelta(days=30)
        Session.objects.update(expire_date=old, session_data=Session.objects.encode({**session.get_decoded(), "renewed": "2026-01-01"}))
        response = self.client.get("/family/")
        self.assertGreater(Session.objects.get().expire_date, timezone.now() + timedelta(days=364))
        self.assertIn("sessionid", response.cookies)

    def test_a_stored_reference_and_the_model_list_take_one_read_each(self):
        from apps.integrations.models import VerifiedExternalInsight
        from apps.integrations.services import verified_intelligence
        from apps.ml_engine.training.orchestrator import seed_model_states
        row = {"scope": "macro", "cache_key": "world-bank:SYNTHETIC", "source_url": "https://api.worldbank.org/v2/country/IND/indicator/SYNTHETIC?format=json&per_page=8",
               "title": "Synthetic", "source_name": "World Bank", "payload": {"value": 1}, "stale_after": timezone.now() + timedelta(days=1)}
        VerifiedExternalInsight.objects.create(**row)
        seed_model_states()
        with self.assertNumQueries(1):
            self.assertEqual(verified_intelligence.world_bank_indicator("SYNTHETIC", "Synthetic").payload, {"value": 1})
        with self.assertNumQueries(1):
            seed_model_states()
