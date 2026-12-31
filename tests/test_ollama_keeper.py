"""ALFRED starts its own model engine when the local model stops answering (owner 2026-11-20; own engine 2026-12-03)."""
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from alfred_ai.services import ollama_keeper


class OllamaKeeperTests(SimpleTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-ollama-keeper-synthetic-")))
        self.enterContext(patch.dict(os.environ, {"LOCALAPPDATA": str(self.root)}))
        self.start = self.enterContext(patch.object(ollama_keeper.subprocess, "Popen"))
        self.enterContext(patch.object(ollama_keeper.os, "name", "nt"))
        self.enterContext(patch.object(ollama_keeper.subprocess, "DETACHED_PROCESS", 8, create=True))
        self.enterContext(patch.object(ollama_keeper.subprocess, "CREATE_NEW_PROCESS_GROUP", 512, create=True))

    def test_a_stopped_local_engine_is_started_on_this_pc_only_and_a_running_one_is_left_alone(self):
        engine = self.root / "engine" / "ollama" / "ollama.exe"
        with override_settings(ALFRED_OLLAMA_ENGINE=str(engine), ALFRED_OLLAMA_MODELS=str(self.root / "models")), \
                patch.object(ollama_keeper, "answering", return_value=False):
            self.assertEqual(ollama_keeper.ensure_running(), "not_installed")
            engine.parent.mkdir(parents=True); engine.write_bytes(b"synthetic")
            self.assertEqual(ollama_keeper.ensure_running(), "started")
        self.assertEqual(self.start.call_args.args[0], [str(engine), "serve"])
        env = self.start.call_args.kwargs["env"]
        self.assertEqual((env["OLLAMA_HOST"], env["OLLAMA_MODELS"], env["OLLAMA_NO_CLOUD"]),
                         (f"127.0.0.1:{settings.ALFRED_OLLAMA_PORT}", str(self.root / "models"), "1"))
        self.assertFalse((self.root / "Programs" / "Ollama").exists())  # never the separate Ollama app
        self.start.reset_mock()
        with patch.object(ollama_keeper, "answering", return_value=True), patch.object(ollama_keeper, "_speaks", return_value=True):
            self.assertEqual(ollama_keeper.ensure_running(), "running")
        self.start.assert_not_called()

    @override_settings(ALFRED_TRAVEL_LOCAL_READING=True, ALFRED_TRAVEL_READING_MODEL="qwen3.5:9b", ALFRED_MEMORY_OLLAMA_MODEL="qwen3.5:9b")
    def test_the_travel_reading_model_is_kept_loaded_when_installed(self):
        from types import SimpleNamespace
        from apps.ml_engine.services.local_ai_limits import context_tokens
        num_ctx = context_tokens(SimpleNamespace(model="qwen3.5:9b"))
        with patch("apps.ml_engine.services.local_embeddings.OllamaEmbeddings._request") as ollama:
            ollama.return_value = {"models": [{"name": "qwen3.5:9b"}]}
            self.assertEqual(ollama_keeper.warm_reading_model(), "warm")
            self.assertEqual(ollama.call_args.args[1:], ("/api/generate", {"model": "qwen3.5:9b", "keep_alive": "60m", "stream": False,
                                                                          "options": {"num_ctx": num_ctx}}))
            ollama.reset_mock(return_value=True)
            ollama.return_value = {"models": [{"name": "all-minilm:latest"}]}
            self.assertEqual(ollama_keeper.warm_reading_model(), "not_installed")
            self.assertEqual(ollama.call_count, 1)  # nothing is downloaded or loaded
            ollama.reset_mock(return_value=True)
            ollama.return_value = {"models": [{"name": "qwen3.5:9b"}, {"name": "alfred-brain:latest"}]}
            with patch("apps.mobility.services.travel.understanding.reading_model", return_value="alfred-brain:latest"):
                self.assertEqual(ollama_keeper.warm_reading_model(), "warm")
            self.assertEqual([(call.args[2]["model"], call.args[2]["keep_alive"]) for call in ollama.call_args_list[2:]],
                             [("qwen3.5:9b", "60m"), ("alfred-brain:latest", 0)])  # the chat model is loaded: the reader goes
        with override_settings(ALFRED_TRAVEL_LOCAL_READING=False):
            self.assertEqual(ollama_keeper.warm_reading_model(), "off")

    @override_settings(ALFRED_OLLAMA_HOST="192.168.0.50")
    def test_an_ollama_on_another_lan_pc_is_never_started_from_here(self):
        with patch.object(ollama_keeper, "answering") as probe:
            self.assertEqual(ollama_keeper.ensure_running(), "remote")
        probe.assert_not_called()
        self.start.assert_not_called()


class SmartWarmTests(SimpleTestCase):
    """AI speed S7: the chat model is loaded after the PC wakes and around the owner's usual start, with the 5-minute unload."""
    def setUp(self):
        from django.core.cache import cache
        cache.delete("ollama-keeper:last-run")
        self.addCleanup(cache.delete, "ollama-keeper:last-run")
        self.warm_mock = self.enterContext(patch.object(ollama_keeper, "warm_chat_model"))

    def at(self, hour, minute, day=4):
        from datetime import datetime, timezone
        return datetime(2027, 1, day, hour, minute, tzinfo=timezone.utc)

    def test_after_the_pc_wakes_the_chat_model_is_warmed(self):
        with patch("apps.ml_engine.services.ai_speed.usual_start_hour", return_value=None):
            self.assertIsNone(ollama_keeper.smart_warm(self.at(10, 0)))  # first run: nothing to compare
            self.assertIsNone(ollama_keeper.smart_warm(self.at(10, 2)))
            self.assertEqual(ollama_keeper.smart_warm(self.at(11, 30)), "woke")  # 88 minutes without a run
        self.warm_mock.assert_called_once()

    def test_around_the_usual_start_hour_only(self):
        from django.core.cache import cache
        with patch("apps.ml_engine.services.ai_speed.usual_start_hour", return_value=8):
            found = {}
            for h, m in ((7, 50), (7, 52), (7, 56), (8, 10), (8, 12), (8, 16)):
                cache.delete("ollama-keeper:last-run")  # each run on its own: not a wake-up
                found[(h, m)] = ollama_keeper.smart_warm(self.at(h, m))
        self.assertEqual(found, {(7, 50): None, (7, 52): None, (7, 56): "usual_start", (8, 10): "usual_start",
                                 (8, 12): "usual_start", (8, 16): None})
        with patch("apps.ml_engine.services.ai_speed.usual_start_hour", return_value=0):
            cache.delete("ollama-keeper:last-run")
            self.assertEqual(ollama_keeper.smart_warm(self.at(23, 57)), "usual_start")  # across midnight



class WarmChatModelTests(SimpleTestCase):
    @override_settings(ALFRED_MEMORY_OLLAMA_MODEL="qwen3.5:4b")
    def test_warming_loads_the_main_model_with_the_five_minute_unload_and_no_prompt(self):
        with patch("apps.ml_engine.services.local_embeddings.OllamaEmbeddings._request") as ollama:
            ollama_keeper.warm_chat_model()
        self.assertEqual(ollama.call_args.args[:2], ("POST", "/api/generate"))
        self.assertEqual(ollama.call_args.args[2]["keep_alive"], "5m")
        self.assertNotIn("prompt", ollama.call_args.args[2])


class SameOptionsTests(SimpleTestCase):
    """2026-12-04 owner PC: an option-less warm reloaded the chat model on every chat and every warm (15-25 s each)."""
    def ollama(self, loaded, window=40960):
        calls = []
        def answer(method, path, body=None, **_):
            calls.append((path, body))
            if path == "/api/tags":
                return {"models": [{"name": "qwen3.5:9b", "digest": "d9"}, {"name": "alfred-brain:latest", "digest": "db"}]}
            if path == "/api/ps":
                return {"models": [{"name": name} for name in loaded]}
            if path == "/api/show":
                return {"model_info": {"qwen35.context_length": window}, "capabilities": ["completion"]}
            return {}
        return calls, patch("apps.ml_engine.services.local_embeddings.OllamaEmbeddings._request", side_effect=answer)

    def loads(self, calls):
        return [(body["model"], body["options"]["num_ctx"]) for path, body in calls if path == "/api/generate" and body["keep_alive"]]

    def unloads(self, calls):
        return [body["model"] for path, body in calls if path == "/api/generate" and body["keep_alive"] == 0]

    @override_settings(ALFRED_MEMORY_OLLAMA_MODEL="qwen3.5:9b", ALFRED_LOCAL_AI_MAX_CONTEXT_TOKENS=32768)
    def test_a_warm_uses_the_num_ctx_the_chat_uses_after_learning_the_window(self):
        from apps.ml_engine.services import local_ai_limits
        self.enterContext(patch.dict(local_ai_limits._windows, clear=True))
        self.enterContext(patch.dict(local_ai_limits._thinks, clear=True))
        self.enterContext(patch("apps.ml_engine.services.ai_speed.approved_contexts", return_value={}))
        calls, ollama = self.ollama([])
        with ollama:
            ollama_keeper.warm_chat_model()
        self.assertEqual(self.loads(calls), [("qwen3.5:9b", 32768)])  # the learned 40960 window, capped like every chat call

    @override_settings(ALFRED_MEMORY_OLLAMA_MODEL="qwen3.5:9b")
    def test_nothing_is_loaded_when_the_window_cannot_be_read(self):
        from apps.ml_engine.services import local_ai_limits
        self.enterContext(patch.dict(local_ai_limits._windows, clear=True))
        self.enterContext(patch.dict(local_ai_limits._thinks, clear=True))
        calls = []
        def busy(method, path, body=None, **_):  # 2026-12-04: right after a restart the engine was still loading
            calls.append((path, body))
            if path == "/api/show":
                raise TimeoutError("engine busy")
            return {"models": [{"name": "qwen3.5:9b", "digest": "d9"}]}
        with patch("apps.ml_engine.services.local_embeddings.OllamaEmbeddings._request", side_effect=busy):
            ollama_keeper.warm_chat_model()
        self.assertEqual(self.loads(calls), [])
        self.assertIn("/api/show", [path for path, _ in calls])

    @override_settings(ALFRED_TRAVEL_LOCAL_READING=True, ALFRED_TRAVEL_READING_MODEL="qwen3.5:9b", ALFRED_MEMORY_OLLAMA_MODEL="qwen3.5:9b")
    def test_chat_comes_first_a_separate_reader_is_never_kept_beside_the_chat_model(self):
        # 2026-12-04 owner PC: qwen3.5:9b ran at 17 tokens/s with alfred-brain also loaded, 47 alone.
        brain = patch("apps.mobility.services.travel.understanding.reading_model", return_value="alfred-brain:latest")
        for loaded, expected, gone in (([], ["qwen3.5:9b"], []),  # an idle card gets the chat model only
                                       (["qwen3.5:9b"], ["qwen3.5:9b"], []),
                                       (["qwen3.5:9b", "alfred-brain:latest"], ["qwen3.5:9b"], ["alfred-brain:latest"]),
                                       (["alfred-brain:latest"], ["alfred-brain:latest"], []),  # a trip question loaded it
                                       (["gemma4:26b-a4b-it-qat"], [], [])):
            calls, ollama = self.ollama(loaded)
            with ollama, brain:
                self.assertEqual(ollama_keeper.warm_reading_model(), "warm")
            self.assertEqual(([model for model, _ in self.loads(calls)], self.unloads(calls)), (expected, gone), loaded)

    @override_settings(ALFRED_TRAVEL_READING_MODEL="qwen3.5:9b", ALFRED_MEMORY_OLLAMA_MODEL="qwen3.5:9b",
                       ALFRED_LOCAL_AI_MAX_CONTEXT_TOKENS=32768)
    def test_warming_the_chat_model_unloads_a_separate_reader_first(self):
        from apps.ml_engine.services import local_ai_limits
        self.enterContext(patch.dict(local_ai_limits._windows, clear=True))
        self.enterContext(patch.dict(local_ai_limits._thinks, clear=True))
        self.enterContext(patch("apps.ml_engine.services.ai_speed.approved_contexts", return_value={}))
        calls, ollama = self.ollama(["alfred-brain:latest"])
        with ollama, patch("apps.mobility.services.travel.understanding.reading_model", return_value="alfred-brain:latest"):
            ollama_keeper.warm_chat_model()
        generates = [body["model"] for path, body in calls if path == "/api/generate"]
        self.assertEqual(generates, ["alfred-brain:latest", "qwen3.5:9b"])  # unloaded before the chat model loads
        self.assertEqual(self.unloads(calls), ["alfred-brain:latest"])


class TrainingOwnsTheCardTests(SimpleTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-keeper-training-synthetic-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(self.root / "artifacts" / "private-memory-v2")))
        (self.root / "artifacts" / "brain-training").mkdir(parents=True)

    def status(self, state, hours_ago=0):
        from datetime import datetime, timedelta, timezone
        at = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()
        (self.root / "artifacts" / "brain-training" / "status.json").write_text(f'{{"state": "{state}", "at": "{at}"}}')

    def test_training_unloads_the_models_and_skips_warming(self):
        from alfred_ai import native_tasks
        self.status("training")
        calls = []
        def answer(method, path, body=None, **_):
            calls.append((path, body))
            return {"models": [{"name": "qwen3.5:9b"}]} if path == "/api/ps" else {}
        with patch.object(ollama_keeper, "ensure_running", return_value="running"), \
             patch("apps.ml_engine.services.local_embeddings.OllamaEmbeddings._request", side_effect=answer), \
             patch.object(ollama_keeper, "warm_reading_model") as warm, patch.object(ollama_keeper, "smart_warm") as smart:
            self.assertEqual(native_tasks.native_ollama_keeper.call_local(), ("running", "freed"))
        warm.assert_not_called(); smart.assert_not_called()
        self.assertEqual([body["model"] for path, body in calls if path == "/api/generate" and body["keep_alive"] == 0], ["qwen3.5:9b"])

    def test_a_run_left_behind_by_a_crash_does_not_block_the_next_night(self):
        self.status("training", hours_ago=ollama_keeper.TRAINING_STALE / 3600 + 1)
        self.assertFalse(ollama_keeper.brain_training_running())
        self.assertFalse(ollama_keeper._busy(ollama_keeper._training_status()))
        self.status("scoring")
        self.assertTrue(ollama_keeper._busy(ollama_keeper._training_status()))
        self.assertFalse(ollama_keeper.brain_training_running())  # scoring uses the engine itself: warming may go on

    def test_a_stopped_run_does_not_leave_its_examples_on_the_disk(self):
        """Audit 2026-12-22 (A5): the owner PC still had a stopped run's examples in plain text."""
        import os
        import time
        left = self.root / "artifacts" / "brain-training" / "chats.jsonl"
        def write(age):
            left.write_text("{}"); os.utime(left, (time.time() - age,) * 2)
        write(7200); self.status("training")
        ollama_keeper.clear_stopped_examples()
        self.assertTrue(left.exists())  # a run is using it
        self.status("failed"); write(60)
        ollama_keeper.clear_stopped_examples()
        self.assertTrue(left.exists())  # a run may just be starting
        write(7200)
        ollama_keeper.clear_stopped_examples()
        self.assertFalse(left.exists())
