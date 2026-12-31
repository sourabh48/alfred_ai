import json
import os
import shutil
import tempfile
from datetime import timedelta
from io import StringIO
from importlib import import_module
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from alfred_private_storage import private_directory
from apps.behavioral.models import BehavioralSignal
from apps.expenses.models import Expense
from apps.ml_engine.auto_training import bootstrap_startup_training, should_bootstrap_training
from apps.ml_engine.runtime_control import grant_training_consent
from apps.ml_engine.models import AdaptiveModelState, AdaptiveTrainingRun, DocumentParserLearningMemory
from apps.ml_engine.training.orchestrator import run_training_cycle, training_health_snapshot
from apps.ml_engine.training.runtime import training_runtime_status
from apps.mobility.models import BikeProfile, BikeServiceRecord
from apps.relationship.models import RelationshipProfile


class _InMemoryModelRegistry:
    def __init__(self):
        self.registry = {}

    def update(self, model_name, version, metadata=None):
        self.registry[model_name] = {
            "version": version,
            "metadata": metadata or {},
        }


class TrainingSampleBootstrapCommandTests(TestCase):
    def test_bootstrap_training_samples_collects_supervised_minimums_idempotently(self):
        output = StringIO()
        call_command("bootstrap_training_samples", "--allow-non-debug", stdout=output)

        user_model = get_user_model()
        self.assertGreaterEqual(user_model.objects.filter(monthly_income__gt=0).count(), 8)
        self.assertGreaterEqual(Expense.objects.count(), 28)
        self.assertGreaterEqual(BehavioralSignal.objects.count(), 12)
        self.assertEqual(
            {1 if item.work_hours > 10 else 0 for item in BehavioralSignal.objects.all()},
            {0, 1},
        )
        self.assertGreaterEqual(DocumentParserLearningMemory.objects.count(), 12)
        self.assertGreaterEqual(self._parser_memory_class_count(), 2)
        self.assertGreaterEqual(RelationshipProfile.objects.filter(compatibility_score__gt=0).count(), 8)
        self.assertGreaterEqual(BikeServiceRecord.objects.filter(cost__gt=0).count(), 10)

        counts_after_first_run = {
            "income_users": user_model.objects.filter(monthly_income__gt=0).count(),
            "expenses": Expense.objects.count(),
            "behavioral": BehavioralSignal.objects.count(),
            "parser_memory": DocumentParserLearningMemory.objects.count(),
            "relationships": RelationshipProfile.objects.filter(compatibility_score__gt=0).count(),
            "services": BikeServiceRecord.objects.filter(cost__gt=0).count(),
        }
        call_command("bootstrap_training_samples", "--allow-non-debug", stdout=StringIO())
        self.assertEqual(
            counts_after_first_run,
            {
                "income_users": user_model.objects.filter(monthly_income__gt=0).count(),
                "expenses": Expense.objects.count(),
                "behavioral": BehavioralSignal.objects.count(),
                "parser_memory": DocumentParserLearningMemory.objects.count(),
                "relationships": RelationshipProfile.objects.filter(compatibility_score__gt=0).count(),
                "services": BikeServiceRecord.objects.filter(cost__gt=0).count(),
            },
        )
        self.assertIn("bootstrap complete", output.getvalue())

    def _parser_memory_class_count(self):
        labels = set()
        for item in DocumentParserLearningMemory.objects.all():
            success_weight = item.successful_count + item.retry_success_count + item.correction_count
            failure_weight = item.failed_count + item.retry_failure_count + item.review_count
            labels.add(1 if success_weight >= max(failure_weight, 1) else 0)
        return len(labels)


