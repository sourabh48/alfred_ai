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
        with patch.object(ollama_keeper, "answering", return_value=True):
            self.assertEqual(ollama_keeper.ensure_running(), "running")
        self.start.assert_not_called()

    @override_settings(ALFRED_TRAVEL_LOCAL_READING=True, ALFRED_TRAVEL_READING_MODEL="qwen3.5:9b")
    def test_the_travel_reading_model_is_kept_loaded_when_installed(self):
        with patch("apps.ml_engine.services.local_embeddings.OllamaEmbeddings._request") as ollama:
            ollama.return_value = {"models": [{"name": "qwen3.5:9b"}]}
            self.assertEqual(ollama_keeper.warm_reading_model(), "warm")
            self.assertEqual(ollama.call_args.args[1:], ("/api/generate", {"model": "qwen3.5:9b", "keep_alive": "60m", "stream": False}))
            ollama.reset_mock(return_value=True)
            ollama.return_value = {"models": [{"name": "all-minilm:latest"}]}
            self.assertEqual(ollama_keeper.warm_reading_model(), "not_installed")
            self.assertEqual(ollama.call_count, 1)  # nothing is downloaded or loaded
            ollama.reset_mock(return_value=True)
            ollama.return_value = {"models": [{"name": "qwen3.5:9b"}, {"name": "alfred-brain:latest"}]}
            with patch("apps.mobility.services.travel.understanding.reading_model", return_value="alfred-brain:latest"):
                self.assertEqual(ollama_keeper.warm_reading_model(), "warm")
            self.assertEqual([call.args[2]["model"] for call in ollama.call_args_list[1:]], ["qwen3.5:9b", "alfred-brain:latest"])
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
        self.assertEqual(ollama.call_args.args[2], {"model": "qwen3.5:4b", "keep_alive": "5m", "stream": False})
