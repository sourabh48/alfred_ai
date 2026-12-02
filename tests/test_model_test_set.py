"""ASSIST2-009: ALFRED's synthetic model test set has 50 scored questions, reads no owner data and feeds the picker."""
import os
from datetime import date
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.test import TestCase

from apps.ml_engine.services import model_test_set as tests_set
from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable, OllamaEmbeddings

TODAY = date(2027, 3, 10)  # a Wednesday


class ModelTestSetTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-model-tests-synthetic-")))
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": str(self.root)}))

    def case(self, case_id):
        return next(case for case in tests_set.cases(TODAY) if case.id == case_id)

    def test_fifty_unique_cases_across_alfreds_kinds_built_without_reading_any_records(self):
        with self.assertNumQueries(0):
            cases = tests_set.cases(TODAY)
        self.assertEqual(len(cases), 50)
        self.assertEqual(len({case.id for case in cases}), 50)
        kinds = {}
        for case in cases:
            kinds[case.kind] = kinds.get(case.kind, 0) + 1
        self.assertEqual(kinds, {"money": 10, "tax": 8, "dates": 10, "trips": 6, "tools": 8, "citations": 8})
        self.assertTrue(all("Synthetic" in str(source) or source["classification"] in ("tax_policy", "read_tool")
                            for case in cases for source in case.sources))

    def test_checks_read_rupee_amounts_and_reject_wrong_ones(self):
        self.assertTrue(self.case("money-2").check("You pay ₹8,44,416 in total."))  # 23,456 x 36
        self.assertFalse(self.case("money-2").check("About ₹8.4 lakh."))
        self.assertTrue(self.case("money-6").check("15 months."))  # 2,55,000 / 17,500 rounds up to 15
        # New regime, 13 lakh salary: taxable 12.25 lakh; marginal relief leaves 25,000 + 4% cess.
        self.assertTrue(self.case("tax-2").check("Your tax is ₹26,000 including cess."))
        self.assertFalse(self.case("tax-2").check("Your tax is ₹66,300."))
        self.assertTrue(self.case("tax-5").check("₹25,000 before cess."))  # (3,25,000 - 1,25,000) x 12.5%
        self.assertTrue(self.case("date-4").check("It is a Friday."))  # 12 March 2027
        self.assertTrue(self.case("date-6").check("Yes, it is."))
        self.assertTrue(self.case("tool-3").check("travel.preferences."))
        self.assertFalse(self.case("tool-3").check("I would read travel.preferences"))
        self.assertTrue(self.case("cite-4").check("You need ₹3,85,000 more [goal-3]."))
        self.assertFalse(self.case("cite-4").check("You need ₹3,85,000 more."))

    def test_run_counts_every_case_and_a_silent_model_fails_instead_of_skipping(self):
        model = Mock(model="synthetic-model")
        model.reason.side_effect = lambda payload, **_: "15" if "whole months" in payload["query"] else "no idea"
        result = tests_set.run(model, today=TODAY)
        self.assertEqual((result["total"], result["model"]), (50, "synthetic-model"))
        self.assertIn("money-6", set(tests_set.cases(TODAY)[i].id for i in range(50)) - set(result["failed"]))
        self.assertEqual(sum(row["total"] for row in result["by_kind"].values()), 50)
        model.reason.side_effect = EmbeddingUnavailable("synthetic offline")
        self.assertEqual(tests_set.run(model, today=TODAY, limit=5)["passed"], 0)

    def test_scores_are_saved_and_shown_only_for_installed_models(self):
        tests_set.save({"model": "qwen3.5:4b", "passed": 41, "total": 50, "tested_at": "2027-03-10T09:00:00+05:30"})
        tests_set.save({"model": "gone:1b", "passed": 50, "total": 50, "tested_at": "2027-03-10T09:00:00+05:30"})
        tags = {"models": [{"name": "qwen3.5:4b"}, {"name": OllamaEmbeddings.model}]}
        owner = get_user_model().objects.create_superuser("synthetic-model-tests-owner", password="unused-synthetic-pass-1")
        self.client.force_login(owner)
        with patch.object(OllamaEmbeddings, "_request", return_value=tags):
            data = self.client.get("/api/settings/local-models/").json()
        self.assertEqual(data["scores"], {"qwen3.5:4b": {"passed": 41, "total": 50, "tested_at": "2027-03-10T09:00:00+05:30"}})

    def test_command_tests_only_installed_models(self):
        tags = {"models": [{"name": "qwen3.5:4b"}]}
        with patch.object(OllamaEmbeddings, "_request", return_value=tags):
            with self.assertRaises(CommandError):
                call_command("model_test_set", "missing:1b")
            with patch.object(tests_set, "run", return_value={"model": "qwen3.5:4b", "passed": 30, "total": 50, "seconds": 1.0,
                                                             "by_kind": {"money": {"passed": 5, "total": 10}}}) as run:
                out = StringIO()
                call_command("model_test_set", "qwen3.5:4b", stdout=out)
        self.assertEqual(run.call_args.args[0].model, "qwen3.5:4b")
        self.assertIn("qwen3.5:4b: 30/50", out.getvalue())
        self.assertEqual(tests_set.results()["qwen3.5:4b"]["passed"], 30)
