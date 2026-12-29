"""APP2-001: common personal questions are answered from ALFRED's own figures with no model, on synthetic records only."""
import statistics
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model

from apps.expenses.services.financial_intelligence import resolve_canonical_financial_baseline
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from alfred_ai.services.currency import money_text
from apps.budgets.models import SavingsGoal
from apps.budgets.services.budget_intelligence import plan_spend_by_category
from apps.expenses.models import BankAccount, Expense
from apps.loans.models import Loan
from apps.ml_engine.services.canonical_evidence import baseline_source
from apps.ml_engine.services.hybrid_intelligence import hybrid_answer
from apps.ml_engine.services.instant_answers import instant_answer, intent
from apps.ml_engine.services.persistent_memory import MemoryStore
from tests.test_persistent_memory import SyntheticEmbeddings


class IntentTests(SimpleTestCase):
    def test_plain_personal_questions_are_recognised_and_reasoning_goes_to_the_model(self):
        cases = {
            "How much did I spend this month?": "month_spend", "spending on food this month": "month_spend",
            "How much did I spend this week?": "month_spend", "food spend this week?": "month_spend",
            "What's my bank balance?": "cash", "how much cash do I have": "cash", "What is my net worth?": "net_worth",
            "When is my next EMI?": "next_emi", "total EMIs": "emi_total", "Any bills due this week?": "bills_due",
            "How much do I owe?": "owed", "loan outstanding": "owed", "my monthly income": "income",
            "How are my savings goals doing?": "goals", "next trip status": "trip", "how much budget is left": "budget",
        }
        for question, kind in cases.items():
            self.assertEqual(intent(question), kind, question)
        for question in ("Why did my spending go up this month?", "Should I prepay my loan?", "Compare my spend vs last month",
                         "How much did I spend?", "Can I afford a 30000 phone?", "Tell me a joke", "What is the repo rate?",
                         "Forecast my net worth", "what did I save about my trip", "Show statement period and current balance",
                         "How many months are left in this year?", "x" * 121, None):
            self.assertIsNone(intent(question), question)
        # Audit V10: these got "Your EMIs come to ..." and never said how many were left.
        for question in ("How many months are left on my loan, and what is the EMI?", "How many EMIs are left on my loan?",
                         "How many months are left on my loan?", "emis remaining"):
            self.assertEqual(intent(question), "emis_left", question)


