"""'Can I afford X?' gets a fixed answer from the canonical baseline, never model arithmetic."""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings

from alfred_ai.services.currency import rupee_text
from apps.expenses.models import BankAccount
from apps.ml_engine.services.affordability import asked_amount, price_in
from apps.ml_engine.services.hybrid_intelligence import hybrid_answer


class AskedAmountTests(SimpleTestCase):
    def test_reads_the_price_in_plain_indian_wording(self):
        self.assertEqual(asked_amount("I am not good with money. Can I afford a 30000 rupee phone this month?"), Decimal("30000"))
        self.assertEqual(asked_amount("can i afford a 1.5 lakh bike"), Decimal("150000.0"))
        self.assertEqual(asked_amount("Should I buy a 45k laptop?"), Decimal("45000"))
        self.assertEqual(asked_amount("Can I afford ₹2,50,000 for a wedding?"), Decimal("250000"))
        for other in ("What is my balance?", "Can I afford it?", "What did I spend 30000 on?"):
            self.assertIsNone(asked_amount(other), other)

    def test_a_number_that_is_not_the_price_is_never_used(self):
        """Critic C-25: "iPhone 16 for 80000" was worked out for 16 rupees."""
        for text, amount in (("iPhone 16 for 80000", 80000), ("55 inch TV for Rs 45,000", 45000), ("samsung S24 at 70000", 70000), ("16gb laptop 55000", 55000), ("2024 car for 8 lakh", 800000),
                             ("trip for 4 people for 80000", 80000), ("60000 phone in March 2027", 60000), ("sofa for 1,00,000/-", 100000), ("book for 500", 500), ("home loan in 2027", None),
                             ("RTX 4090 for 180000", 180000), ("phone for 4090", 4090), ("₹4090 phone", 4090), ("phone of 4090 rupees", 4090), ("Can I afford a 50000 phone", 50000), ("Can I spend 5000", 5000)):
            self.assertEqual(price_in(text), (amount, None), text)
        for text, asks in (("iPhone 16", "What is the amount"), ("Can I afford an RTX 4090?", "What is the amount"), ("Can I afford a 4090 Ti", "What is the amount"), ("Can I afford a rtx 4090 card", "What is the amount"), ("phone for 50k or 60k", "₹50,000 or ₹60,000"), ("house of 20 lakh with 50000 fees", "₹20,00,000 or ₹50,000"), ("$500 phone", "does not convert")):
            amount, ask = price_in(text)
            self.assertIsNone(amount)
            self.assertIn(asks, ask)

    def test_rupees_are_written_in_indian_grouping(self):
        self.assertEqual([rupee_text(v) for v in (0, 1000, 232000, 1500000, Decimal("-82000.4"))],
                         ["₹0", "₹1,000", "₹2,32,000", "₹15,00,000", "-₹82,000"])


class AffordabilityAnswerTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user("afford-synthetic", rent_or_emi="20000", country="India")

    def ask(self, text="Can I afford a 30000 rupee phone this month?", scope="general"):
        cache.clear()
        return hybrid_answer(None, self.user, text, scope=scope)

    def test_an_inr_balance_gives_months_of_cover_before_and_after(self):
        BankAccount.objects.create(user=self.user, account_number="SYN-1", currency="INR", current_balance="150000.00")
        result = self.ask()
        self.assertEqual((result["provider"], result["grounding"], result["narrative_withheld"]), ("local_evidence", "canonical_affordability", False))
        self.assertEqual([s["ref"] for s in result["sources"]], ["canonical-finance"])
        self.assertIn("You hold ₹1,50,000 in your bank accounts [canonical-finance].", result["answer"])
        self.assertIn("about ₹20,000 a month, so that covers about 7.5 months", result["answer"])
        self.assertIn("you would have ₹1,20,000, about 6.0 months", result["answer"])
        self.assertIn("this fits", result["answer"])
        self.assertIn("below it", self.ask("can I afford a 1 lakh holiday?")["answer"])
        self.assertIn("more than that", self.ask("can I afford 2 lakh?", scope="finance")["answer"])

    def test_an_unlabelled_balance_counts_as_rupees_for_an_owner_in_india_and_abroad_accounts_are_named(self):
        BankAccount.objects.create(user=self.user, account_number="SYN-2", current_balance="150000.00")  # currency not recorded
        BankAccount.objects.create(user=self.user, account_number="SYN-3", current_balance="2000.00", currency="USD")
        answer = self.ask()["answer"]
        self.assertIn("You hold ₹1,50,000 in your bank accounts", answer)
        self.assertIn("You also hold USD 2000.00 in other currencies; that is not counted here", answer)

    def test_an_unlabelled_balance_is_withheld_when_the_home_currency_is_unknown_or_not_inr(self):
        BankAccount.objects.create(user=self.user, account_number="SYN-2", current_balance="150000.00")
        for country, fix in (("", "Set your country in Settings"), ("Germany", "set its currency to INR")):
            get_user_model().objects.filter(pk=self.user.pk).update(country=country); self.user.refresh_from_db()
            with self.subTest(country=country), override_settings(TIME_ZONE="UTC"):
                answer = self.ask()["answer"]
                self.assertIn(fix, answer)
                self.assertNotIn("1,50,000", answer)


