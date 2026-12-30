"""Which local model answers: promotion (AI-04, AI-22), both processes (AI-05) and the nightly examples (AI-06). No model runs."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from alfred_ai.services import local_models, ollama_keeper
from apps.ml_engine.services import model_test_set

OLD, NEW, MAIN = "alfred-old:latest", "alfred-brain:latest", "alfred-main:latest"
JOBS = ("ALFRED_MEMORY_OLLAMA_MODEL", "ALFRED_QUICK_OLLAMA_MODEL", "ALFRED_TRAVEL_READING_MODEL", "ALFRED_VISION_OLLAMA_MODEL")


class PromotionTests(SimpleTestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-audit-promote-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "artifacts" / "private-memory-v2"), **{job: OLD for job in JOBS}))
        self.status = root / "artifacts" / "brain-training" / "status.json"
        self.status.parent.mkdir(parents=True)
        self.saved, self.tests = {}, []

    def promote(self, new_passed, trips=None, save_error=None):
        self.status.write_text(json.dumps({"state": "ready", "model": "alfred-brain", **({"scores": {
            "current_model": OLD, "current_failed": 0.0, "new_failed": 0.0, **trips}} if trips else {})}), encoding="utf-8")
        return self.again(new_passed, save_error)

    def again(self, new_passed=95, save_error=None):
        def run(reasoner, phone):
            self.tests.append(reasoner.model)
            return {"model": reasoner.model, "passed": new_passed if reasoner.model == NEW else 90, "total": 100}

        def save(changes):
            if save_error:
                raise save_error
            self.saved = changes
        with patch.object(local_models, "installed", return_value=[MAIN, NEW, OLD]), patch.object(model_test_set, "run", side_effect=run), \
                patch.object(model_test_set, "save"), patch.object(local_models.online_services, "save", side_effect=save), \
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)), \
                patch.object(ollama_keeper, "_capabilities", return_value={"completion"}):
            return ollama_keeper.promote_brain()

    def test_one_model_for_every_job_is_replaced_in_every_job(self):
        self.assertEqual(self.promote(95), "promoted")
        self.assertEqual(self.saved, {job: MAIN for job in JOBS})
        self.assertEqual([getattr(settings, job) for job in JOBS], [MAIN] * 4)

    def test_a_failed_switch_is_written_down_and_the_tests_are_not_repeated(self):
        self.assertEqual(self.promote(95, save_error=PermissionError("made up")), "kept")
        self.assertEqual(self.tests, [OLD, NEW])
        result = json.loads(self.status.read_text(encoding="utf-8"))["promotion"]
        self.assertEqual((result["promoted"], result["failed"]), (False, "PermissionError"))
        self.assertEqual(self.again(), "nothing_new")
        self.assertEqual(self.tests, [OLD, NEW])

    def test_a_better_model_needs_a_clear_margin(self):
        self.assertEqual(self.promote(92), "kept")  # 92 against 90 is 2 more of 100: could be luck
        self.assertEqual(self.promote(90, trips={"held_back": 19, "current": 0.5, "new": 0.9}), "kept")  # 19 messages: too few
        self.assertEqual(self.promote(90, trips={"held_back": 50, "current": 0.5, "new": 0.52}), "kept")  # one more of 50
        self.assertEqual(self.saved, {})
        self.assertEqual(self.promote(93), "promoted")


class OtherProcessTests(SimpleTestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory(prefix="alfred-audit-choice-")))
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": str(folder)}))
        self.enterContext(patch.object(local_models, "_seen", [None]))
        self.enterContext(override_settings(ALFRED_MEMORY_OLLAMA_MODEL=OLD, ALFRED_LOCAL_AI_CONTEXT_BY_MODEL=""))
        self.file = folder / "config" / "local.env"
        self.file.parent.mkdir()

    def write(self, text, at):
        self.file.write_text(text, encoding="utf-8")
        os.utime(self.file, (at, at))

    def test_a_model_the_other_process_chose_is_used_without_a_restart(self):
        self.write("OTHER='kept'\n", 1_000)
        local_models.refresh()  # start-up
        self.write(f"OTHER='changed'\nALFRED_MEMORY_OLLAMA_MODEL='{MAIN}'\nALFRED_LOCAL_AI_CONTEXT_BY_MODEL='{MAIN}=16384'\n", 2_000)
        from apps.ml_engine.services.hybrid_intelligence import OllamaReasoner
        from apps.ml_engine.services.ai_speed import approved_contexts
        self.assertEqual(OllamaReasoner().model, MAIN)
        self.assertEqual(approved_contexts(), {MAIN: 16384})  # the same size in both processes: no reload
        self.assertFalse(hasattr(settings, "OTHER"))

    def test_start_up_and_a_missing_file_change_nothing(self):
        self.write(f"ALFRED_MEMORY_OLLAMA_MODEL='{MAIN}'\n", 1_000)
        local_models.refresh()
        self.assertEqual(settings.ALFRED_MEMORY_OLLAMA_MODEL, OLD)
        self.file.unlink()
        local_models.refresh()
        self.assertEqual(settings.ALFRED_MEMORY_OLLAMA_MODEL, OLD)


class NightlyExampleTests(SimpleTestCase):
    def test_new_examples_train_again_even_when_the_store_is_full(self):
        chat = lambda day, question: {"messages": [{"role": "system", "content": f"Today is {day}."}, {"role": "user", "content": question}]}
        full = [chat("1 May", "one"), chat("1 May", "two")]
        self.assertEqual(ollama_keeper._content_mark(full), ollama_keeper._content_mark([chat("2 May", "one"), chat("2 May", "two")]))
        # Still two examples, but the oldest made room for a new one.
        self.assertNotEqual(ollama_keeper._content_mark(full), ollama_keeper._content_mark([chat("1 May", "two"), chat("1 May", "three")]))
