"""Audit 2026-12-30, TEST-02: the health score and every weight in it, worked out by hand."""
from datetime import date

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from apps.expenses.models import Expense
from apps.expenses.services.financial_intelligence import build_financial_intelligence


class HealthScoreWeightTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = get_user_model().objects.create_user("health_weights")

    def row(self, month, day, amount, category):
        credit = category == "income"
        Expense.objects.create(user=self.user, amount=amount, category=category, classification="other" if credit else "expense",
                               direction="credit" if credit else "debit", transaction_date=date(2026, month, day), source="manual")

    def scores(self):
        summary = build_financial_intelligence(self.user)["summary"]
        return summary["stress_score"], summary["liquidity_score"], summary["financial_health_score"]

    def test_loan_and_shopping_weights(self):
        # Each month: 100,000 in; 30,000 bills + 20,000 shopping + 30,000 EMI = 80,000 out, all on one day.
        # Saved 20/100 = 0.2, EMI of spending 30/80 = 0.375, EMI of income 0.3, shopping of spending 20/80 = 0.25, no swing.
        for month in (1, 2):
            for amount, category in ((100000, "income"), (30000, "utilities"), (20000, "shopping"), (30000, "loan")):
                self.row(month, 10, amount, category)
        # stability 100; discipline 70 + 0.2*80 - 0.25*65 - 0.3*50 = 54.75; liquidity 55 + 0.2*120 - 0.375*55 = 58.375
        # stress 0.375*42 + 0.3*35 = 26.25; health (100 + 54.75 + 58.375 + 73.75) / 4 = 71.71875
        self.assertEqual(self.scores(), (26.2, 58.4, 71.7))

    def test_swing_spike_and_low_saving_weights(self):
        # January: 8 days of 10,000. February: one day of 110,000, the only spike day (limit 21,111 + 1.35 * 31,427 = 63,537).
        # Months 80,000 and 110,000: average 95,000, spread 15,000, swing 0.157895. Saved 10/200 = 0.05.
        self.row(1, 1, 100000, "income")
        self.row(2, 1, 100000, "income")
        for day in range(5, 13):
            self.row(1, day, 10000, "utilities")
        self.row(2, 10, 110000, "utilities")
        # stability 84.2105; discipline 70 + 0.05*80 = 74; liquidity 55 + 0.05*120 = 61
        # stress 0.157895*28 + 1/2*18 + (0.12 - 0.05)*110 = 4.4211 + 9 + 7.7 = 21.1211
        # health (84.2105 + 74 + 61 + 78.8789) / 4 = 74.5224
        self.assertEqual(self.scores(), (21.1, 61.0, 74.5))
