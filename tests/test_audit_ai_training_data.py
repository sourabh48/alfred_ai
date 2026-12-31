"""AI-30, AI-31: the small shared models learn only from people who said yes, and are tested on later records than they learned from."""
from datetime import date, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.behavioral.models import BehavioralSignal
from apps.expenses.models import Expense
from apps.ml_engine.data_extractors.user_behavior import load_behavior_data
from apps.ml_engine.data_extractors.user_expenses import load_user_expense_history
from apps.ml_engine.data_extractors.user_profile import load_user_profiles
from apps.ml_engine.training import train_service_cost
from apps.mobility.models import BikeProfile, BikeServiceRecord


class TrainingDataTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.yes = users.create_user("synthetic-yes", ml_training_consent_granted=True)
        self.no = users.create_user("synthetic-no")

    def test_only_people_who_said_yes_are_learned_from(self):
        for user in (self.yes, self.no):
            Expense.objects.create(user=user, amount="100.00", currency="INR", classification="expense", category="food", direction="debit",
                                   transaction_date=date(2026, 3, 1), source="manual")
            BehavioralSignal.objects.create(user=user, stress_score=4, sleep_hours=7, work_hours=8)
        self.assertEqual(set(load_user_expense_history()["user_id"]), {self.yes.pk})
        self.assertEqual(set(load_behavior_data()["user_id"]), {self.yes.pk})
        self.assertEqual(set(load_user_profiles()["id"]), {self.yes.pk})

    def test_service_costs_are_tested_on_the_latest_quarter(self):
        # Two vehicles, ten visits each on alternate days, and the cost is the day number: 20 rows, so the last 5 days (16 to 20) are held back.
        for vehicle in (0, 1):
            bike = BikeProfile.objects.create(user=self.yes, display_name=f"Synthetic {vehicle}", model_name=f"SYN-{vehicle}")
            for visit in range(10):
                day = 1 + vehicle + 2 * visit
                BikeServiceRecord.objects.create(user=self.yes, bike_profile=bike, bike_name=bike.display_name, service_type="routine",
                    service_date=date(2026, 1, 1) + timedelta(days=day - 1), cost=day, currency="INR")
        learned = {}

        def fit(X, y):
            learned["costs"] = sorted(y)
            raise InterruptedError
        with patch.object(train_service_cost, "fit_linear_regression", fit), self.assertRaises(InterruptedError):
            train_service_cost.train_service_cost_model()
        self.assertEqual(learned["costs"], list(range(1, 16)))
