"""APP2-009: the proof scorecard adds 50 synthetic phone-style questions to ASSIST2-009's 50, times each answer, warns
when a model does worse than its last run, shows in Diagnostics, and compares Gemini only within the owner's policy and
daily allowance."""
import os
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.ml_engine.services import model_test_set as tests_set
from apps.ml_engine.services.memory_reasoning import configure_reasoning
from apps.ml_engine.services.persistent_memory import MemoryStore
from tests.test_persistent_memory import SyntheticEmbeddings

TODAY = date(2027, 3, 10)


class SyntheticGemini:
    name, model = "gemini", "gemini-synthetic"

    def __init__(self):
        self.asked = 0

    def budget(self, payload, max_output_tokens):
        return 1000, 1000

    def reason(self, payload, *, max_output_tokens, deadline):
        self.asked += 1
        return "no idea"


class ProofScorecardTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-proof-scorecard-synthetic-")))
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": str(self.root)}))
        self.owner = get_user_model().objects.create_superuser("synthetic-scorecard-owner", password="unused-synthetic-pass-1")

    def phone(self, number):
        return next(case for case in tests_set._phone_cases(TODAY) if case.id == f"phone-{number}")

    def test_fifty_phone_style_cases_are_checked_against_alfreds_own_arithmetic(self):
        with self.assertNumQueries(0):
            cases = tests_set._phone_cases(TODAY)
        self.assertEqual((len(cases), len({case.id for case in cases}), {case.kind for case in cases}), (50, 50, {"phone"}))
        self.assertTrue(self.phone(1).check("You spent ₹2,340.50 on food."))
        self.assertTrue(self.phone(11).check("No, you are within it."))
        self.assertTrue(self.phone(12).check("₹3,264.60 is left."))  # 12,000 - 8,735.40
        self.assertTrue(self.phone(14).check("You are ₹610 over."))  # eating out: 4,610 against 4,000
        self.assertTrue(self.phone(21).check("25%"))
        self.assertFalse(self.phone(21).check("About a third."))
        self.assertTrue(self.phone(31).check("In 4 days."))
        self.assertTrue(self.phone(41).check("Yes: food ₹2,340.50, fuel ₹1,800."))

    def test_a_run_times_each_answer_and_a_worse_run_shows_a_warning_in_diagnostics(self):
        model = Mock(model="synthetic-model")
        model.reason.side_effect = lambda payload, **_: "15" if "whole months" in payload["query"] else "Unsure."
        first = tests_set.run(model, today=TODAY, phone=True)
        self.assertEqual((first["total"], first["passed"], first["by_kind"]["phone"]["total"], first["not_sent"]), (100, 1, 50, []))
        self.assertGreaterEqual(first["median_seconds"], 0)  # timed per answer
        tests_set.save({**first, "passed": 60, "median_seconds": 1.0})
        tests_set.save({**first, "passed": 52, "median_seconds": 2.0, "tested_at": "2027-03-11T09:00:00+05:30"})
        row, = tests_set.scorecard()["rows"]
        self.assertEqual(row["warning"], f"Worse than the run on {first['tested_at'][:10]}: 8 fewer right answers; "
                                         "slower: 2.0 s per answer, was 1.0 s.")
        self.client.force_login(self.owner)
        page = self.client.get("/settings/diagnostics/").content.decode()
        self.assertIn("How good are its answers?", page)
        self.assertIn("52/100", page)
        self.assertIn("8 fewer right answers", page)
        tests_set.save({**first, "passed": 51, "total": 50})  # different questions: nothing to compare
        self.assertEqual(tests_set.scorecard()["rows"][0]["warning"], "")

    def test_the_gemini_comparison_needs_the_owners_policy_and_stays_within_the_daily_allowance(self):
        store = MemoryStore(self.root / "vault", embedder=SyntheticEmbeddings())
        gemini = SyntheticGemini()
        allowance = tests_set._Allowance(gemini, store, self.owner)
        off = tests_set.run(allowance, today=TODAY, limit=3)
        self.assertEqual((off["total"], len(off["not_sent"]), gemini.asked), (0, 3, 0))  # policy off: nothing sent
        configure_reasoning(store, self.owner, enabled=True, consent=True)
        with override_settings(ALFRED_MEMORY_REASONING_DAILY_TOKENS=2500, ALFRED_MEMORY_REASONING_DAILY_MICROUSD=40000):
            capped = tests_set.run(allowance, today=TODAY, limit=5)
        self.assertEqual((gemini.asked, capped["total"], len(capped["not_sent"])), (2, 2, 3))  # 2 x 1000 fit in 2500

    def test_diagnostics_starts_one_background_run_on_the_local_models(self):
        self.client.force_login(self.owner)
        with patch("threading.Thread") as thread:
            first = self.client.post("/settings/diagnostics/", {"action": "scorecard"}).content.decode()
            second = self.client.post("/settings/diagnostics/", {"action": "scorecard"}).content.decode()
        self.addCleanup(tests_set._scorecard.update, running=False)
        self.assertIn("Started. It asks 100 made-up questions", first)
        self.assertIn("already running", second)
        thread.assert_called_once()
        with patch("alfred_ai.services.local_models.installed", return_value=["synthetic-main:4b"]), \
                patch.object(tests_set, "run", return_value={"model": "synthetic-main:4b", "passed": 70, "total": 100}) as run, \
                override_settings(ALFRED_MEMORY_OLLAMA_MODEL="synthetic-main:4b", ALFRED_QUICK_OLLAMA_MODEL="missing:1b"):
            thread.call_args.kwargs["target"]()
        self.assertEqual(run.call_args.args[0].model, "synthetic-main:4b")
        self.assertTrue(run.call_args.kwargs["phone"])
        self.assertEqual(tests_set.results()["synthetic-main:4b"]["passed"], 70)
        self.assertFalse(tests_set._scorecard["running"])
