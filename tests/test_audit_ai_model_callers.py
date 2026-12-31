"""AI-20, AI-21, AI-24, AI-35: model tests give way to a chat, every caller asks for the chat's context size, the room kept for
ALFRED's instructions is enough, and a helper program that fails to start is stopped."""
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from apps.ml_engine.services import ai_lane, ai_speed, image_questions, local_ai_limits, mcp_client, model_test_set, smart_actions
from apps.ml_engine.services.hybrid_intelligence import ANSWER_STYLES, OllamaReasoner

WINDOW = 12288  # neither the 8192 fallback nor Ollama's own default


class ModelCallerTests(SimpleTestCase):
    def setUp(self):
        self.bodies = []
        self.enterContext(patch.dict(local_ai_limits._windows, clear=True))
        self.enterContext(patch.dict(local_ai_limits._thinks, clear=True))
        self.enterContext(override_settings(ALFRED_LOCAL_AI_MAX_CONTEXT_TOKENS=32768, ALFRED_LOCAL_AI_CONTEXT_BY_MODEL=""))

    def engine(self, client, method, path, payload=None, **_):
        if path == "/api/tags":
            return {"models": [{"name": client.model, "digest": "a" * 64}]}
        if path == "/api/show":
            return {"capabilities": ["vision"], "model_info": {"synthetic.context_length": WINDOW}}
        self.bodies.append(payload)
        return {"model": payload["model"], "done": True, "message": {"role": "assistant", "content": "none"}}

    def test_a_worded_action_and_a_photo_ask_for_the_chats_context_size(self):
        from apps.ml_engine.services.local_embeddings import OllamaEmbeddings
        with patch.object(OllamaEmbeddings, "_request", lambda client, *args, **kw: self.engine(client, *args, **kw)), \
                patch.object(image_questions, "choose_model", return_value="synthetic-vision"):
            smart_actions.understand("ping me about the synthetic rent", __import__("datetime").date(2027, 3, 10))
            image_questions._read(b"synthetic", "s", "q")
        self.assertEqual([body["options"]["num_ctx"] for body in self.bodies], [WINDOW, WINDOW])

    def test_the_longest_instructions_fit_the_room_kept_for_them(self):
        kinds = ([], [{"ref": "web-1", "classification": "public_web_result", "data": {}}], [{"ref": "bns-1", "classification": "statute_section", "data": {}}])
        with patch.object(OllamaReasoner, "_request", lambda client, *args, **kw: self.engine(client, *args, **kw)):
            for style in ANSWER_STYLES:
                for sources in kinds:
                    OllamaReasoner().reason({"query": "Synthetic", "sources": sources, "response_style": style}, max_output_tokens=64,
                                            deadline=time.monotonic() + 60)
        longest = max(len(body["messages"][0]["content"].encode()) for body in self.bodies)
        self.assertLessEqual(longest, local_ai_limits.SYSTEM_PROMPT_TOKENS * local_ai_limits.BYTES_PER_TOKEN)

    def test_model_tests_run_behind_a_chat(self):
        levels, done = [], threading.Semaphore(0)

        def note(*_args, **_kw):
            levels.append(ai_lane.level()); done.release()
        with patch.object(ai_speed, "advise", note), patch.object(model_test_set, "_score_models", note), \
                patch("alfred_ai.services.local_models.installed", return_value=[]):
            self.assertTrue(ai_speed.start_advisor() and model_test_set.start_scorecard(SimpleNamespace(pk=1)))
            self.assertTrue(done.acquire(timeout=10) and done.acquire(timeout=10))
        self.assertEqual(levels, [ai_lane.BACKGROUND] * 2)


class HelperProgramTests(SimpleTestCase):
    def test_a_program_that_never_answers_the_greeting_is_stopped(self):
        import sys
        sessions = []
        real = mcp_client.Session

        class Watched(real):
            def __init__(self, server):
                super().__init__(server); sessions.append(self)
        server = {"command": sys.executable, "args": ["-c", "import time; time.sleep(60)"]}
        with patch.object(mcp_client, "TIMEOUT", 0.5), self.assertRaises(mcp_client.MCPError):
            with Watched(server):
                pass
        self.addCleanup(lambda: sessions[0].process.poll() is None and sessions[0].process.kill())
        self.assertIsNotNone(sessions[0].process.poll())
