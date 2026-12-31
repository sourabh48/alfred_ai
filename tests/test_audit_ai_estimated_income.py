"""MONEY-11: income ALFRED estimates from regular credits is known to chat as on Home, and is called an estimate."""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from apps.expenses.models import Expense
from apps.ml_engine.services.affordability import INCOME_FROM, facts
from apps.ml_engine.services.canonical_evidence import baseline_source
from apps.ml_engine.services.instant_answers import instant_answer


class EstimatedIncomeTests(TestCase):
    def person(self, country):
        user = get_user_model().objects.create_user(username=f"synthetic-{country}", country=country)
        this_month = timezone.localdate().replace(day=1)
        last_month = (this_month - timedelta(days=1)).replace(day=1)
        for day, amount in ((last_month, 6000), ((last_month - timedelta(days=1)).replace(day=1), 4000)):
            Expense.objects.create(user=user, amount=amount, classification="other", category="income", payment_mode="BANK",
                                   merchant="A Family", description="UPI FAMILY SUPPORT", raw_description="UPI FAMILY SUPPORT",
                                   transaction_date=day, direction="credit", source="bank_statement")
        return user

    def test_chat_and_decisions_use_the_estimate_and_say_so(self):
        user = self.person("India")
        income = baseline_source(user)["data"]["amounts"]["monthly_income"]
        self.assertEqual((income["amount"], income["evidence_status"]), ("5000.00", "estimated"))  # (6000 + 4000) / 2
        found = facts(user)
        self.assertEqual(found["income"], Decimal("5000.00"))
        self.assertIn("estimate", INCOME_FROM[found["income_from"]][0])
        answer = instant_answer(user, "What is my monthly income?")["answer"]
        self.assertIn("5,000", answer)
        self.assertIn("estimate", answer)

    def test_it_stays_unknown_when_rupees_are_not_the_home_currency(self):
        self.assertIsNone(baseline_source(self.person("Germany"))["data"]["amounts"]["monthly_income"]["amount"])
