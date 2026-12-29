"""Five made-up years of records, read on every page that shows a total: the same question must have one answer. The
expected figures are added up here from the records, not taken from ALFRED."""
import re
from datetime import date, timedelta
from decimal import Decimal
from html import unescape
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from alfred_ai.services.currency import money_text
from apps.expenses.models import BankAccount, Expense
from apps.investments.models import Investment
from apps.loans.models import Loan
from tests.test_persistent_memory import SyntheticEmbeddings

SALARY, RENT, EMI, SIP = Decimal("150000.00"), Decimal("30000.00"), Decimal("21738.45"), Decimal("10000.00")
CASH, DEPOSIT_ACCOUNT, OVERDRAWN, CARD = Decimal("412345.67"), Decimal("200000.10"), Decimal("-5000.25"), Decimal("23456.78")
FUND, FD, LOAN_LEFT = Decimal("987654.32"), Decimal("300000.00"), Decimal("1523400.55")


def months(count, today):
    """The first of each of the last `count` months, oldest first, this month included."""
    return [date(today.year + (today.month - 1 - back) // 12, (today.month - 1 - back) % 12 + 1, 1) for back in reversed(range(count))]


class FiveYearsTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-five-years-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        cache.clear()
        self.today = timezone.localdate()
        self.user = get_user_model().objects.create_user("synthetic-five-years", monthly_income=SALARY, income_currency="INR", rent_or_emi=RENT, rent_currency="INR", country="India")
        self.client.force_login(self.user)
        account = lambda kind, number, balance, **more: BankAccount.objects.create(user=self.user, bank_name="Synthetic Bank", account_type=kind, account_number=number,
                                                                                   current_balance=balance, last_synced_at=timezone.now(), **{"currency": "INR"} | more)
        self.bank = account("salary", "SYN1", CASH)
        account("savings", "SYN2", DEPOSIT_ACCOUNT, currency=None)
        account("current", "SYN3", OVERDRAWN)
        account("savings", "SYN4", Decimal("700.00"), currency="USD")
        account("savings", "SYN5", Decimal("99999.00"), is_active=False)
        self.card = account("credit", "SYN6", CARD)
        Investment.objects.create(user=self.user, asset_type="mutual_fund", asset_name="Synthetic Fund", invested_amount=600000, current_value=FUND, currency="INR", value_date=self.today)
        Investment.objects.create(user=self.user, asset_type="fixed_deposit", asset_name="Synthetic Deposit", invested_amount=FD, current_value=FD, currency="INR", value_date=self.today)
        Investment.objects.create(user=self.user, asset_type="equity", asset_name="Synthetic Abroad", invested_amount=900, current_value=1000, currency="USD", value_date=self.today)
        first = months(60, self.today)[0]
        Loan.objects.create(user=self.user, loan_type="car", lender="Synthetic Lender", principal=2500000, interest_rate=8.5, emi=EMI, tenure_months=180, remaining_balance=LOAN_LEFT,
                            currency="INR", start_date=first, verification_status="confirmed", verified_at=timezone.now())
        Loan.objects.create(user=self.user, loan_type="personal", lender="Synthetic Closed", principal=100000, interest_rate=12, emi=9000, tenure_months=12, remaining_balance=0,
                            currency="INR", start_date=first, status="closed", is_active=False, verification_status="confirmed")
        rows = []
        for month in months(60, self.today):
            def add(day, amount, category, direction="debit", classification="expense", what="Synthetic shop", currency="INR"):
                when = min(month + timedelta(days=day - 1), self.today) if month.replace(day=1) == self.today.replace(day=1) else month + timedelta(days=day - 1)
                rows.append(Expense(user=self.user, bank_account=self.bank, amount=Decimal(amount), category=category, direction=direction, classification=classification,
                                    description=what, merchant=what, transaction_date=when, source="manual", currency=currency))
            add(1, SALARY, "income", "credit", "other", "Synthetic Employer")
            add(1, RENT, "rent", what="Synthetic Landlord")
            add(1, EMI, "loan", classification="loan", what="Synthetic Lender EMI")
            add(1, SIP, "investment", classification="other", what="Synthetic Fund SIP")
            for day in range(1, 26, 3):
                add(day, "345.67", "food")
            for day in range(2, 28, 7):
                add(day, "1234.50", "groceries")
            add(12, "2999.99", "shopping")
            add(20, "15000.00", "transfer", classification="other", what="To my other account")
            add(15, "50.00", "shopping", what="Synthetic Abroad Shop", currency="USD")
        Expense.objects.bulk_create(rows)
        self.owned = CASH + DEPOSIT_ACCOUNT + FUND + FD
        self.owed = LOAN_LEFT + CARD - OVERDRAWN

    def ask(self, question):
        from apps.ml_engine.services.affordability import affordability_answer
        from apps.ml_engine.services.instant_answers import instant_answer
        answer = affordability_answer(self.user, question) or instant_answer(self.user, question)
        return answer["answer"] if answer else ""

    def get(self, address):
        reply = self.client.get(address)
        self.assertEqual(reply.status_code, 200, address)
        return reply

    def test_every_page_and_the_chat_give_the_same_figures(self):
        """Net worth, what is owned and owed, bank money, EMIs, income and free money."""
        base = self.get("/api/expenses/dashboard/").json()
        loans, risk, worth = self.get("/api/loans/summary/").json(), self.get("/api/risk/outlook/").json(), self.get("/api/loans/networth/").json()
        home = "".join(block["html"] for block in self.get("/api/home/blocks/?glance=&money=").json()["blocks"].values())
        home = " ".join(unescape(re.sub(r"<[^>]+>", " ", home)).split())
        figures = {
            "net worth": (self.owned - self.owed, [base["balance_sheet"]["net_worth"], base["baseline"]["net_worth"], risk["financial_baseline"]["net_worth"], worth["net_worth"]],
                          ["what is my net worth"]),
            "owned": (self.owned, [base["balance_sheet"]["total_assets"], base["baseline"]["total_assets"], risk["financial_baseline"]["total_assets"]], []),
            "owed": (self.owed, [base["balance_sheet"]["total_liabilities"], loans["balance_sheet"]["total_liabilities"], risk["financial_baseline"]["total_liabilities"]], ["how much do I owe"]),
            "bank money": (CASH + DEPOSIT_ACCOUNT, [base["baseline"]["liquid_cash"], risk["financial_baseline"]["liquid_cash"]], ["what is my bank balance", "can I afford a laptop for ₹50000"]),
            "EMIs": (EMI, [base["baseline"]["recurring_emi_burden"], loans["summary"]["manual_total_emi"], risk["financial_baseline"]["recurring_emi_burden"]], ["what are my emis"]),
            "income": (SALARY, [base["baseline"]["monthly_income"], risk["financial_baseline"]["monthly_income"]], []),
            "free money": (CASH + DEPOSIT_ACCOUNT + OVERDRAWN - CARD, [], ["can I afford a laptop for ₹50000"]),
        }
        for name, (wanted, shown, questions) in figures.items():
            for place, value in enumerate(shown):
                with self.subTest(figure=name, page=place):
                    self.assertEqual(Decimal(str(value)), wanted)
            for question in questions:
                with self.subTest(figure=name, question=question):
                    said = self.ask(question)  # the afford answer is in whole rupees
                    self.assertTrue(money_text(wanted, "INR") in said or money_text(round(wanted), "INR")[:-3] in said, said)
        for name in ("net worth", "owned", "owed"):
            with self.subTest(figure=name, page="Home"):
                self.assertIn(f"₹{figures[name][0]}", home)  # the page's script adds the grouping

    def test_a_month_adds_up_the_same_everywhere(self):
        """Last month's spending, by the records, the chart and the chat."""
        last = months(2, self.today)[0]
        spent = 9 * Decimal("345.67") + 4 * Decimal("1234.50") + Decimal("2999.99")
        base = self.get("/api/expenses/dashboard/").json()
        at = base["charts"]["monthly_labels"].index(f"{last:%b} {last.year}")
        self.assertEqual(Decimal(str(base["charts"]["monthly_expense_values"][at])), spent + RENT)
        self.assertEqual(Decimal(str(base["charts"]["monthly_outflow_values"][at])), spent + RENT + EMI + SIP)
        self.assertEqual(len(base["charts"]["monthly_labels"]), 60)
        said = self.ask("how much did I spend last month")  # as on Budgets: the rent in the profile is apart, and the answer says so
        self.assertIn(money_text(spent, "INR"), said)
        self.assertIn(f"{money_text(RENT, 'INR')} a month", said)
        self.assertIn(money_text(9 * Decimal("345.67"), "INR"), self.ask("how much did I spend on food last month"))

    def test_an_edit_shows_at_once_on_every_page(self):
        for address in ("/api/expenses/dashboard/", "/api/loans/networth/", "/api/risk/outlook/"):
            self.get(address)
        reply = self.client.patch(f"/api/expenses/accounts/{self.bank.pk}/", {"current_balance": "512345.67"}, content_type="application/json")
        self.assertEqual(reply.status_code, 200, reply.content[:200])
        wanted = self.owned - self.owed + 100000
        self.assertEqual(Decimal(str(self.get("/api/expenses/dashboard/").json()["balance_sheet"]["net_worth"])), wanted)
        self.assertEqual(Decimal(str(self.get("/api/loans/networth/").json()["net_worth"])), wanted)
        self.assertEqual(Decimal(str(self.get("/api/risk/outlook/").json()["financial_baseline"]["net_worth"])), wanted)
        self.assertIn(money_text(wanted, "INR"), self.ask("what is my net worth"))
        self.client.force_login(get_user_model().objects.create_user("synthetic-five-years-other"))
        self.assertEqual(self.get("/api/expenses/dashboard/").json()["balance_sheet"]["net_worth"], 0)
