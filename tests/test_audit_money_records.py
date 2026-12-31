"""MONEY-05, 06, 07, 12 and DATA-04, 05, 12: small money and record rules, each with a figure worked out by hand."""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import SimpleTestCase, TestCase, TransactionTestCase
from django.utils import timezone

from alfred_ai.services import home_money
from apps.budgets.models import Budget
from apps.expenses.models import BankAccount, Expense, StatementUpload
from apps.expenses.services import record_check
from apps.expenses.services.statement_import import classify_transaction_text
from apps.ml_engine.services.capital_gains import calculate_capital_gains_tax


class SlabGainDeductionTests(SimpleTestCase):
    def tax(self, **values):
        gain = dict(asset_type="debt_fund", bought="2024-04-10", sold="2026-05-10", cost="1000000", sale_value="1800000")
        return calculate_capital_gains_tax([gain], regime="old", income_type="ordinary", **values)

    def test_a_deduction_no_other_income_used_lowers_a_gain_taxed_at_slab_rates(self):
        # 8,00,000 - 1,50,000 = 6,50,000: 5% of 2,50,000 is 12,500 and 20% of 1,50,000 is 30,000; 42,500 + 4% cess = 44,200
        self.assertEqual(self.tax(deductions_total="150000")["final_tax"], Decimal("44200.00"))
        # income 1,00,000 uses that much of the deduction; the other 50,000 comes off the gain: 7,50,000 is 62,500 + 4% = 65,000
        self.assertEqual(self.tax(annual_income="100000", deductions_total="150000")["final_tax"], Decimal("65000.00"))
        # income above the deduction leaves nothing over: 1,50,000 + 8,00,000 = 9,50,000 is 1,02,500 + 4% = 1,06,600
        self.assertEqual(self.tax(annual_income="300000", deductions_total="150000")["final_tax"], Decimal("106600.00"))

    def test_it_never_lowers_a_gain_taxed_at_a_special_rate(self):
        share = dict(asset_type="listed_equity", bought="2026-04-10", sold="2026-10-10", cost="1000000", sale_value="1800000", stt_paid=True)
        # no other income: 8,00,000 less the 2,50,000 exemption = 5,50,000 at 20% = 1,10,000 + 4% = 1,14,400, deduction or not
        for deductions in ("0", "150000"):
            tax = calculate_capital_gains_tax([share], regime="old", income_type="ordinary", deductions_total=deductions)["final_tax"]
            self.assertEqual(tax, Decimal("114400.00"))


class CardBillPayTests(SimpleTestCase):
    def test_a_card_paid_on_the_banks_bill_page_is_a_card_payment(self):
        for text in ("IB BILLPAY DR-HDFCPE-416021XXXXXX1234", "IB BILLPAY DR-HDFCSI-4160XXXXXXXX1234", "BILL PAY AXIS CC 1234"):
            self.assertEqual(classify_transaction_text(text, "debit")["category"], "credit_card", text)
        for text in ("IB BILLPAY DR-BESCOM-1234567890", "PAYMENTFORBILLS ELECTRICITY 1234567890"):
            self.assertEqual(classify_transaction_text(text, "debit")["category"], "utilities", text)


class RecordRuleTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user("record-rules")
        self.client.force_login(self.user)

    def row(self, **fields):
        return Expense.objects.create(**{**dict(user=self.user, amount=Decimal("100"), direction="debit", category="other", classification="other", merchant="Corner Shop",
                                                transaction_date=date(2026, 11, 3)), **fields})

    def test_apply_to_merchant_moves_the_total_too_and_leaves_refunds_alone(self):
        row, same = self.row(), self.row(amount=Decimal("250"))
        refund = self.row(direction="credit", category="income")
        filed = self.row(category="groceries")  # the right category, still in the wrong total
        self.client.patch(f"/api/expenses/{row.pk}/", {"category": "groceries", "classification": "expense", "apply_to_merchant": "true"}, content_type="application/json")
        for item, expected in ((same, ("groceries", "expense")), (filed, ("groceries", "expense")), (refund, ("income", "other"))):
            item.refresh_from_db()
            self.assertEqual((item.category, item.classification), expected)

    def test_an_account_with_transactions_is_not_deleted(self):
        account = BankAccount.objects.create(user=self.user, account_number="5551")
        row = self.row(bank_account=account)
        answer = self.client.delete(f"/api/expenses/accounts/{account.pk}/")
        self.assertEqual(answer.status_code, 409)
        self.assertIn("still has transactions", answer.json()["detail"])
        row.delete()
        self.assertEqual(self.client.delete(f"/api/expenses/accounts/{account.pk}/").status_code, 204)

    def test_saving_a_month_again_changes_its_plan(self):
        save = lambda month, amount: self.client.post("/api/budgets/", {"month": month, "base_budget": amount, "inflation_adjusted": amount}, content_type="application/json")
        first = save("Dec 2026", "30000").json()
        self.assertEqual(save("2026-12", "35000").json()["id"], first["id"])
        self.assertEqual(list(Budget.objects.values_list("month", "inflation_adjusted")), [("Dec 2026", Decimal("35000.00"))])
        january = save("Jan 2027", "31000").json()
        self.assertEqual(self.client.patch(f"/api/budgets/{january['id']}/", {"month": "Dec 2026"}, content_type="application/json").status_code, 400)
        self.assertEqual(self.client.patch(f"/api/budgets/{january['id']}/", {"month": "Feb 2027"}, content_type="application/json").status_code, 200)

    def test_two_plans_saved_by_an_older_version_are_both_kept(self):
        old, new = (Budget.objects.create(user=self.user, month=month, base_budget=1, inflation_adjusted=1) for month in ("2026-12", "Dec 2026"))
        other = Budget.objects.create(user=get_user_model().objects.create_user("record-rules-other"), month="Dec 2026", base_budget=7, inflation_adjusted=7)
        self.client.post("/api/budgets/", {"month": "Dec 2026", "base_budget": "5", "inflation_adjusted": "5"}, content_type="application/json")
        self.assertEqual([Budget.objects.get(pk=plan.pk).base_budget for plan in (old, new, other)], [Decimal("1"), Decimal("5"), Decimal("7")])

    def test_home_warns_below_the_same_six_months_as_every_other_page(self):
        # 1,20,000 in the bank against 30,000 of rent a month is 4 months: under 6
        self.user.rent_or_emi, self.user.rent_currency = Decimal("30000"), "INR"
        self.user.save()
        account = BankAccount.objects.create(user=self.user, account_number="5552", current_balance=Decimal("120000"), currency="INR")
        notes = lambda: [note["key"] for note in home_money.money_panel(self.user)["noticed"] if note.get("key") == "cushion"]
        self.assertEqual(notes(), ["cushion"])
        BankAccount.objects.filter(pk=account.pk).update(current_balance=Decimal("180000"))  # exactly 6 months
        cache.clear()
        self.assertEqual(notes(), [])


class RecordCheckLockTests(TransactionTestCase):
    def test_the_statement_is_read_before_the_database_is_locked(self):
        user = get_user_model().objects.create_user("record-lock")
        upload = StatementUpload.objects.create(user=user, bank_account=BankAccount.objects.create(user=user, account_number="5553"), file_name="synthetic.pdf",
                                                original_file=SimpleUploadedFile("synthetic.pdf", b"synthetic"))
        self.addCleanup(lambda: upload.original_file.storage.delete(upload.original_file.name))
        locked = []

        def read(*args, **kwargs):
            locked.append(connection.in_atomic_block)
            raise record_check.RecordCheckError("synthetic stop")
        with patch.object(record_check, "parse_bank_statement", read), self.assertRaises(record_check.RecordCheckError):
            record_check.apply(upload, token="", parts=[], categories=[])
        self.assertEqual(locked, [False])
