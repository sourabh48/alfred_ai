"""Net worth saved once a day: exact sums, partial days, today only, one owner. Synthetic figures only."""
import csv
from datetime import date, timedelta
from decimal import Decimal as D
from io import BytesIO, StringIO
from unittest.mock import patch
import zipfile

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from apps.expenses.models import BankAccount, NetWorthDay
from apps.expenses.services import net_worth_history
from apps.expenses.services.financial_intelligence import build_financial_intelligence
from apps.investments.models import Investment
from apps.loans.models import Loan
from apps.mobility.models import BikeProfile
from apps.users.services import clear_user_fed_data


class NetWorthHistoryTests(TestCase):
    def setUp(self):
        cache.clear()
        users = get_user_model().objects
        self.owner, self.other = users.create_user("synthetic-worth-owner"), users.create_user("synthetic-worth-other")
        self.today = timezone.localdate()
        self.client.force_login(self.owner)

    def account(self, number, balance, kind="savings", user=None, **fields):
        return BankAccount.objects.create(user=user or self.owner, account_number=number, current_balance=balance, account_type=kind, **fields)

    def loan(self, **fields):
        return Loan.objects.create(user=self.owner, principal="500000", emi="9000", interest_rate=9, tenure_months=60, start_date=date(2026, 1, 1),
                                   **{"lender": "Synthetic", "remaining_balance": "400000.05", "verification_status": "confirmed", **fields})

    def saved(self, user=None):
        return NetWorthDay.objects.get(user=user or self.owner, day=self.today)

    def test_the_saved_day_is_money_overviews_own_figure_to_the_paisa(self):
        self.account("1", "100000.10"); self.account("2", "20000.20", "credit"); self.account("3", "-500.30")
        Investment.objects.create(user=self.owner, asset_type="equity", asset_name="Synthetic", invested_amount="100", current_value="300000.33", value_date=self.today)
        self.loan()
        net_worth_history.record(self.owner)
        row = self.saved()
        self.assertEqual((row.owned, row.owed, row.missing), (D("400000.43"), D("420500.55"), []))
        sheet = build_financial_intelligence(self.owner)["balance_sheet"]
        self.assertEqual((row.owned, row.owed), (D(str(sheet["total_assets"])), D(str(sheet["total_liabilities"]))))
        self.assertEqual(self.client.get("/api/expenses/net-worth/").json()["days"],
                         [{"day": self.today.isoformat(), "owned": "400000.43", "owed": "420500.55", "missing": [], "net": "-20500.12"}])

    def test_one_row_a_day_refreshed_today_and_earlier_days_are_left_alone(self):
        account = self.account("1", "100")
        yesterday = NetWorthDay.objects.create(user=self.owner, day=self.today - timedelta(days=1), owned=D("90"), owed=D("0"))
        for amount in ("100", "150"):
            account.current_balance = D(amount)
            account.save()
            net_worth_history.record(self.owner)
        self.assertEqual(list(NetWorthDay.objects.values_list("day", "owned")), [(yesterday.day, D("90")), (self.today, D("150"))])
        with patch.object(NetWorthDay.objects, "update_or_create", side_effect=AssertionError("an unchanged day is not written again")):
            net_worth_history.record(self.owner)

    def test_unknown_parts_mark_the_day_partial_and_are_never_zero(self):
        self.account("1", None, "credit")
        net_worth_history.record(self.owner)
        row = self.saved()
        self.assertEqual((row.owned, row.owed, row.missing), (D("0"), None, ["1 credit card with no balance, or one that needs checking"]))
        self.assertIsNone(self.client.get("/api/expenses/net-worth/").json()["days"][0]["net"])
        self.account("2", None); self.account("3", "500"); self.account("4", "70", currency="USD"); self.account("5", "60", "credit", currency="USD")
        Investment.objects.create(user=self.owner, asset_type="equity", asset_name="No value", invested_amount="100", current_value=0)
        Investment.objects.create(user=self.owner, asset_type="equity", asset_name="Sold", invested_amount=0, current_value=0, value_date=self.today)
        Investment.objects.create(user=self.owner, asset_type="equity", asset_name="Abroad", current_value=9, currency="USD")
        self.loan(verification_status="estimated"); self.loan(lender="Abroad", currency="USD")
        BikeProfile.objects.create(user=self.owner)
        net_worth_history.record(self.owner)
        row = self.saved()
        self.assertEqual((row.owned, row.owed), (D("500"), None))
        self.assertEqual(row.missing, ["1 bank account with no balance, or one that needs checking", "1 holding with no value", "1 vehicle with no value",
            "2 accounts, holdings or vehicles in another currency", "1 credit card with no balance, or one that needs checking",
            "1 running loan not confirmed, or with a zero balance", "2 loans or cards in another currency"])

    def test_nothing_recorded_saves_nothing_and_a_page_read_never_writes(self):
        net_worth_history.record(self.owner)
        self.account("1", "100")
        for path in ("/dashboard/", "/", "/api/expenses/dashboard/", "/api/expenses/net-worth/"):
            self.assertEqual(self.client.get(path).status_code, 200)
        self.assertFalse(NetWorthDay.objects.exists())
        self.assertEqual(self.client.get("/api/expenses/net-worth/").json(), {"days": [], "changes": []})

    def test_the_changes_are_in_rupees_and_skip_days_without_a_figure(self):
        for back, owned, owed in ((5, "1000.10", "200"), (4, "50", None), (2, "900", "0.05"), (1, "1200.20", "0"), (0, None, "3")):
            NetWorthDay.objects.create(user=self.owner, day=self.today - timedelta(days=back), owned=owned and D(owned), owed=owed and D(owed))
        day = lambda back: (self.today - timedelta(days=back)).isoformat()
        self.assertEqual(self.client.get("/api/expenses/net-worth/").json()["changes"],
                         [{"since": day(5), "to": day(1), "amount": "400.10"}, {"since": day(2), "to": day(1), "amount": "300.25"}])

    def test_the_worker_saves_each_active_person_and_follows_a_change(self):
        from apps.ml_engine.services import task_bots
        account = self.account("1", "100"); self.account("9", "7", user=self.other)
        gone = get_user_model().objects.create_user("synthetic-worth-gone", is_active=False); self.account("8", "8", user=gone)
        with patch.object(task_bots, "BOTS", {}):
            self.assertEqual(task_bots.run_scheduled()["failed"], 0)
        self.assertEqual(list(NetWorthDay.objects.order_by("user_id").values_list("user_id", "owned")), [(self.owner.pk, D("100")), (self.other.pk, D("7"))])
        net_worth_history.refresh_changed()
        self.assertEqual(net_worth_history.refresh_changed()["processed"], 0)
        self.client.patch(f"/api/expenses/accounts/{account.pk}/", {"current_balance": "250"}, content_type="application/json")
        self.assertEqual(net_worth_history.refresh_changed()["processed"], 1)
        self.assertEqual((self.saved().owned, self.saved(self.other).owned), (D("250"), D("7")))
        with patch.object(net_worth_history, "record", side_effect=[RuntimeError, None]):
            for row in (account, BankAccount.objects.get(user=self.other)):
                row.save()
            self.assertEqual(net_worth_history.refresh_changed()["processed"], 1)

    def test_only_the_owner_sees_exports_or_removes_the_days(self):
        from apps.family.models import FamilyAccountLink
        for user, owned in ((self.owner, "111.11"), (self.other, "987654.32")):
            NetWorthDay.objects.create(user=user, day=self.today, owned=D(owned), owed=D("0"), missing=["Synthetic"])
        FamilyAccountLink.objects.create(created_by=self.other, linked_user=self.owner, status="accepted", share_financial_summary=True, expires_at=timezone.now() + timedelta(days=1))
        self.assertEqual([row["owned"] for row in self.client.get("/api/expenses/net-worth/").json()["days"]], ["111.11"])
        for path in ("/family/", "/api/family/growth/", "/dashboard/"):
            self.assertNotIn("987654", self.client.get(path).content.decode())
        archive = zipfile.ZipFile(BytesIO(self.client.get("/api/expenses/export/financial/").content))
        rows = list(csv.DictReader(StringIO(archive.read("net-worth.csv").decode())))
        self.assertEqual([(row["day"], row["owned"], row["owed"], row["missing"]) for row in rows], [(self.today.isoformat(), "111.11", "0.00", "Synthetic")])
        self.assertEqual(clear_user_fed_data(self.owner)["net_worth_days"], 1)
        self.assertEqual(list(NetWorthDay.objects.values_list("user_id", flat=True)), [self.other.pk])
        self.client.logout()
        self.assertIn(self.client.get("/api/expenses/net-worth/").status_code, (401, 403))
