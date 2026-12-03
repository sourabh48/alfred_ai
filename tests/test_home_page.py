"""Home: plain figures from the canonical baseline, first-run steps and a read-only attention list."""
import os
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from apps.budgets.models import Budget
from apps.career.models import CareerProfile
from apps.expenses.models import BankAccount, Expense


class HomePageTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("synthetic-home", password="synthetic-pass-123")
        self.client.force_login(self.user)

    def home(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        return response

    def test_new_account_sees_what_to_add_instead_of_zero_figures(self):
        CareerProfile.objects.create(user=self.user, role="Profile pending", experience_years=0, skills="")  # Career's placeholder
        response = self.home()
        self.assertEqual([tile["amount"] for tile in response.context["glance"]], [None, None, None, None])
        self.assertContains(response, "Not added yet", count=4)
        self.assertContains(response, "Get started: 0 of 6 done")
        self.assertEqual([item["action"] for item in response.context["attention"]], ["Add key", "Sign-in settings"])  # this account manages ALFRED

    def test_missing_keys_are_asked_for_only_while_missing_and_maps_from_everyone(self):
        keys = {"TRAVEL_GOOGLE_MAPS_API_KEY": "synthetic-google", "ALFRED_GOOGLE_CLIENT_ID": "synthetic-id", "ALFRED_GOOGLE_CLIENT_SECRET": "synthetic-secret"}
        # Once sign-in is set up, only provider-verified people get in (owner decision 2026-11-19).
        self.user.email_identities.create(provider="google", subject="g-home-1", email="home1@example.org")
        with patch.dict(os.environ, keys):
            calm = self.home()
            self.assertEqual(calm.context["attention"], [])
            self.assertContains(calm, "Nothing needs you right now.")  # UI2-003: the section stays first, saying so
        other = get_user_model().objects.create_user("synthetic-home-2", password="synthetic-pass-123")
        other.email_identities.create(provider="google", subject="g-home-2", email="home2@example.org")
        self.client.force_login(other)
        # Every person may add their own Maps key (owner decision 2026-11-19); sign-in setup is asked only of the manager.
        page = self.home().content.decode()
        self.assertIn("Add your Google Maps Platform key", page)
        self.assertNotIn("Sign-in is not set up", page)
        with patch.dict(os.environ, {"ALFRED_DATA_DIR": self.enterContext(TemporaryDirectory(prefix="alfred-home-keys-synthetic-"))}):
            from alfred_ai.services import personal_keys
            personal_keys.save(other, {"TRAVEL_GOOGLE_MAPS_API_KEY": "synthetic-own-maps-key"})
            self.assertNotContains(self.home(), "Add your Google Maps Platform key")

    def test_figures_are_the_canonical_ones_and_reading_home_writes_nothing(self):
        self.user.monthly_income, self.user.monthly_income_basis = 100000, "monthly"
        self.user.save()
        today = timezone.localdate()
        account = BankAccount.objects.create(user=self.user, account_number="SYNHOME01", account_type="savings", current_balance="150000.00", currency="INR")
        BankAccount.objects.create(user=self.user, account_number="SYNHOME02", account_type="credit", current_balance="-30000.00", currency="INR")
        Expense.objects.create(user=self.user, bank_account=account, amount="12000.50", category="Groceries", transaction_date=today,
                               direction="debit", currency="INR")
        Budget.objects.create(user=self.user, month=today.strftime("%b %Y"), base_budget="10000.00", inflation_adjusted="10000.00", currency="INR")
        before = [list(model.objects.values()) for model in (BankAccount, Expense, Budget)]
        response = self.home()
        amounts = [tile["amount"] for tile in response.context["glance"]]
        self.assertEqual(amounts, [150000.0, 30000.0, 12000.5, 87999.5])  # 100,000 - 0 EMI - 12,000.50
        attention = response.context["attention"]
        self.assertEqual([(item["tone"], item["spent"], item["limit"]) for item in attention if "spent" in item],
                         [("danger", 12000.5, 10000)])
        self.assertContains(response, "over this month&#x27;s budget")
        # The spoken briefing reads the same figures and notices the page shows.
        briefing = response.context["briefing"]
        self.assertIn("Money in your bank accounts: ₹1,50,000.00.", briefing)
        self.assertIn("You have spent ₹12,000.50 of ₹10,000.00: over this month's budget.", briefing)
        self.assertContains(response, 'id="homeBriefingText"')
        self.assertEqual([list(model.objects.values()) for model in (BankAccount, Expense, Budget)], before)

    def test_briefing_names_the_next_trip_and_skips_past_or_cancelled_ones(self):
        from datetime import timedelta
        from apps.mobility.models import TravelPlan
        today = timezone.localdate()
        TravelPlan.objects.create(user=self.user, title="Synthetic Old Ride", start_date=today - timedelta(days=3), status="planned")
        TravelPlan.objects.create(user=self.user, title="Synthetic Dropped Trip", start_date=today + timedelta(days=2), status="cancelled")
        TravelPlan.objects.create(user=self.user, title="Synthetic Hills", start_date=today + timedelta(days=9), status="planned")
        briefing = self.home().context["briefing"]
        self.assertIn(f"Your next trip, Synthetic Hills, starts on {today + timedelta(days=9):%A %d %B}.", briefing)
        self.assertNotIn("Old Ride", briefing); self.assertNotIn("Dropped", briefing)
        self.assertNotIn("₹", briefing)  # nothing added yet: no figure is read out as zero

    def test_budget_in_another_currency_is_not_compared_in_rupees(self):
        today = timezone.localdate()
        Budget.objects.create(user=self.user, month=today.strftime("%b %Y"), base_budget="1.00", inflation_adjusted="1.00", currency="USD")
        self.assertEqual([item for item in self.home().context["attention"] if "spent" in item], [])

    def test_ui2_003_home_is_ordered_attention_money_due_goals_reminders_and_the_score_sits_in_details(self):
        from datetime import timedelta
        from apps.budgets.models import SavingsGoal
        from apps.loans.models import Loan
        from apps.mobility.models import BikeDocument
        today = timezone.localdate()
        start = today - timedelta(days=50)  # its next instalment falls on this day of the month: within 30 days
        Loan.objects.create(user=self.user, loan_type="personal", lender="Synthetic Lender", principal="120000.00", interest_rate=10,
                            emi="10000.00", tenure_months=12, start_date=start, currency="INR")
        SavingsGoal.objects.create(user=self.user, name="Synthetic Bike Fund", target_amount="50000.00", saved_amount="12500.00",
                                   target_date=today + timedelta(days=200), currency="INR")
        BikeDocument.objects.create(user=self.user, bike_name="Synthetic Bike", document_type="puc", expiry_date=today + timedelta(days=10))
        page = self.home()
        html = page.content.decode()
        order = ["homeAttentionTitle", "homeGlanceTitle", "homeComingUpTitle", "homeGoalsTitle", "homeRemindersTitle", "taskBotsTitle", "healthScoreRing"]
        positions = [html.index(f'id="{name}"') for name in order]
        self.assertEqual(positions, sorted(positions))
        self.assertGreater(html.index('id="healthScoreRing"'), html.index(">Details</h2>"))  # the score is detail, not the headline
        self.assertEqual(len(page.context["coming_up"]), 1)
        self.assertIn("EMI ₹10,000.00 to", page.context["coming_up"][0]["title"])
        goal = page.context["goals"][0]
        self.assertEqual((goal["percent"], goal["saved"], goal["target"]), (25, "₹12,500.00", "₹50,000.00"))
        self.assertContains(page, "25.0% saved")
        self.assertEqual([item["title"] for item in page.context["reminders"]], [f"Synthetic Bike PUC expires {today + timedelta(days=10):%d %b %Y}"])

    def test_ui2_003_empty_sections_say_so_instead_of_showing_zeros(self):
        page = self.home()
        for text in ("No loan instalments due in the next 30 days.", "No savings goals yet.", "No vehicle papers, trip steps or job follow-ups due soon."):
            self.assertContains(page, text)

    def test_home_opens_when_the_private_vault_cannot_be_read_and_says_reminders_are_unknown(self):
        from apps.ml_engine.services.memory_key import MemoryStorageUnavailable

        with patch("apps.ml_engine.services.chat_reminders.listing_raw",
                   side_effect=MemoryStorageUnavailable("Private memory requires Windows user-bound key protection.")):
            response = self.home()
        self.assertEqual(response.context["reminders"][0]["id"], "reminder:unreadable")
        self.assertContains(response, "Your chat reminders could not be read")
