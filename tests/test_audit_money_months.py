"""MONEY-08, MONEY-09, MONEY-10, MONEY-13: which days and months count, the same on every page."""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from alfred_ai.services import briefing
from alfred_ai.services.exchange_rates import record_currency
from apps.budgets.services.budget_intelligence import budget_intelligence_service, plan_spend_by_category
from apps.budgets.services.financial_profile import expense_groups
from apps.expenses.models import BankAccount, Expense
from apps.expenses.services.financial_intelligence import build_financial_intelligence, resolve_canonical_financial_baseline
from apps.ml_engine.services import task_bots

TODAY = date(2026, 12, 20)


class MoneyMonthCase(TestCase):
    def setUp(self):
        cache.clear()
        clock = patch.object(timezone, "localdate", return_value=TODAY)
        clock.start()
        self.addCleanup(clock.stop)
        self.user = get_user_model().objects.create_user("months")
        self.client.force_login(self.user)
        self.bank = BankAccount.objects.create(user=self.user, account_number="7771", account_type="savings")

    def add(self, amount, day, category="groceries", *, direction="debit", classification="expense", text="CORNER SHOP", **fields):
        return Expense.objects.create(user=self.user, bank_account=self.bank, amount=Decimal(amount), transaction_date=day, category=category, direction=direction,
                                      classification=classification, merchant=text.title(), raw_description=text, **fields)

    def salary(self, day):
        return self.add("100000", day, "income", direction="credit", classification="other", text="SALARY ACME CORP")


class FutureDateTests(MoneyMonthCase):
    def test_an_entry_dated_ahead_is_listed_but_not_counted_yet(self):
        self.salary(date(2026, 12, 1))
        self.add("5000", date(2026, 12, 5))
        self.add("9000", date(2026, 12, 25))
        self.salary(date(2027, 1, 1))
        summary = build_financial_intelligence(self.user)["summary"]
        self.assertEqual((summary["current_month_income"], summary["current_month_outflow"], summary["savings_rate"]), (100000, 5000, 95.0))
        self.assertEqual(resolve_canonical_financial_baseline(self.user, fresh=True)["current_month_total_outflow"], 5000)
        page = self.client.get("/api/expenses/timeline/").json()
        self.assertEqual((page["summary"]["expense_total"], page["summary"]["income_total"], page["monthly_window"]["reference_month"]), (5000, 100000, "Dec 2026"))
        self.assertEqual({day["date"]: day["day_total"] for day in page["timeline"]}, {"2027-01-01": 0, "2026-12-25": 9000, "2026-12-05": 5000, "2026-12-01": 0})
        filtered = self.client.get("/api/expenses/timeline/", {"date_from": "2026-12-02"}).json()["timeline_meta"]
        self.assertEqual((filtered["filtered_outflow_total"], filtered["total_matching_count"]), (5000, 3))
        chart = self.client.get("/api/expenses/chart/").json()
        self.assertEqual((chart["labels"], chart["outflow_values"]), (["Dec 2026"], [5000]))


class UsualMonthTests(MoneyMonthCase):
    def usual(self):
        """What a usual month costs, as each page works it out."""
        rows = list(Expense.objects.filter(user=self.user))
        return (resolve_canonical_financial_baseline(self.user, fresh=True)["observed_average_monthly_variable_spend"],
                budget_intelligence_service.forecast_finances(self.user)["current_monthly_expense_avg"],
                float(expense_groups(rows, TODAY)["total_monthly"]),
                budget_intelligence_service._generate_category_budgets(Decimal("50000"), 1, self.user)["groceries"]["historical_avg"])

    def test_a_month_that_shows_only_a_salary_is_unknown_not_free(self):
        for month in (8, 9, 10):
            self.add("30000", date(2026, month, 5))
            self.salary(date(2026, month, 1))
        self.salary(date(2026, 11, 1))  # November's statement of spending is not here yet
        self.assertEqual(self.usual(), (30000, 30000, 30000, 30000))  # 90,000 / 3, not 60,000 / 3

    def test_a_month_with_only_an_emi_on_record_counts_the_same_on_every_page(self):
        for month in (9, 10):
            self.add("30000", date(2026, month, 5))
        self.add("12000", date(2026, 11, 5), "loan", classification="loan", text="HOME LOAN EMI")
        self.assertEqual(self.usual(), (20000, 20000, 20000, 20000))  # (30,000 + 30,000 + 0) / 3


class SpentThisWeekTests(MoneyMonthCase):
    def test_the_weekly_review_counts_spending_as_budgets_does(self):
        self.add("1000", date(2026, 12, 18))
        self.add("300", date(2026, 12, 17), "other", classification="other", text="SMALL CASH")
        self.add("500", date(2026, 12, 15), "shopping", text="BOOK SHOP")
        self.add("500", date(2026, 12, 16), "income", direction="credit", classification="other", text="BOOK SHOP REFUND")
        self.add("700", date(2026, 12, 10))
        item = task_bots.money_review(self.user, TODAY)[0]
        self.assertEqual(item["title"], "Spent ₹1,300.00 in the last 7 days")  # 1,000 + 300; the 500 came back
        self.assertIn("The 7 days before: ₹700.00. Largest: groceries ₹1,000.00, other ₹300.00.", item["detail"])
        self.assertEqual(sum(plan_spend_by_category(self.user, None, date(2026, 12, 14), TODAY).values()), Decimal("1300"))

    def test_yesterday_leaves_out_what_was_given_back(self):
        self.add("500", date(2026, 12, 19), "shopping", text="BOOK SHOP")
        self.add("200", date(2026, 12, 19), "income", direction="credit", classification="other", text="BOOK SHOP REFUND")
        self.assertEqual(briefing._since_yesterday(self.user, TODAY)[0]["detail"], "1 credit ₹200.00; 1 spend ₹300.00.")


class RecordCurrencyTests(MoneyMonthCase):
    def test_a_record_without_a_currency_is_in_the_persons_home_currency(self):
        self.user.country = "US"
        self.assertEqual((record_currency(self.user), record_currency(self.user, "INR")), ("USD", "INR"))
        self.user.country = "India"
        self.assertEqual((record_currency(self.user, ""), record_currency(self.user, "EUR")), ("INR", "EUR"))
