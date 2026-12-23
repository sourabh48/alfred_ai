"""Nightly fine-tuning starts only when set up, exports one owner's examples and the trainer deletes them (2026-11-20)."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from alfred_ai.services import ollama_keeper
from apps.ml_engine.services import brain
from apps.mobility.services.travel import understanding
from scripts import brain_finetune


class StartTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-finetune-synthetic-")))
        (root / "base").mkdir()
        (root / "base" / "config.json").write_text("{}")
        (root / "convert_hf_to_gguf.py").write_text("")
        self.root = root
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "artifacts" / "private-memory-v2"),
                                            ALFRED_BRAIN_CONVERTER=str(root / "convert_hf_to_gguf.py"),
                                            ALFRED_BRAIN_BASE_MODEL_DIR=str(root / "base"), ALFRED_BRAIN_FINETUNE_MIN_EXAMPLES=2))
        self.owner = get_user_model().objects.create_user("synthetic-finetune-owner")

    def test_it_starts_only_when_set_up_and_there_is_something_new(self):
        ready = dict(ALFRED_BRAIN_FINETUNE_USER="synthetic-finetune-owner", ALFRED_BRAIN_FINETUNE_PYTHON=sys.executable)
        with patch("subprocess.Popen") as start:
            self.assertEqual(ollama_keeper.start_brain_finetune(), "off")
            with override_settings(**{**ready, "ALFRED_BRAIN_FINETUNE_PYTHON": "Z:/missing/python.exe"}):
                self.assertEqual(ollama_keeper.start_brain_finetune(), "python_missing")
            with override_settings(**{**ready, "ALFRED_BRAIN_FINETUNE_USER": "nobody"}):
                self.assertEqual(ollama_keeper.start_brain_finetune(), "no_such_user")
            with override_settings(**ready, ALFRED_OLLAMA_HOST="8.8.8.8"):
                self.assertEqual(ollama_keeper.start_brain_finetune(), "ollama_address_refused")  # never to a public address
            with override_settings(**ready):
                brain.remember(self.owner, "public_answer", {"question": "What is a dosa?", "answer": "A crepe."})
                self.assertEqual(ollama_keeper.start_brain_finetune(), "too_few_examples")
                brain.remember(self.owner, "travel_reading", {"message": "me n the gang", "meant": {"travellers": 5}})
                self.assertEqual(ollama_keeper.start_brain_finetune(), "too_few_examples")  # a person's own message never counts
                brain.remember(self.owner, "travel_practice", {"message": "goa 3 ppl", "meant": {"travellers": 3}, "held_back": False})
                self.assertEqual(ollama_keeper.start_brain_finetune(), "started")
                command = start.call_args.args[0]
                work = self.root / "artifacts" / "brain-training"
                self.assertEqual(command[:2], [sys.executable, str(Path(getattr(settings, "ASSET_DIR", settings.BASE_DIR)) / "scripts" / "brain_finetune.py")])
                self.assertEqual(command[command.index("--base") + 1], str(self.root / "base"))
                self.assertEqual(command[command.index("--converter") + 1], str(self.root / "convert_hf_to_gguf.py"))
                self.assertEqual(command[command.index("--vram-fraction") + 1], str(settings.ALFRED_BRAIN_VRAM_FRACTION))  # 0.92 for the 4B base
                engine = Path(settings.ALFRED_OLLAMA_ENGINE)  # ALFRED's engine (on its port), never the separate Ollama app
                self.assertEqual(command[command.index("--ollama") + 1], str(engine) if engine.is_file() else "ollama")
                self.assertEqual(start.call_args.kwargs["env"]["OLLAMA_HOST"], f"{settings.ALFRED_OLLAMA_HOST}:{settings.ALFRED_OLLAMA_PORT}")
                scoring = json.loads(Path(command[command.index("--held-back") + 1]).read_text(encoding="utf-8"))
                self.assertEqual((scoring["current_model"], scoring["items"]), (settings.ALFRED_TRAVEL_READING_MODEL, []))
                self.assertEqual(scoring["format"]["type"], "object")
                chats = [json.loads(line) for line in (work / "chats.jsonl").read_text(encoding="utf-8").splitlines()]
                self.assertEqual(len(chats), 2)
                (work / "status.json").write_text(json.dumps({"state": "ready", "examples": 2}))
                self.assertEqual(ollama_keeper.start_brain_finetune(), "nothing_new")
            with override_settings(**{**ready, "ALFRED_BRAIN_BASE_MODEL_DIR": str(self.root / "absent")}):
                self.assertEqual(ollama_keeper.start_brain_finetune(), "base_model_missing")
            with override_settings(**{**ready, "ALFRED_BRAIN_CONVERTER": ""}):
                self.assertEqual(ollama_keeper.start_brain_finetune(), "converter_missing")
        self.assertEqual(start.call_count, 1)

    def test_a_crashed_run_frees_the_chat_model_at_once(self):
        """Audit 2026-12-22: "training" left by a crash kept unloading the chat model for up to 12 hours."""
        import os
        status = self.root / "status.json"
        brain_finetune.write_status(status, state="training", examples=2)
        written = json.loads(status.read_text(encoding="utf-8"))
        self.assertEqual(written["pid"], os.getpid())
        with patch.object(ollama_keeper, "_training_status", return_value=written):
            self.assertTrue(ollama_keeper.brain_training_running())
        with patch.object(ollama_keeper, "_training_status", return_value=written | {"pid": 2147483647}):
            self.assertFalse(ollama_keeper.brain_training_running())
        with patch.object(ollama_keeper, "_training_status", return_value={key: written[key] for key in ("at", "state")}):
            self.assertTrue(ollama_keeper.brain_training_running())  # an older trainer's status has no process ID

    def test_the_trainer_deletes_the_exported_examples_and_records_the_outcome(self):
        chats, status = self.root / "chats.jsonl", self.root / "status.json"
        chats.write_text(json.dumps({"messages": []}) + "\n", encoding="utf-8")
        base = self.root / "base"  # setUp's text-only base
        arguments = ["--chats", str(chats), "--base", str(base), "--out", str(self.root), "--status", str(status), "--ollama", "ollama",
                     "--converter", "convert_hf_to_gguf.py"]
        with patch.object(brain_finetune, "train", side_effect=ImportError("no torch")):
            self.assertEqual(brain_finetune.main(arguments), 5)
        self.assertFalse(chats.exists())
        self.assertEqual(json.loads(status.read_text())["state"], "failed")
        chats.write_text(json.dumps({"messages": []}) + "\n", encoding="utf-8")
        with patch.object(brain_finetune, "train", return_value=0.5) as train, patch("subprocess.run") as run:
            run.return_value.returncode, run.return_value.stderr = 0, ""
            self.assertEqual(brain_finetune.main(arguments + ["--vram-fraction", "0.92"]), 0)
        self.assertEqual(train.call_args.kwargs["vram_fraction"], 0.92)
        convert, create = (call.args[0] for call in run.call_args_list)
        self.assertEqual(convert[1:3], ["convert_hf_to_gguf.py", str(self.root / "merged")])
        self.assertEqual(convert[-4:], ["--outtype", "q8_0", "--outfile", str(self.root / "alfred-brain.gguf")])  # 8-bit: half of 16-bit
        self.assertEqual(create[:3], ["ollama", "create", "alfred-brain"])
        self.assertIn("alfred-brain.gguf", (self.root / "Modelfile").read_text())
        self.assertEqual(json.loads(status.read_text())["state"], "ready")
        self.assertIsNone(json.loads(status.read_text())["scores"])
        self.assertFalse(chats.exists())

    def test_general_examples_are_mixed_in_the_same_way_every_run(self):
        chats, status, replay = self.root / "chats.jsonl", self.root / "status.json", self.root / "general.jsonl"
        replay.write_text("".join(json.dumps({"source": "synthetic", "messages": [{"role": "user", "content": f"q{n}"}]}) + "\n"
                                  for n in range(10)) + json.dumps({"source": "empty"}) + "\n", encoding="utf-8")
        arguments = ["--chats", str(chats), "--base", str(self.root / "base"), "--out", str(self.root), "--status", str(status),
                     "--ollama", "ollama", "--converter", "c.py", "--replay", str(replay), "--replay-count", "4"]
        seen = []
        for _ in range(2):
            chats.write_text(json.dumps({"messages": [{"role": "user", "content": "trip"}]}) + "\n", encoding="utf-8")
            with patch.object(brain_finetune, "train", return_value=0.5) as train, patch("subprocess.run") as run:
                run.return_value.returncode, run.return_value.stderr = 0, ""
                self.assertEqual(brain_finetune.main(arguments), 0)
            seen.append((train.call_args.args[0], train.call_args.kwargs["mark"]))
        self.assertEqual(len(seen[0][0]), 5)  # the owner's one example and four general ones, never the row without messages
        self.assertEqual(seen[0], seen[1])  # same order and fingerprint, so a resumed run continues the same training
        self.assertEqual(json.loads(status.read_text())["examples"], 1)  # the nightly 'nothing new' check counts the owner's only

    def test_a_photo_reading_base_is_installed_with_its_photo_reader(self):
        base = self.root / "alfred-q35b" / "master"
        base.mkdir(parents=True)
        (base / "config.json").write_text('{"model_type": "qwen3_5", "vision_config": {}}', encoding="utf-8")
        gguf = self.root / "alfred-brain.gguf"
        with self.assertRaises(FileNotFoundError):  # never installed without it: the new model could not read photos
            brain_finetune.modelfile(gguf, base)
        (base.parent / "mmproj-f16.gguf").write_bytes(b"")
        recipe = brain_finetune.modelfile(gguf, base).splitlines()
        self.assertEqual(recipe, [f"FROM {gguf.resolve()}", f"FROM {(base.parent / 'mmproj-f16.gguf').resolve()}",
                                  "RENDERER qwen3.5", "PARSER qwen3.5", "PARAMETER temperature 0"])

    def test_held_back_examples_score_both_models_and_are_deleted(self):
        chats, status, held = self.root / "chats.jsonl", self.root / "status.json", self.root / "held_back.json"
        chats.write_text(json.dumps({"messages": []}) + "\n", encoding="utf-8")
        items = [{"messages": [], "expected": {"destination": "Goa", "travellers": 4}},
                 {"messages": [], "expected": {"trip_styles": ["beach", "food"]}}]
        held.write_text(json.dumps({"current_model": "qwen3.5:9b", "format": {}, "items": items}), encoding="utf-8")
        answers = {"qwen3.5:9b": [{"destination": "goa", "travellers": 4, "food": None}, {"trip_styles": ["food"]}],
                   "alfred-brain": [{"destination": "Goa", "travellers": 4}, {"trip_styles": ["Food", "beach"], "avoid": []}]}

        def fake_ask(url, model, messages, schema):
            return answers[model].pop(0)
        base = self.root / "base"  # setUp's text-only base
        arguments = ["--chats", str(chats), "--base", str(base), "--out", str(self.root), "--status", str(status), "--ollama", "ollama",
                     "--converter", "c.py", "--held-back", str(held), "--ollama-url", "http://127.0.0.1:11434"]
        with patch.object(brain_finetune, "train", return_value=0.5), patch("subprocess.run") as run, \
                patch.object(brain_finetune, "ask", side_effect=fake_ask):
            run.return_value.returncode, run.return_value.stderr = 0, ""
            self.assertEqual(brain_finetune.main(arguments), 0)
        result = json.loads(status.read_text())
        self.assertEqual(result["scores"], {"current_model": "qwen3.5:9b", "held_back": 2, "current": 0.5, "new": 1.0,
                                            "current_failed": 0.0, "new_failed": 0.0})
        self.assertFalse(held.exists())


class SwitchTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-switch-synthetic-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(self.root / "artifacts" / "private-memory-v2"),
                                            ALFRED_TRAVEL_READING_MODEL="qwen3.5:9b"))
        (self.root / "artifacts" / "brain-training").mkdir(parents=True)

    def outcome(self, **scores):
        (self.root / "artifacts" / "brain-training" / "status.json").write_text(json.dumps(
            {"state": "ready", "model": "alfred-brain",
             "scores": {"current_model": "qwen3.5:9b", "held_back": 50, "current": 0.8, "new": 0.82, "current_failed": 0.0,
                        "new_failed": 0.0, **scores}}))
        return understanding.reading_model()

    def test_the_reader_switches_only_when_the_new_model_scores_better_without_failing_more(self):
        self.assertEqual(understanding.reading_model(), "qwen3.5:9b")  # never trained
        self.assertEqual(self.outcome(), "alfred-brain:latest")  # the name Ollama lists for an untagged import
        self.assertEqual(self.outcome(new=0.8), "qwen3.5:9b")  # a tie keeps the configured model
        self.assertEqual(self.outcome(new_failed=0.3), "qwen3.5:9b")  # the 2026-12-17 run: more right, but often unreadable
        self.assertEqual(self.outcome(new_failed=None), "qwen3.5:9b")  # results from before failures were counted
        self.assertEqual(self.outcome(held_back=5), "qwen3.5:9b")  # too few to tell
        self.assertEqual(self.outcome(current_model="qwen3.5:35b-a3b"), "qwen3.5:9b")  # compared with another model
        with override_settings(ALFRED_MEMORY_OLLAMA_MODEL="qwen3.5:9b"):  # one model for everything: promotion decides
            self.assertEqual(self.outcome(new=0.9), "qwen3.5:9b")


class AssetPathTests(__import__("django.test").test.SimpleTestCase):
    def test_world_file_and_finetune_script_come_from_the_code_folder_not_the_data_folder(self):
        # Audit V11: native settings point BASE_DIR at the data folder, where neither file exists.
        import importlib
        from django.test import override_settings
        from apps.mobility.services.travel import world
        code = Path(settings.BASE_DIR)
        with override_settings(BASE_DIR=Path("Z:/no-such-data-dir"), ASSET_DIR=code):
            self.assertTrue(importlib.reload(world).WORLD_FILE.is_file())
        importlib.reload(world)
        self.assertTrue((code / "scripts" / "brain_finetune.py").is_file())


class PcUseTests(TestCase):
    def test_training_runs_full_speed_only_when_the_pc_is_free(self):
        self.assertEqual(brain_finetune.pc_use(brain_finetune.IDLE_AFTER_MS, fullscreen=False), "idle")
        self.assertEqual(brain_finetune.pc_use(1000, fullscreen=False), "active")
        self.assertEqual(brain_finetune.pc_use(brain_finetune.IDLE_AFTER_MS * 10, fullscreen=True), "fullscreen")  # a game with a controller
        self.assertEqual(brain_finetune.REST["idle"], 0)
        self.assertLess(brain_finetune.REST["active"], brain_finetune.REST["fullscreen"])


class ResumeTests(TestCase):
    """A run stopped by a crash or restart carries on from its last save, but only for the same examples (2026-12-18)."""
    def test_saved_progress_resumes_only_for_the_same_examples_and_a_half_replaced_save_still_counts(self):
        with TemporaryDirectory(prefix="alfred-brain-resume-synthetic-") as folder:
            folder = Path(folder)
            chats = folder / "chats.jsonl"
            example = lambda day, text: json.dumps({"messages": [{"role": "system", "content": f"Today is {day}."}, {"role": "user", "content": text}]}) + "\n"
            chats.write_text(example("2026-12-22", "Goa for 3 days"), encoding="utf-8")
            mark = brain_finetune.fingerprint(chats, folder, 2)
            chats.write_text(example("2026-12-23", "Goa for 3 days"), encoding="utf-8")  # exported again after midnight
            self.assertEqual(brain_finetune.fingerprint(chats, folder, 2), mark)
            resume = folder / "resume"
            self.assertIsNone(brain_finetune.resume_point(resume, mark))  # nothing saved: start at the beginning
            part = folder / "resume.part"
            part.mkdir()
            (part / "progress.json").write_text(json.dumps({"fingerprint": mark, "epoch": 1, "index": 7, "steps": 30, "losses": [0.5]}))
            resume.mkdir()  # the older save, half deleted when the PC stopped
            self.assertEqual(brain_finetune.resume_point(resume, mark), (1, 7, 30, [0.5]))
            self.assertTrue((resume / "progress.json").is_file())
            self.assertFalse(part.exists())
            self.assertEqual(brain_finetune.resume_point(resume, mark), (1, 7, 30, [0.5]))
            chats.write_text(example("2026-12-23", "Goa for 3 days") + example("2026-12-23", "Hampi"), encoding="utf-8")  # new examples since the stop
            self.assertNotEqual(brain_finetune.fingerprint(chats, folder, 2), mark)
            self.assertIsNone(brain_finetune.resume_point(resume, brain_finetune.fingerprint(chats, folder, 2)))
            self.assertFalse(resume.exists())  # old progress is removed, never mixed in


class PromotionTests(TestCase):
    """The nightly model answers chats only after it scores at least as well on the synthetic scorecard (owner 2026-12-13)."""
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-promote-synthetic-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(self.root / "artifacts" / "private-memory-v2"),
                                            ALFRED_MEMORY_OLLAMA_MODEL="alfred-4b:latest", ALFRED_QUICK_OLLAMA_MODEL="alfred-4b:latest",
                                            ALFRED_TRAVEL_READING_MODEL="alfred-4b:latest", ALFRED_VISION_OLLAMA_MODEL="qwen3.5:9b"))
        (self.root / "artifacts" / "brain-training").mkdir(parents=True)
        self.status = self.root / "artifacts" / "brain-training" / "status.json"

    def promote(self, new_passed, current_passed=90, copy_code=0, new_can=("completion", "vision", "tools"), trips=None):
        self.status.write_text(json.dumps({"state": "ready", "model": "alfred-brain", "examples": 60,
                                           **({"scores": {"current_model": "alfred-4b:latest", "held_back": 50, "current": 0.5,
                                                          "new": 0.5, "current_failed": 0.0, "new_failed": 0.0, **trips}}
                                              if trips is not None else {})}), encoding="utf-8")
        scored = {"alfred-4b:latest": current_passed, "alfred-brain:latest": new_passed}

        def fake_run(reasoner, phone):
            self.assertTrue(phone)
            return {"model": reasoner.model, "passed": scored[reasoner.model], "total": 100}
        from alfred_ai.services import local_models
        from apps.ml_engine.services import model_test_set
        with patch.object(local_models, "installed", return_value=["alfred-4b:latest", "alfred-brain:latest"]), \
                patch.object(model_test_set, "run", side_effect=fake_run), patch.object(model_test_set, "save"), \
                patch("subprocess.run") as copy, patch.object(local_models, "choose") as choose, \
                patch("apps.ml_engine.services.hybrid_intelligence.OllamaReasoner.__init__", lambda self, **kw: None):
            copy.return_value.returncode = copy_code
            can = {"alfred-4b:latest": {"completion", "vision", "tools"}, "alfred-brain:latest": set(new_can)}
            with patch.object(ollama_keeper, "_capabilities", side_effect=can.get):
                outcome = ollama_keeper.promote_brain()
        return outcome, copy, choose

    def test_a_better_nightly_model_becomes_the_chat_model_as_a_copy(self):
        outcome, copy, choose = self.promote(new_passed=91)
        self.assertEqual(outcome, "promoted")
        self.assertEqual(copy.call_args.args[0][1:], ["cp", "alfred-brain:latest", "alfred-main"])
        choose.assert_called_once_with({"ALFRED_MEMORY_OLLAMA_MODEL": "alfred-main:latest", "ALFRED_QUICK_OLLAMA_MODEL": "alfred-main:latest",
                                        "ALFRED_TRAVEL_READING_MODEL": "alfred-main:latest"})  # photos stay on their own model
        self.assertTrue(json.loads(self.status.read_text())["promotion"]["promoted"])
        self.assertEqual(ollama_keeper.promote_brain(), "nothing_new")  # decided once per run

    def test_one_model_moves_only_when_better_overall_at_chat_and_trips(self):
        self.assertEqual(self.promote(new_passed=90, trips={"new": 0.62})[0], "promoted")  # same chat, reads trips better
        self.assertEqual(self.promote(new_passed=95, trips={"new": 0.4})[0], "kept")  # better chat, worse trips
        self.assertEqual(self.promote(new_passed=95, trips={"new": 0.9, "new_failed": 0.1})[0], "kept")  # unreadable answers
        self.assertEqual(self.promote(new_passed=89, trips={"new": 0.9})[0], "kept")  # better trips, worse chat
        self.assertEqual(self.promote(new_passed=90, trips={"current_model": "qwen3.5:9b", "new": 0.9})[0], "kept")  # another reader

    def test_a_worse_model_or_a_failed_copy_keeps_the_model_in_use(self):
        for worse in (dict(new_passed=89), dict(new_passed=90),  # a tie keeps the model in use (2026-12-17)
                      dict(new_passed=90, trips={}),  # a tie on both
                      dict(new_passed=95, new_can=("completion", "tools"))):  # it cannot read photos any more
            outcome, copy, choose = self.promote(**worse)
            self.assertEqual(outcome, "kept", worse)
            copy.assert_not_called()
            choose.assert_not_called()
        outcome, copy, choose = self.promote(new_passed=95, copy_code=1)
        self.assertEqual(outcome, "kept")
        choose.assert_not_called()
        self.assertFalse(json.loads(self.status.read_text())["promotion"]["promoted"])