class MLTrainingOrchestratorTests(TestCase):
    def setUp(self):
        limits = self.enterContext(tempfile.TemporaryDirectory(prefix="alfred-ml-limits-"))
        private_directory(limits)
        self.enterContext(override_settings(ALFRED_ABUSE_THROTTLE_DIR=limits))
        self.artifact_root = Path(tempfile.mkdtemp(prefix="alfred-ml-tests-"))
        self.addCleanup(lambda: shutil.rmtree(self.artifact_root, ignore_errors=True))
        self.registry = _InMemoryModelRegistry()
        registry_patch = patch("apps.ml_engine.training.orchestrator.model_registry", self.registry)
        registry_patch.start()
        self.addCleanup(registry_patch.stop)
        for target, relative_path in [
            ("apps.ml_engine.training.train_salary.MODEL_PATH", "salary_model/model.pkl"),
            ("apps.ml_engine.training.train_expense_lstm.MODEL_PATH", "expense_lstm/model.pkl"),
            ("apps.ml_engine.training.train_burnout_rf.MODEL_PATH", "burnout_rf/model.pkl"),
            ("apps.ml_engine.training.train_risk_classifier.MODEL_PATH", "risk_classifier/model.pkl"),
            ("apps.ml_engine.training.train_parser_confidence.MODEL_PATH", "parser_confidence/model.pkl"),
            ("apps.ml_engine.training.train_relationship.MODEL_PATH", "relationship_model/model.pkl"),
            ("apps.ml_engine.training.train_service_cost.MODEL_PATH", "service_cost_predictor/model.pkl"),
        ]:
            module_name, attribute_name = target.rsplit(".", 1)
            path_patch = patch.object(import_module(module_name), attribute_name, str(self.artifact_root / relative_path))
            path_patch.start()
            self.addCleanup(path_patch.stop)

        user_model = get_user_model()
        self.user = user_model.objects.create_user(
            username="ml_primary",
            password="Pass12345!",
            monthly_income=92000,
            variable_income=14000,
            rent_or_emi=26000,
            city="Bengaluru",
        )
        for index in range(11):
            peer = user_model.objects.create_user(
                username=f"ml_user_{index}",
                password="Pass12345!",
                monthly_income=45000 + (index * 6500),
                variable_income=4000 + (index * 500),
                rent_or_emi=12000 + (index * 700),
                city=["Bengaluru", "Mumbai", "Pune", "Hyderabad"][index % 4],
            )
            RelationshipProfile.objects.create(
                user=peer,
                partner_name=f"Partner {index}",
                partner_financial_score=52 + (index * 3),
                partner_savings_habits=2 + (index % 4),
                compatibility_score=48 + (index * 4),
            )
        user_model.objects.update(ml_training_consent_granted=True)
        self.superuser = user_model.objects.create_superuser(
            username="ml_admin",
            password="Pass12345!",
            email="ml-admin@example.com",
        )

        for index in range(24):
            BehavioralSignal.objects.create(
                user=self.user,
                stress_score=4.0 + (index % 5),
                sleep_hours=5.5 + ((index + 1) % 3),
                work_hours=8.0 if index % 2 == 0 else 11.5,
            )

        for index in range(48):
            Expense.objects.create(
                user=self.user,
                amount=300 + (index * 17),
                classification="expense",
                category="food" if index % 3 == 0 else "fuel",
                payment_mode="UPI",
                merchant=f"Merchant {index % 7}",
                description=f"Expense {index}",
                raw_description=f"RAW {index}",
                transaction_date=f"2026-03-{(index % 28) + 1:02d}",
                direction="debit",
                source="manual",
            )

        for index in range(14):
            DocumentParserLearningMemory.objects.create(
                user=self.user,
                scope="statement_document" if index % 2 == 0 else "vehicle_document",
                file_extension=".pdf",
                detected_type="statement" if index % 2 == 0 else "invoice",
                template_signature=f"sig-{index}",
                field_signature=f"field-{index}",
                successful_count=3 + (index % 3) if index % 2 == 0 else 0,
                review_count=1,
                failed_count=0 if index % 2 == 0 else 3,
                correction_count=1 if index % 3 == 0 else 0,
                retry_success_count=1 if index % 2 == 0 else 0,
                retry_failure_count=0 if index % 2 == 0 else 2,
                average_confidence=0.78 if index % 2 == 0 else 0.26,
                observed_fields=["amount", "date", "merchant"] if index % 2 == 0 else ["document_number"],
                observed_keywords=["HDFC", "ACCOUNT"] if index % 2 == 0 else ["INVOICE"],
                accepted_field_hints=["amount", "date"] if index % 2 == 0 else ["document_number"],
                last_resolution="accepted_correction" if index % 3 == 0 else "still_needs_review",
            )

        bike = BikeProfile.objects.create(
            user=self.user,
            display_name="Hunter 350",
            make="Royal Enfield",
            model_name="Hunter 350",
            vehicle_type="motorcycle",
            bike_class="retro",
            engine_cc=349,
            expected_mileage_kmpl=36,
            is_primary=True,
        )
        for index in range(12):
            BikeServiceRecord.objects.create(
                user=self.user,
                bike_profile=bike,
                bike_name=bike.display_name,
                service_date=f"2026-02-{(index % 27) + 1:02d}",
                odometer_km=4200 + (index * 650),
                service_type="routine" if index % 4 else "repair",
                cost=1200 + (index * 145),
                service_center="Jagadamba Automobiles",
                parsed_payload={
                    "service_payload": {
                        "line_item_count": 2 + (index % 3),
                        "parts_items": [{"description": "Consumable"} for _ in range(1 + (index % 2))],
                        "labour_items": [{"description": "Labour"} for _ in range(1 + (index % 3))],
                    }
                },
            )

    def _assert_training_outcome(self, *, state, result_item, minimum_confidence: float, artifact_expected: bool):
        runtime_ready, _ = training_runtime_status()
        if runtime_ready:
            self.assertEqual(state.status, "ready")
            self.assertEqual(result_item["status"], "ready")
            self.assertGreaterEqual(state.confidence_estimate, minimum_confidence)
            if artifact_expected:
                self.assertTrue(Path(state.artifact_path).exists())
        else:
            self.assertEqual(result_item["status"], "skipped")
            self.assertEqual(state.status, "skipped")
            self.assertTrue(
                ("Scikit-learn runtime is unavailable" in result_item["notes"])
                or ("training is unavailable in this environment" in result_item["notes"])
            )

    def test_training_cycle_records_ready_states_for_supported_models(self):
        # Audit 2026-12-22: a run cut off by a crash stayed "training" for good.
        cut_off = AdaptiveTrainingRun.objects.create(model_key="burnout_rf", display_name="Synthetic", status="training")
        result = run_training_cycle(
            trigger="manual",
            force=True,
            model_keys=["salary_predictor", "expense_forecaster", "burnout_rf", "risk_classifier"],
        )

        self.assertEqual(result["status"], "completed")
        if training_runtime_status()[0]:
            cut_off.refresh_from_db()
            self.assertEqual((cut_off.status, cut_off.finished_at is None), ("failed", False))
        states = {item.model_key: item for item in AdaptiveModelState.objects.all()}
        results = {item["model_key"]: item for item in result["results"]}
        # The fixture's primary profile is an outlier: the salary fit (about 30% holdout error) is worse than
        # predicting the average (about 9%), so nothing is kept. The ready path is covered by BaselineGateTests.
        self.assertEqual(results["salary_predictor"]["status"], "skipped")
        self.assertIn("does not beat predicting the training average", results["salary_predictor"]["notes"])
        self.assertFalse(states["salary_predictor"].inference_ready)
        # This small fixture supports fitting other pilots, but does not meet
        # the forecaster's validation gate.
        self.assertEqual(states["expense_forecaster"].status, "skipped")
        self.assertEqual(results["expense_forecaster"]["status"], "skipped")
        self.assertFalse(states["expense_forecaster"].inference_ready)
        self._assert_training_outcome(
            state=states["burnout_rf"],
            result_item=results["burnout_rf"],
            minimum_confidence=20,
            artifact_expected=True,
        )
        self._assert_training_outcome(
            state=states["risk_classifier"],
            result_item=results["risk_classifier"],
            minimum_confidence=20,
            artifact_expected=True,
        )
        self.assertTrue(
            AdaptiveTrainingRun.objects.filter(
                model_key="risk_classifier",
                status="ready" if training_runtime_status()[0] else "skipped",
            ).exists()
        )

        snapshot = training_health_snapshot()
        self.assertGreaterEqual(snapshot["fitted_models"] + snapshot["skipped_models"], 4)
        self.assertEqual(snapshot["ready_models"], 0)
        self.assertGreaterEqual(snapshot["overall_progress"], 0)

    @override_settings(ALFRED_AUTO_TRAIN_ON_STARTUP=True)
    def test_should_bootstrap_training_respects_command_and_flag(self):
        self.assertFalse(should_bootstrap_training(["manage.py", "test"]))
        self.assertFalse(should_bootstrap_training(["manage.py", "migrate"]))
        self.assertFalse(should_bootstrap_training(["manage.py", "bootstrap_training_samples"]))
        with patch.dict(os.environ, {"RUN_MAIN": "true"}, clear=False):
            self.assertTrue(should_bootstrap_training(["manage.py", "runserver"]))
        with self.settings(ALFRED_AUTO_TRAIN_ON_STARTUP=False):
            self.assertFalse(should_bootstrap_training(["manage.py", "runserver"]))

    def test_parser_confidence_calibrator_trains_when_parser_memory_exists(self):
        result = run_training_cycle(
            trigger="manual",
            force=True,
            model_keys=["parser_confidence_calibrator"],
        )

        self.assertEqual(result["status"], "completed")
        state = AdaptiveModelState.objects.get(model_key="parser_confidence_calibrator")
        self._assert_training_outcome(
            state=state,
            result_item=result["results"][0],
            minimum_confidence=20,
            artifact_expected=True,
        )

    def test_relationship_model_trains_when_scored_profiles_exist(self):
        result = run_training_cycle(
            trigger="manual",
            force=True,
            model_keys=["relationship_model"],
        )

        self.assertEqual(result["status"], "completed")
        state = AdaptiveModelState.objects.get(model_key="relationship_model")
        self._assert_training_outcome(
            state=state,
            result_item=result["results"][0],
            minimum_confidence=18,
            artifact_expected=True,
        )

    def test_service_cost_predictor_trains_when_service_records_exist(self):
        result = run_training_cycle(
            trigger="manual",
            force=True,
            model_keys=["service_cost_predictor"],
        )

        self.assertEqual(result["status"], "completed")
        state = AdaptiveModelState.objects.get(model_key="service_cost_predictor")
        self._assert_training_outcome(
            state=state,
            result_item=result["results"][0],
            minimum_confidence=18,
            artifact_expected=True,
        )

    def test_training_health_snapshot_does_not_import_trainer_modules(self):
        with patch("apps.ml_engine.training.orchestrator.import_module", side_effect=AssertionError("trainer import not expected")):
            snapshot = training_health_snapshot()

        self.assertIn("overall_progress", snapshot)
        self.assertGreaterEqual(snapshot["total_models"], 1)
        self.assertIn("maturity", snapshot)
        self.assertGreaterEqual(snapshot["maturity"]["active_heuristic_fallbacks"], 1)
        first_model = snapshot["models"][0]
        self.assertIn("minimum_samples", first_model)
        self.assertIn("data_gap", first_model)
        self.assertIn("maturity_level", first_model)
        self.assertIn("fallback_mode", first_model)

    def test_training_health_snapshot_excludes_planned_rl_from_production_ready_counts(self):
        training_health_snapshot()
        now = timezone.now()
        rl_state = AdaptiveModelState.objects.get(model_key="rl_agent")
        rl_state.status = "ready"
        rl_state.confidence_estimate = 100.0
        rl_state.sample_count = 999
        rl_state.last_started_at = now - timedelta(minutes=10)
        rl_state.last_finished_at = now - timedelta(minutes=1)
        rl_state.next_refresh_due_at = now + timedelta(hours=24)
        rl_state.save()

        snapshot = training_health_snapshot()
        rl_model = next(item for item in snapshot["models"] if item["model_key"] == "rl_agent")

        self.assertEqual(snapshot["planned_models"], 1)
        self.assertEqual(snapshot["ready_models"], 0)
        self.assertEqual(snapshot["fresh_models"], 0)
        self.assertEqual(snapshot["supervised_ready_models"], 0)
        self.assertEqual(snapshot["supervised_fresh_models"], 0)
        self.assertEqual(snapshot["average_confidence"], 0.0)
        self.assertEqual(rl_model["maturity_level"], "planned")
        self.assertIn("excluded from production-ready ML", snapshot["summary"])

    def test_training_cycle_skips_when_trainer_import_is_blocked(self):
        with patch(
            "apps.ml_engine.training.orchestrator.import_module",
            side_effect=ImportError("DLL load failed while importing _libsvm: An Application Control policy has blocked this file."),
        ):
            result = run_training_cycle(
                trigger="manual",
                force=True,
                model_keys=["burnout_rf"],
            )

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["results"][0]["status"], "skipped")
        self.assertIn("Application Control policy has blocked this file", result["results"][0]["notes"])
        state = AdaptiveModelState.objects.get(model_key="burnout_rf")
        self.assertEqual(state.status, "skipped")
        self.assertTrue(
            AdaptiveTrainingRun.objects.filter(model_key="burnout_rf", status="skipped").exists()
        )

    @override_settings(ALFRED_AUTO_TRAIN_ON_STARTUP=True)
    def test_runtime_status_requires_superuser_approval_before_starting_up(self):
        self.client.force_login(self.superuser)

        initial = self.client.get("/api/ai/runtime-status/")
        self.assertEqual(initial.status_code, 200)
        self.assertEqual(initial.json()["setup_state"], "awaiting_approval")
        self.assertFalse(initial.json()["approval"]["granted"])

        approved = self.client.post(
            "/api/ai/runtime-control/",
            data=json.dumps({"action": "approve"}),
            content_type="application/json",
        )
        self.assertEqual(approved.status_code, 200)

        self.superuser.refresh_from_db()
        self.assertTrue(self.superuser.ml_training_consent_granted)
        refreshed = self.client.get("/api/ai/runtime-status/")
        self.assertEqual(refreshed.status_code, 200)
        self.assertTrue(refreshed.json()["approval"]["granted"])
        self.assertIn(refreshed.json()["setup_state"], {"ready", "runtime_blocked"})

    def test_bootstrap_startup_training_runs_only_after_superuser_approval(self):
        cache.clear()

        with patch("apps.ml_engine.auto_training.should_bootstrap_training", return_value=True), patch(
            "apps.ml_engine.auto_training.threading.Thread"
        ) as thread_cls:
            self.assertFalse(bootstrap_startup_training())
            thread_cls.assert_not_called()

            grant_training_consent(self.superuser)
            self.assertTrue(bootstrap_startup_training())
            thread_cls.assert_called_once()
            thread_cls.return_value.start.assert_called_once()