class InstantAnswerTests(TestCase):
    def setUp(self):
        cache.clear()
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-instant-synthetic-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault"), ALFRED_MEMORY_MOCK_REASONING=False))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        self.store = MemoryStore(root / "vault")
        self.today = timezone.localdate()
        users = get_user_model().objects
        self.user = users.create_user("instant-synthetic", country="India")
        self.other = users.create_user("instant-other", country="India")
        BankAccount.objects.create(user=self.user, account_number="SYN-1", currency="INR", current_balance="150000.00")
        start = self.today.replace(day=1)
        for amount, category in (("1200.50", "food"), ("800.00", "travel"), ("99.50", "food")):
            Expense.objects.create(user=self.user, amount=Decimal(amount), category=category, currency="INR",
                                   transaction_date=start, description="Synthetic spend")
        Expense.objects.create(user=self.other, amount=Decimal("5000"), category="food", currency="INR",
                               transaction_date=start, description="Someone else's spend")
        Loan.objects.create(user=self.user, lender="Synthetic Bank", principal=Decimal("100000"), interest_rate=9.5,
                            emi=Decimal("4321.00"), currency="INR", start_date=(self.today + timedelta(days=3)).replace(year=self.today.year - 1))
        SavingsGoal.objects.create(user=self.user, name="Bike", target_amount=Decimal("250000"), saved_amount=Decimal("50000"), currency="INR")

    def ask(self, text):
        cache.clear()
        with patch("apps.ml_engine.services.hybrid_intelligence.OllamaReasoner", side_effect=AssertionError("no model")):
            return hybrid_answer(self.store, self.user, text)

    def test_figures_equal_the_services_the_pages_use_and_are_cited(self):
        spent = plan_spend_by_category(self.user, "INR", self.today.replace(day=1), self.today)
        result = self.ask("How much did I spend this month?")
        self.assertEqual((result["provider"], result["grounding"]), ("local_evidence", "instant_month_spend"))
        self.assertIn(f"You have spent {money_text(sum(spent.values()), 'INR')} this month", result["answer"])
        self.assertIn("Food ₹1,300.00", result["answer"])  # 1200.50 + 99.50; the other person's 5000 is not counted
        self.assertIn("[month-spend]", result["answer"])
        self.assertIn("Travel ₹800.00 [month-spend]", self.ask("spending on travel this month")["answer"])
        cash = baseline_source(self.user)["data"]["amounts"]["liquid_cash"]["amount"]
        self.assertIn(f"You hold {money_text(Decimal(str(cash)), 'INR')} in your bank accounts [canonical-finance].",
                      self.ask("What's my bank balance?")["answer"])
        self.assertIn("EMI ₹4,321.00 to Synthetic Bank", self.ask("When is my next EMI?")["answer"])
        self.assertIn("Bike: ₹50,000.00 of ₹2,50,000.00 (20.0%)", self.ask("my savings goals")["answer"])
        self.assertIn("No saved trip is coming up", self.ask("next trip status")["answer"])
        self.assertEqual(self.ask("my monthly income")["sources"][0]["ref"], "canonical-finance")
        # Audit V8 (2026-12-09): net worth equals Home's, and a loan in another currency stays apart, as on Home.
        Loan.objects.create(user=self.user, lender="Synthetic US Bank", principal=Decimal("9000"), interest_rate=7,
                            emi=Decimal("300.00"), currency="USD", start_date=self.today, remaining_balance=Decimal("8000"))
        cache.clear()
        home = resolve_canonical_financial_baseline(self.user, fresh=True)["decimal_amounts"]["net_worth"]
        worth = self.ask("What is my net worth?")
        self.assertEqual(worth["sources"][0]["ref"], "home-balance-sheet")
        self.assertIn(f"Your net worth is {money_text(Decimal(home), 'INR')} [home-balance-sheet].", worth["answer"])
        self.assertIn("in other currencies are kept apart", worth["answer"])
        self.assertIn("does not know your monthly income yet", self.ask("my monthly income")["answer"])  # unknown, not zero

    def test_a_category_or_shop_over_a_period_is_summed_from_the_records(self):
        # Audit V9 (2026-12-09): these got no sources and the model refused.
        old = self.today - timedelta(days=60)
        Expense.objects.create(user=self.user, amount=Decimal("320.00"), category="food", currency="INR", merchant="Swiggy",
                               transaction_date=old, description="Synthetic order")
        Expense.objects.create(user=self.user, amount=Decimal("150.00"), category="food", currency="INR", merchant="Swiggy",
                               transaction_date=self.today.replace(day=1), description="Synthetic order")
        Expense.objects.create(user=self.user, amount=Decimal("900.00"), category="food", currency="INR",
                               transaction_date=self.today - timedelta(days=200), description="Older than three months")
        self.assertEqual(intent("How much did I spend on food in the last 3 months?"), "spend_range")
        self.assertEqual(intent("What did I spend at Swiggy?"), "spend_range")
        self.assertIsNone(intent("Why did I spend more at Swiggy?"))
        food = self.ask("How much did I spend on food in the last 3 months?")
        self.assertEqual(food["grounding"], "instant_spend_range")
        self.assertIn("Food ₹1,770.00 [spend-range]", food["answer"])  # 1200.50 + 99.50 + 320 + 150; the 900 is too old
        swiggy = self.ask("What did I spend at Swiggy?")
        self.assertIn("You spent ₹470.00 at Swiggy", swiggy["answer"])  # every record: 320 + 150
        self.assertEqual(swiggy["sources"][0]["data"]["merchant"], "Swiggy")

    def test_emis_left_come_from_each_reviewed_loan_with_no_model(self):
        # Audit V10: the phone asks in the general scope, where the model had no loan records and said they were unavailable.
        loan = Loan.objects.get(user=self.user, lender="Synthetic Bank")
        Loan.objects.create(user=self.user, lender="Unreviewed Bank", principal=Decimal("5000"), interest_rate=9, emi=Decimal("500"),
                            currency="INR", start_date=self.today, verification_status="needs_review")
        Loan.objects.create(user=self.other, lender="Someone Else's Bank", principal=Decimal("5000"), interest_rate=9,
                            emi=Decimal("500"), currency="INR", start_date=self.today)
        from apps.expenses.services.financial_intelligence import _serialize_loans
        page = _serialize_loans([loan], self.today)[0]  # the row the Loans table shows (in-app check found 9 vs the page's 11)
        for question in ("How many EMIs are left on my loan?", "How many months are left on my loan, and what is the EMI?"):
            result = self.ask(question)
            self.assertEqual(result["grounding"], "instant_emis_left", question)
            self.assertIn(f"Loan from Synthetic Bank: {page['months_remaining']} EMIs left, ₹4,321.00 a month [loans].",
                          result["answer"])
            self.assertNotIn("Loan loan", result["answer"])
            self.assertIn("1 loan is waiting for your review on Loans and not counted.", result["answer"])
            self.assertNotIn("Unreviewed", result["answer"])
            self.assertNotIn("Someone Else", result["answer"])
        Loan.objects.filter(user=self.user).update(verification_status="needs_review")
        self.assertIn("no active reviewed loan", self.ask("How many EMIs are left?")["answer"])

    def test_this_week_counts_monday_to_today_only(self):
        monday = self.today - timedelta(days=self.today.weekday())
        Expense.objects.create(user=self.user, amount=Decimal("250.25"), category="fuel", currency="INR",
                               transaction_date=monday, description="Synthetic spend this week")
        Expense.objects.create(user=self.user, amount=Decimal("7000"), category="fuel", currency="INR",
                               transaction_date=monday - timedelta(days=1), description="Synthetic spend last week")
        spent = plan_spend_by_category(self.user, "INR", monday, self.today)
        result = self.ask("How much did I spend this week?")
        self.assertEqual((result["grounding"], result["sources"][0]["ref"]), ("instant_week_spend", "week-spend"))
        self.assertEqual(result["sources"][0]["data"]["from"], monday.isoformat())
        self.assertIn(f"You have spent {money_text(sum(spent.values()), 'INR')} this week ({monday:%d %b} to {self.today:%d %b})",
                      result["answer"])
        self.assertIn("Fuel ₹250.25 [week-spend]", self.ask("fuel spend this week?")["answer"])  # last Sunday's 7000 is not counted

    def test_today_counts_today_only(self):
        for day, amount in ((self.today, "99.50"), (self.today - timedelta(days=1), "7000")):
            Expense.objects.create(user=self.user, amount=Decimal(amount), category="fuel", currency="INR", transaction_date=day, description="Synthetic fuel")
        result = self.ask("How much did I spend on fuel today?")
        self.assertEqual(result["grounding"], "instant_day_spend")
        self.assertIn("Fuel ₹99.50 [day-spend]", result["answer"])

    def test_median_answer_is_under_a_second(self):
        questions = ("How much did I spend this month?", "What's my bank balance?", "When is my next EMI?",
                     "Any bills due this week?", "my savings goals", "next trip status", "how much budget is left")
        took = []
        for question in questions:
            started = time.monotonic(); self.ask(question); took.append(time.monotonic() - started)
        self.assertLess(statistics.median(took), 1.0)

    def test_other_questions_still_reach_the_model(self):
        class Model:
            def reason(self, payload, **_):
                return "A model answer."
        cache.clear()
        result = hybrid_answer(self.store, self.user, "Why did my spending go up this month?", local=Model())
        self.assertEqual((result["provider"], result["answer"]), ("ollama", "A model answer."))


