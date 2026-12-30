"""MONEY-01: monthly pay is what the last paydays brought, added up per payday."""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from apps.career.services.income_intelligence import build_employment_income_signals
from apps.expenses.models import Expense

TODAY = date(2026, 12, 20)


class MonthlyPayTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user("payday")

    def pay(self, amount, day, text="NEFT CR ACME CORP SALARY"):
        Expense.objects.create(user=self.user, amount=Decimal(amount), direction="credit", category="income", classification="other",
                               merchant="Acme Corp", company_name="Acme Corp", description=text, raw_description=text, transaction_date=day)

    def monthly(self):
        return build_employment_income_signals(user=self.user, today=TODAY)["monthly_cash_income"]

    def test_a_pay_rise_counts_once_three_paydays_show_it(self):
        for month in range(1, 10):
            self.pay("50000", date(2026, month, 1))
        for month in (10, 11, 12):
            self.pay("80000", date(2026, month, 1))
        self.assertEqual(self.monthly(), 80000)  # the last three paydays: 80,000 each

    def test_salary_split_in_two_credits_is_added_up(self):
        for month in (9, 10, 11, 12):
            self.pay("50000", date(2026, month, 1))
            self.pay("50000", date(2026, month, 15))
        self.assertEqual(self.monthly(), 100000)  # 50,000 + 50,000

    def test_a_small_second_part_that_says_salary_is_added(self):
        for month in (10, 11, 12):
            self.pay("45000", date(2026, month, 1))
            self.pay("8000", date(2026, month, 3))
        self.assertEqual(self.monthly(), 53000)  # 45,000 + 8,000

    def test_the_second_half_still_to_come_does_not_halve_the_month(self):
        for month in (10, 11):
            self.pay("50000", date(2026, month, 1))
            self.pay("50000", date(2026, month, 25))
        self.pay("50000", date(2026, 12, 1))
        self.assertEqual(self.monthly(), 100000)  # totals 1,00,000, 1,00,000 and 50,000 so far: the middle one

    def test_a_bonus_does_not_become_the_monthly_pay(self):
        for month in (10, 11, 12):
            self.pay("50000", date(2026, month, 1))
        self.pay("200000", date(2026, 11, 10), "NEFT CR ACME CORP SALARY BONUS")
        self.assertEqual(self.monthly(), 50000)  # totals 50,000, 2,50,000, 50,000: the middle one

    def test_a_bonus_among_two_paydays_does_not_become_the_monthly_pay(self):
        self.pay("50000", date(2026, 11, 1))
        self.pay("200000", date(2026, 11, 10), "NEFT CR ACME CORP SALARY BONUS")
        self.pay("50000", date(2026, 12, 1))
        self.assertEqual(self.monthly(), 50000)  # 2,50,000 and 50,000: the lower one

    def test_two_paydays_moved_into_one_calendar_month_are_two_months_of_pay(self):
        for day in (date(2026, 9, 30), date(2026, 11, 1), date(2026, 11, 30)):  # October's pay came on 1 November
            self.pay("60000", day)
        self.assertEqual(self.monthly(), 60000)