class BaselineGateTests(TestCase):
    """Synthetic service records from a known cost rule; shuffling the costs leaves nothing to learn."""

    def setUp(self):
        import random
        from datetime import date
        from decimal import Decimal
        artifacts = Path(tempfile.mkdtemp(prefix="alfred-ml-baseline-"))
        self.addCleanup(lambda: shutil.rmtree(artifacts, ignore_errors=True))
        self.enterContext(patch("apps.ml_engine.training.train_service_cost.MODEL_PATH", str(artifacts / "service_cost.pkl")))
        rng = random.Random(7)
        user = get_user_model().objects.create_user(username="synthetic-garage-owner", ml_training_consent_granted=True)
        rows = []
        for vehicle in range(4):
            profile = BikeProfile.objects.create(user=user, display_name=f"Synthetic bike {vehicle}", model_name=f"SYN-{vehicle}",
                                                 engine_cc=150 + 50 * vehicle, expected_mileage_kmpl=35)
            for visit in range(20):
                parts, labour = rng.randint(0, 6), rng.randint(1, 3)
                cost = (600 + 420 * parts + 280 * labour + 2.5 * profile.engine_cc) * rng.uniform(0.95, 1.05)
                rows.append(BikeServiceRecord(user=user, bike_profile=profile, bike_name=profile.display_name,
                    service_date=date(2023, 1 + visit % 12, 1 + vehicle), odometer_km=3000 * (visit + 1), service_type="routine",
                    cost=Decimal(f"{cost:.2f}"), currency="INR",
                    parsed_payload={"service_payload": {"parts_items": ["p"] * parts, "labour_items": ["l"] * labour}}))
        BikeServiceRecord.objects.bulk_create(rows)
        self.rng = rng

    def test_a_model_that_learns_the_cost_rule_is_kept_and_shuffled_costs_are_not(self):
        from apps.ml_engine.training.train_service_cost import train_service_cost_model
        learned = train_service_cost_model()
        self.assertEqual(learned["status"], "ready")
        self.assertGreater(learned["quality_score"], 80)
        records = list(BikeServiceRecord.objects.order_by("id"))
        costs = [record.cost for record in records]
        self.rng.shuffle(costs)
        for record, cost in zip(records, costs):
            record.cost = cost
        BikeServiceRecord.objects.bulk_update(records, ["cost"])
        shuffled = train_service_cost_model()
        self.assertEqual((shuffled["status"], shuffled["artifact_path"]), ("skipped", ""))
        self.assertIn("does not beat predicting the training average", shuffled["notes"])