class CalendarAndTaxTests(SimpleTestCase):
    """APP2-009 on qwen3.5:9b (2026-12-04) got weekdays, day counts and slab tax wrong; these come from the calendar and
    ALFRED's dated tax rules instead, with no model and no records."""
    today = date(2026, 12, 4)  # a Friday

    def answer(self, query):
        result = instant_answer(None, query, today=self.today)
        return result and result["answer"]

    def test_dates_are_counted_not_guessed(self):
        self.assertEqual(self.answer("What is today's date?"), f"Today is Friday 4 December 2026 ({settings.TIME_ZONE}).")
        self.assertEqual(self.answer("What day of the week is 13 December 2026?"), "13 December 2026 is a Sunday.")
        self.assertEqual(self.answer("what day was 1st Dec 2026"), "1 December 2026 was a Tuesday.")
        self.assertEqual(self.answer("How many days until Jan 13?"),  # no year: the next 13 January
                         "40 days from today (Friday 4 December 2026) to Wednesday 13 January 2027.")
        self.assertEqual(self.answer("days left until 2026-12-05"), "1 day from today (Friday 4 December 2026) to Saturday 5 December 2026.")
        self.assertEqual(self.answer("How many days until 4 December 2026?"), "That is today.")
        self.assertTrue(self.answer("Is 6 December 2026 in this week?").startswith("Yes: this week runs from Monday 30 November"))
        self.assertTrue(self.answer("Is 7 December 2026 in this week?").startswith("No:"))
        self.assertIsNone(self.answer("What day is 31 February 2027?"))  # impossible: the model explains
        self.assertEqual(intent("How many days until my EMI?"), "next_emi")  # no date written: the loans answer it

    def test_time_to_a_savings_target_is_counted_not_guessed(self):
        # alfred-q35b got these right 2-5 times in 8 (2026-12-17)
        self.assertEqual(self.answer("I have ₹4,000 saved and add ₹1,500 every week. How many weeks until I have ₹50,000?"),
                         "31 weeks: ₹46,000 is still needed, and ₹1,500 a week for 31 weeks takes ₹4,000 to ₹50,500, which reaches ₹50,000.")
        self.assertTrue(self.answer("i have rs 10000 and save 5000 a month, how long before i have 25000?").startswith("3 months:"))
        self.assertEqual(self.answer("I have ₹60,000 and add ₹500 each week. How many weeks to reach ₹50,000?"),
                         "No more weeks needed: you already have ₹60,000 of the ₹50,000.")
        self.assertIsNone(self.answer("I have ₹4,000 and add ₹0 every week. How many weeks until I have ₹5,000?"))

    def test_ages_and_spans_between_two_dates_are_counted_not_guessed(self):
        # The trained 4B answered "220 years" for someone born in 2007 (2026-12-13).
        self.assertEqual(self.answer("Someone was born on 05 July 2007. How old are they on 10 February 2026?"),
                         "18 years old on 10 February 2026 (18 years, 7 months and 5 days after being born on 5 July 2007).")
        self.assertEqual(self.answer("I was born on 4 December 1990, how old am I?"),
                         "36 years old today (36 years, 0 months and 0 days after being born on 4 December 1990).")
        self.assertTrue(self.answer("born 31 January 2000, how old on 29 February 2024?").startswith(
            "24 years old on 29 February 2024 (24 years, 0 months and 29 days"))
        self.assertIsNone(self.answer("How old will I be on 5 May 2027?"))  # no birth date written: the model asks
        self.assertEqual(self.answer("How many days from 3 March 2026 to 17 March 2026?"),
                         "14 days (2 weeks and 0 days) from Tuesday 3 March 2026 to Tuesday 17 March 2026.")
        self.assertEqual(self.answer("how many days between 2027-01-10 and 1 Dec 2026"),  # either order
                         "40 days (5 weeks and 5 days) from Tuesday 1 December 2026 to Sunday 10 January 2027.")
        from datetime import timedelta
        import random
        rng = random.Random(13)
        for _ in range(500):  # the whole-years rule against date arithmetic
            born = date(1950, 1, 1) + timedelta(days=rng.randrange(25000))
            on = born + timedelta(days=rng.randrange(30000))
            age = on.year - born.year - ((on.month, on.day) < (born.month, born.day))
            self.assertTrue(self.answer(f"Born on {born:%d %B %Y}. How old on {on:%d %B %Y}?").startswith(f"{age} years old"))

    def test_income_tax_is_the_tax_rules_estimate_with_its_assumptions(self):
        from apps.ml_engine.services.tax_policy import calculate_income_tax, default_financial_year
        year = default_financial_year(self.today)
        text = self.answer("How much income tax on 13 lakh salary?")
        self.assertIn(f"Estimated income tax: ₹26,000.00 for {year} under the new regime [tax-estimate]", text)  # marginal relief
        self.assertIn("Assumes a resident under 60 with no other deductions", text)
        for query, income, regime in (("income tax for FY 2026-27 on ₹18,00,000", 1800000, "new"), ("tax on 26 LPA", 2600000, "new"),
                                      ("income tax on 1 crore salary old regime", 10000000, "old")):
            final = calculate_income_tax(income, regime, financial_year=year)["final_tax"]
            self.assertIn(f"Estimated income tax: {money_text(final, 'INR')} for {year} under the {regime} regime", self.answer(query), query)
        result = instant_answer(None, "tax on 9 lakh", today=self.today)
        self.assertEqual((result["grounding"], result["sources"][0]["url"]), ("instant_income_tax", "/tax-optimizer/"))

    def test_other_questions_keep_their_own_route(self):
        for question, kind in (("what is today's spend?", "month_spend"), ("what day is my next trip?", "trip"),
                               ("tax on 3 lakh long-term gain on shares", None), ("how much income tax did I pay", None),
                               ("income tax for a senior citizen on 9 lakh", None)):
            self.assertEqual(intent(question), kind, question)
