"""ASSIST2-006: the local model picker accepts only installed local chat models, and only from the manager."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable, OllamaEmbeddings

TAGS = {"models": [{"name": "qwen3.5:4b"}, {"name": "qwen3.5:9b"}, {"name": "llama3.2:3b"}, {"name": OllamaEmbeddings.model},
                   {"name": "nomic-embed-text:latest"}, {"name": "gpt-oss:120b-cloud"}, {"name": "far:1b", "remote_host": "https://x"},
                   {"name": "bad name"}]}
URL = "/api/settings/local-models/"


class LocalModelPickerTests(TestCase):
    def setUp(self):
        # Per test: the picker sets settings in place, which a class-level override would carry into the next test.
        self.enterContext(override_settings(ALFRED_MEMORY_OLLAMA_MODEL="qwen3.5:4b", ALFRED_QUICK_OLLAMA_MODEL="qwen3.5:9b"))
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-local-models-synthetic-")))
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": str(self.root)}))
        self.tags = self.enterContext(patch.object(OllamaEmbeddings, "_request", return_value=TAGS))
        users = get_user_model().objects
        self.manager = users.create_superuser("synthetic-models-manager", password="unused-synthetic-pass-1")
        self.other = users.create_user("synthetic-models-other", password="unused-synthetic-pass-1")
        self.client.force_login(self.manager)

    def post(self, models):
        return self.client.post(URL, json.dumps({"models": models}), content_type="application/json")

    def test_lists_only_installed_local_chat_models(self):
        data = self.client.get(URL).json()
        self.assertEqual(data["installed"], ["llama3.2:3b", "qwen3.5:4b", "qwen3.5:9b"])
        self.assertEqual([(c["name"], c["current"]) for c in data["choices"]],
                         [("ALFRED_MEMORY_OLLAMA_MODEL", "qwen3.5:4b"), ("ALFRED_QUICK_OLLAMA_MODEL", "qwen3.5:9b")])
        self.assertTrue(data["can_manage"])

    def test_choosing_an_installed_model_saves_and_applies_it_at_once(self):
        response = self.post({"ALFRED_QUICK_OLLAMA_MODEL": "llama3.2:3b"})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(settings.ALFRED_QUICK_OLLAMA_MODEL, "llama3.2:3b")
        self.assertIn("ALFRED_QUICK_OLLAMA_MODEL='llama3.2:3b'", (self.root / "config" / "local.env").read_text(encoding="utf-8"))
        from apps.ml_engine.services.hybrid_intelligence import OllamaReasoner
        self.assertEqual(OllamaReasoner().model, "qwen3.5:4b")  # the main model is unchanged

    def test_anything_not_installed_or_not_a_choice_is_refused_and_nothing_written(self):
        for models in ({"ALFRED_QUICK_OLLAMA_MODEL": "gpt-oss:120b-cloud"}, {"ALFRED_QUICK_OLLAMA_MODEL": OllamaEmbeddings.model},
                       {"ALFRED_QUICK_OLLAMA_MODEL": "far:1b"}, {"ALFRED_QUICK_OLLAMA_MODEL": "missing:7b"},
                       {"ALFRED_OLLAMA_HOST": "qwen3.5:4b"}, {}, None, {"ALFRED_QUICK_OLLAMA_MODEL": 5}):
            with self.subTest(models=models):
                self.assertEqual(self.post(models).status_code, 400)
        self.assertFalse((self.root / "config" / "local.env").exists())
        self.assertEqual(settings.ALFRED_QUICK_OLLAMA_MODEL, "qwen3.5:9b")

    def test_only_the_manager_chooses_and_a_silent_local_ai_changes_nothing(self):
        self.client.force_login(self.other)
        self.assertFalse(self.client.get(URL).json()["can_manage"])
        self.assertEqual(self.post({"ALFRED_QUICK_OLLAMA_MODEL": "llama3.2:3b"}).status_code, 403)
        self.client.force_login(self.manager)
        self.tags.side_effect = EmbeddingUnavailable("down")
        self.assertIn("not answering", self.client.get(URL).json()["error"])
        self.assertEqual(self.post({"ALFRED_QUICK_OLLAMA_MODEL": "llama3.2:3b"}).status_code, 503)
        self.assertFalse((self.root / "config" / "local.env").exists())
        self.client.logout()
        self.assertIn(self.client.get(URL).status_code, (302, 401, 403))