class AffordLaterTests(TestCase):
    """APP2-013: "Can I buy a ₹2.5 lakh bike in March?" is a scenario on today's figures: yes, tight or no, never saved."""
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user("afford-later-synthetic", rent_or_emi="20000", country="India",
                                                         monthly_income="80000")
        BankAccount.objects.create(user=self.user, account_number="SYN-L", currency="INR", current_balance="150000.00")

    def ask(self, text):
        cache.clear()
        return hybrid_answer(None, self.user, text)

    def test_the_month_is_read_from_plain_wording(self):
        from datetime import date
        from apps.ml_engine.services.affordability import months_ahead
        today = date(2026, 12, 3)
        self.assertEqual(months_ahead("Can I buy a 2.5 lakh bike in March?", today), (3, "in March 2027"))
        self.assertEqual(months_ahead("can i afford 50k in 4 months", today), (4, "in 4 months"))
        self.assertEqual(months_ahead("can I afford it next month", today), (1, "next month"))
        self.assertEqual(months_ahead("a phone this month", today), (0, "this month"))
        self.assertEqual(months_ahead("by December", today), (0, "in December"))
        self.assertEqual(months_ahead("can I afford a phone", today), (None, None))
        self.assertEqual(asked_amount("can i afford 50k in 4 months"), Decimal("50000"))  # 4 is the time, not the price

    def test_yes_tight_and_no_with_the_working_and_nothing_saved(self):
        rows = [list(model.objects.order_by("pk").values()) for model in (BankAccount, get_user_model())]
        tight = self.ask("Can I buy a ₹2.5 lakh bike in 3 months?")
        self.assertEqual((tight["grounding"], tight["scenario"]), ("canonical_affordability_later", True))
        answer = tight["answer"]
        self.assertIn("You hold ₹1,50,000 in your bank accounts [canonical-finance].", answer)
        self.assertIn("income ₹80,000 minus essential costs ₹20,000 (rent, EMIs and day-to-day) minus savings goals ₹0 leaves ₹60,000", answer)
        self.assertIn("₹1,50,000 + 3 × ₹60,000 = ₹3,30,000", answer)
        self.assertIn("After paying ₹2,50,000 you would have ₹80,000; a safe cushion is 6 months (₹1,20,000)", answer)
        self.assertIn("Tight:", answer)
        self.assertIn("Yes:", self.ask("Can I buy a 2.5 lakh bike in 6 months?")["answer"])
        self.assertIn("No:", self.ask("can I afford 5 lakh next month?")["answer"])
        self.assertIn("nothing is saved or changed", answer)
        self.assertEqual(rows, [list(model.objects.order_by("pk").values()) for model in (BankAccount, get_user_model())])

    def test_savings_goals_are_set_aside_and_unknown_income_is_not_zero(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.budgets.models import SavingsGoal
        from apps.budgets.money import goal_progress
        today = timezone.localdate()
        goal = SavingsGoal.objects.create(user=self.user, name="Trip", target_amount=Decimal("120000"), saved_amount=Decimal("0"),
                                          currency="INR", target_date=today + timedelta(days=400))
        needed = goal_progress(goal.target_amount, goal.saved_amount, goal.target_date, today)["monthly_needed"]
        self.assertIn(f"minus savings goals {rupee_text(needed)} leaves {rupee_text(Decimal('60000') - needed)}",
                      self.ask("Can I buy a 2.5 lakh bike in 3 months?")["answer"])
        get_user_model().objects.filter(pk=self.user.pk).update(monthly_income=0); self.user.refresh_from_db()
        answer = self.ask("Can I buy a 2.5 lakh bike in 3 months?")["answer"]
        self.assertIn("ALFRED needs your monthly income", answer)
        self.assertNotIn("Yes:", answer); self.assertNotIn("No:", answer)


class CardDebtTests(TestCase):
    """What is owed on cards is not money to spend (2026-12-29: ₹10 lakh in the bank and ₹9 lakh on a card "fitted" a ₹5 lakh car)."""
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user("afford-card-synthetic", rent_or_emi="20000", country="India", monthly_income="80000")
        BankAccount.objects.create(user=self.user, account_number="SYN-B", currency="INR", current_balance="1000000.00")
        self.card = self.owe(user=self.user, account_number="SYN-CARD-4321", nickname="Synthetic Card", current_balance="-900000.00")

    def owe(self, **fields):
        return BankAccount.objects.create(**{"account_type": "credit", "currency": "INR", **fields})

    def ask(self, text):
        cache.clear()
        return hybrid_answer(None, self.user, text)["answer"]

    def test_now(self):
        answer = self.ask("Can I afford a 5 lakh car?")
        self.assertIn("You hold ₹10,00,000 in your bank accounts [canonical-finance]. You owe ₹9,00,000 on cards, so ₹1,00,000 is free to use.", answer)
        self.assertNotIn("fits", answer)
        self.assertIn("more than that", answer)
        BankAccount.objects.filter(pk=self.card.pk).update(current_balance="100000.00")  # saved with either sign; the liabilities count its size
        self.assertIn("₹9,00,000 is free to use", self.ask("Can I afford a 5 lakh car?"))
        self.assertIn("this fits", self.ask("Can I afford a 5 lakh car?"))

    def test_by_a_date(self):
        answer = self.ask("Can I buy a 5 lakh car in 2 months?")
        self.assertIn("₹1,00,000 + 2 × ₹60,000 = ₹2,20,000", answer)
        self.assertIn("No:", answer)

    def test_an_unknown_card_balance_is_said_and_never_fits(self):
        BankAccount.objects.filter(pk=self.card.pk).update(current_balance=None)
        for text in ("Can I afford a 50000 phone?", "Can I buy a 50000 phone in 2 months?"):
            with self.subTest(text=text):
                answer = self.ask(text)
                self.assertIn("does not know what you owe on Synthetic Card", answer)
                self.assertNotIn("this fits", answer)
                self.assertNotIn("Yes:", answer)

    def test_closed_foreign_and_other_peoples_cards_are_not_taken_off(self):
        BankAccount.objects.filter(pk=self.card.pk).update(is_active=False)
        self.owe(user=self.user, account_number="SYN-CARD-USD", currency="USD", current_balance="-500.00")
        self.owe(user=get_user_model().objects.create_user("afford-card-other"), account_number="SYN-CARD-O", current_balance="-900000.00")
        answer = self.ask("Can I afford a 5 lakh car?")
        self.assertIn("this fits", answer)
        self.assertNotIn("You owe ₹", answer)
        self.assertIn("You also owe USD 500.00 on cards in other currencies; that is not taken off here", answer)
        self.assertNotIn("You also hold USD", answer)  # a debt is not money held

    def test_an_overdrawn_account_is_owed_too(self):
        BankAccount.objects.filter(pk=self.card.pk).update(account_type="current")
        self.assertIn("You owe ₹9,00,000 on overdrawn accounts", self.ask("Can I afford a 5 lakh car?"))
