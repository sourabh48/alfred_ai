"""Pages and APIs do the same number of database reads for one record as for many. Synthetic data only."""
import calendar
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.budgets.models import Budget
from apps.budgets.services.budget_intelligence import budget_spent, budgets_spent, plan_spend_by_category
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

    def test_budget_months_are_added_up_in_one_read_to_the_paisa(self):
        self.user.rent_or_emi, self.user.rent_currency = Decimal("9000.10"), "INR"
        self.user.save()
        months, today = (date(2026, 1, 1), date(2026, 2, 1), date(2026, 4, 1)), date(2026, 4, 20)
        for n in range(240):
            Expense.objects.create(user=self.user, amount=Decimal(n * 37 % 9000) + Decimal(n % 100) / 100 + 1, currency=("INR", "", "USD")[n % 3], direction="credit" if n % 11 == 0 else "debit",
                                   category=("rent", "food", "other", "investment", "transfer", "loan")[n // 3 % 6], classification="other" if n % 7 == 0 else "expense",
                                   merchant="Synthetic", transaction_date=date(2025, 12, 20) + timedelta(days=n * 150 // 240))
        plans = [Budget.objects.create(user=self.user, month=month, base_budget=1, inflation_adjusted=1, currency=currency)
                 for month in ("Jan 2026", "February 2026", "2026-04", "2026-04", "May 2026", "one day") for currency in ("INR", "USD")]
        def one_month(plan, start):  # how each row was worked out on its own
            end = start.replace(day=calendar.monthrange(start.year, start.month)[1])
            return sum(plan_spend_by_category(self.user, plan.currency, start, min(end, today)).values(), Decimal("0"))
        starts = [start for start in (*months[:2], months[2], months[2], date(2026, 5, 1), None) for _ in range(2)]
        expected = [None if start is None else one_month(plan, start) for plan, start in zip(plans, starts)]
        self.assertEqual(len({value for value in expected if value}), 6)
        with CaptureQueriesContext(connection) as two_plans:  # April in each currency
            budgets_spent(plans[4:6], today=today)
        with self.assertNumQueries(len(two_plans)):  # 12 plans cost no more than one for each currency
            self.assertEqual(budgets_spent(plans, today=today), expected)
        reads = sum('FROM "expenses_expense"' in query["sql"] for query in two_plans)
        self.assertEqual([budget_spent(plan, today=today) for plan in plans], expected)
        self.assertEqual(sum('FROM "expenses_expense"' in sql for sql in self.queries("/api/budgets/")), reads)
        listed = {row["id"]: row["spent"] for row in self.client.get("/api/budgets/").json()}
        self.assertEqual(listed, {plan.pk: self.client.get(f"/api/budgets/{plan.pk}/").json()["spent"] for plan in plans})

    def test_the_timeline_reads_only_the_rows_it_shows_in_full_and_keeps_their_order(self):
        for n in range(45):
            Expense.objects.create(user=self.user, amount=Decimal(n) + Decimal("0.35"), currency="INR", merchant=f"Synthetic {n % 2}", category="food", classification="expense",
                                   direction="debit", transaction_date=self.today - timedelta(days=n * 7 % 9))
        for query in ("", "&q=Synthetic+1", "&classification=expense"):
            rows = Expense.objects.filter(user=self.user, **({"merchant": "Synthetic 1"} if "q=" in query else {}))
            expected, shown, offset = list(rows.order_by("-transaction_date", "-id").values_list("pk", flat=True)), [], 0
            while offset < len(expected):
                data = self.client.get(f"/api/expenses/timeline/?limit=10&offset={offset}{query}").json()
                shown += [item["id"] for day in data["timeline"] for item in day["items"]]
                offset = data["timeline_meta"]["next_offset"]
                self.assertEqual(data["timeline_meta"]["filtered_expense_total"], float(sum(row.amount for row in rows)))
            self.assertEqual(shown, expected)
        reads = [sql for sql in self.queries("/api/expenses/timeline/?limit=10") if 'FROM "expenses_expense"' in sql and "payment_mode" in sql]
        self.assertEqual(["LIMIT 10" in sql for sql in reads], [True], reads)
        past = self.client.get(f"/api/expenses/timeline/?offset={10 ** 30}")
        self.assertEqual((past.status_code, past.json()["timeline"]), (200, []))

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
