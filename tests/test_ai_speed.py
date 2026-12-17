"""AI speed plan S1-S4 (owner 2026-12-03): the speed ledger, the model fit advisor, approved context sizes and prompt order.

Synthetic only: a fake Ollama answers; no model runs and no owner data is used.
"""
import json
import os
from datetime import datetime, timedelta, timezone as tz
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.ml_engine.services import ai_speed
from apps.ml_engine.services.local_embeddings import OllamaEmbeddings

URL = "/api/settings/ai-speed/"
NS = 1_000_000  # nanoseconds in a millisecond


def answer(model, tokens=100, eval_ms=2000, load_ms=0, prompt_ms=300, prompt_tokens=500):
    return {"model": model, "done": True, "message": {"role": "assistant", "content": "synthetic"},
            "eval_count": tokens, "eval_duration": eval_ms * NS, "load_duration": load_ms * NS,
            "prompt_eval_count": prompt_tokens, "prompt_eval_duration": prompt_ms * NS, "total_duration": (eval_ms + prompt_ms + load_ms) * NS}


class FakeOllama:
    """Each model fits the graphics card up to its own context size; speed is fixed per model."""
    def __init__(self, models):
        self.models, self.loaded, self.calls = models, {}, []

    def __call__(self, client, method, path, payload=None, *, deadline=None, record=True):
        self.calls.append((path, payload))
        if path == "/api/tags":
            return {"models": [{"name": name, "digest": name, "details": {"parameter_size": spec["size"]}} for name, spec in self.models.items()]}
        if path == "/api/show":
            return {"model_info": {"x.context_length": 32768}, "capabilities": ["completion"]}
        if path == "/api/ps":
            return {"models": [{"name": name, "size": 100, "size_vram": 100 if ctx <= self.models[name]["fits"] else 60}
                               for name, ctx in self.loaded.items()]}
        if path == "/api/chat":
            spec = self.models[payload["model"]]
            self.loaded = {payload["model"]: payload["options"]["num_ctx"]}
            return answer(payload["model"], tokens=100, eval_ms=int(100_000 / spec["speed"]))
        raise AssertionError(path)


class SpeedLedgerTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-ai-speed-synthetic-")))
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": str(self.root)}))
        ai_speed._gpu.clear()

    def test_every_local_answer_records_timings_and_never_the_text(self):
        body = {"model": "qwen3.5:4b", "options": {"num_ctx": 16384}, "messages": [{"role": "user", "content": "private question"}]}
        fake = FakeOllama({"qwen3.5:4b": {"size": "4B", "fits": 32768, "speed": 50}})
        fake.loaded = {"qwen3.5:4b": 16384}

        class Client(OllamaEmbeddings):
            pass
        with patch("apps.ml_engine.services.local_embeddings.HTTPConnection") as connection:
            response = connection.return_value.getresponse.return_value
            response.status, response.getheader.return_value = 200, "identity"
            response.read.return_value = json.dumps(answer("qwen3.5:4b", tokens=120, eval_ms=3000, load_ms=500, prompt_ms=250)).encode()
            with patch.object(ai_speed, "gpu_share", return_value=1.0):
                Client()._request("POST", "/api/chat", body)
        entry, = ai_speed.calls()
        self.assertEqual((entry["model"], entry["task"], entry["num_ctx"], entry["eval_tokens"], entry["first_token_ms"], entry["gpu"]),
                         ("qwen3.5:4b", "Client", 16384, 120, 750.0, 1.0))
        self.assertEqual((ai_speed.speed(entry), entry["lane"]), (40.0, "chat"))
        from apps.ml_engine.services import ai_lane
        with patch("apps.ml_engine.services.local_embeddings.HTTPConnection") as connection, ai_lane.marked(ai_lane.ALERTS):
            response = connection.return_value.getresponse.return_value
            response.status, response.getheader.return_value = 200, "identity"
            response.read.return_value = json.dumps(answer("qwen3.5:4b", tokens=120, eval_ms=3000)).encode()
            with patch.object(ai_speed, "gpu_share", return_value=1.0):
                Client()._request("POST", "/api/chat", body)
        self.assertEqual(ai_speed.calls()[-1]["lane"], "alerts")  # SPEED2-006: chat and job calls told apart
        written =(self.root / "artifacts" / "ai-speed" / "calls.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("private question", written)
        self.assertNotIn("synthetic", written)  # the answer text is not kept either

    def test_warm_ups_and_unmeasured_answers_are_not_recorded_and_a_broken_ledger_never_breaks_an_answer(self):
        ai_speed.record(OllamaEmbeddings(), {"model": "m"}, {"done": True})
        self.assertEqual(ai_speed.calls(), [])
        with patch.object(ai_speed, "_append", side_effect=OSError("disk full")):
            ai_speed.record(OllamaEmbeddings(), {"model": "m"}, answer("m"))  # no exception

    def test_summary_gives_speed_per_model_slowest_tasks_trend_and_a_slowdown_alert(self):
        start = datetime(2026, 11, 1, tzinfo=tz.utc)
        with patch.object(ai_speed, "gpu_share", return_value=1.0), patch.object(ai_speed, "datetime") as clock:
            clock.fromisoformat, clock.now = datetime.fromisoformat, None
            for number in range(30):
                clock.now = lambda zone, n=number: start + timedelta(days=n)
                slow = number >= 10  # the last 20 answers run at 25 tokens a second, the 10 before at 50
                ai_speed.record(OllamaEmbeddings(), {"model": "main:4b", "options": {"num_ctx": 32768}},
                                answer("main:4b", tokens=100, eval_ms=4000 if slow else 2000), task="chat")
            ai_speed.record(OllamaEmbeddings(), {"model": "quick:1b"}, answer("quick:1b", tokens=100, eval_ms=1000), task="ExpenseLabeler")
        data = ai_speed.summary()
        self.assertEqual(data["models"]["main:4b"]["calls"], 30)
        self.assertEqual(data["models"]["quick:1b"]["tokens_per_second"], 100.0)
        self.assertEqual(data["alerts"], [{"model": "main:4b", "tokens_per_second": 25.0, "baseline": 50.0}])
        self.assertEqual(data["slowest_tasks"][0]["task"], "chat")
        self.assertTrue(any(row["week"] == "2026-W44" and row["model"] == "main:4b" for row in data["trend"]))

    def test_the_ledger_keeps_only_the_newest_calls(self):
        with patch.object(ai_speed, "KEEP", 10), patch.object(ai_speed, "gpu_share", return_value=None):
            for number in range(40):
                ai_speed.record(OllamaEmbeddings(), {"model": f"m{number}"}, answer("m"))
            self.assertLessEqual(len(ai_speed.calls()), 10)
            self.assertEqual(ai_speed.calls()[-1]["model"], "m39")

    def test_usual_start_hour_needs_five_days(self):
        with override_settings(TIME_ZONE="UTC"), patch.object(ai_speed, "gpu_share", return_value=None), patch.object(ai_speed, "datetime") as clock:
            clock.fromisoformat = datetime.fromisoformat
            for day in range(6):
                for hour in (8, 13):
                    clock.now = lambda zone, d=day, h=hour: datetime(2026, 11, 1 + d, h, tzinfo=tz.utc)
                    ai_speed.record(OllamaEmbeddings(), {"model": "m"}, answer("m"), task="chat")
                    if day == 3:
                        break
            self.assertEqual(ai_speed.usual_start_hour(), 8)
        ai_speed.KEEP  # unchanged
        with TemporaryDirectory() as empty, patch.dict(os.environ, {"ALFRED_DATA_DIR": empty}):
            self.assertIsNone(ai_speed.usual_start_hour())

    def test_usual_start_hour_counts_only_the_owners_chats_not_background_jobs(self):
        from apps.ml_engine.services.ai_lane import BACKGROUND, marked
        with override_settings(TIME_ZONE="UTC"), patch.object(ai_speed, "gpu_share", return_value=None), patch.object(ai_speed, "datetime") as clock:
            clock.fromisoformat = datetime.fromisoformat
            for day in range(6):
                clock.now = lambda zone, d=day: datetime(2026, 11, 1 + d, 3, tzinfo=tz.utc)
                with marked(BACKGROUND):  # a nightly job runs first each day; it is not the owner starting their day
                    ai_speed.record(OllamaEmbeddings(), {"model": "m"}, answer("m"), task="ChallengeReasoner")
                clock.now = lambda zone, d=day: datetime(2026, 11, 1 + d, 9, tzinfo=tz.utc)
                ai_speed.record(OllamaEmbeddings(), {"model": "m"}, answer("m"), task="chat")
            self.assertEqual(ai_speed.usual_start_hour(), 9)


@override_settings(ALFRED_LOCAL_AI_MAX_CONTEXT_TOKENS=32768, ALFRED_LOCAL_AI_CONTEXT_BY_MODEL="")
class ModelFitAdvisorTests(TestCase):
    MODELS = {"qwen3.5:4b": {"size": "4.7B", "fits": 16384, "speed": 45},
              "qwen3.5:9b": {"size": "9.7B", "fits": 8192, "speed": 22},
              "big:30b": {"size": "30B", "fits": 0, "speed": 9},
              "tiny:1b": {"size": "1.2B", "fits": 32768, "speed": 90}}

    def setUp(self):
        self.enterContext(override_settings(ALFRED_MEMORY_OLLAMA_MODEL="qwen3.5:4b", ALFRED_QUICK_OLLAMA_MODEL="qwen3.5:9b"))
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-ai-fit-synthetic-")))
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": str(self.root)}))
        ai_speed._gpu.clear()
        self.fake = FakeOllama(self.MODELS)
        self.enterContext(patch.object(OllamaEmbeddings, "_request", autospec=True, side_effect=self.fake))
        users = get_user_model().objects
        self.manager = users.create_superuser("synthetic-speed-manager", password="unused-synthetic-pass-1")
        self.other = users.create_user("synthetic-speed-other", password="unused-synthetic-pass-1")

    def test_the_advisor_finds_the_largest_context_on_the_graphics_card_and_proposes_a_model_per_role(self):
        report = ai_speed.advise()
        rows = {row["model"]: row for row in report["models"]}
        self.assertEqual((rows["qwen3.5:4b"]["num_ctx"], rows["qwen3.5:4b"]["fits_gpu"]), (16384, True))
        self.assertEqual((rows["qwen3.5:9b"]["num_ctx"], rows["qwen3.5:9b"]["fits_gpu"]), (8192, True))
        self.assertEqual((rows["big:30b"]["num_ctx"], rows["big:30b"]["fits_gpu"]), (4096, False))
        self.assertEqual(report["proposals"]["quick"]["model"], "tiny:1b")  # fastest, at least 40 a second, on the card
        self.assertEqual(report["proposals"]["main"]["model"], "qwen3.5:9b")  # largest at least 20 a second on the card
        self.assertEqual(report["proposals"]["deep"]["model"], "big:30b")  # largest at least 8 a second
        self.assertTrue(any("quick model qwen3.5:9b answers slower than the main model qwen3.5:4b" in flag for flag in report["flags"]))
        self.assertTrue(any("fits the graphics card at 16384" in flag for flag in report["flags"]))
        prompts = [payload["messages"][0]["content"] for path, payload in self.fake.calls if path == "/api/chat"]
        self.assertTrue(prompts and all(prompt == ai_speed.PROMPT for prompt in prompts))  # made-up prompt only

    def test_only_the_manager_runs_the_test_and_approves_and_approval_sets_the_model_and_its_context(self):
        from apps.ml_engine.services.hybrid_intelligence import OllamaReasoner
        from apps.ml_engine.services.local_ai_limits import context_tokens, _windows
        ai_speed.advise()
        self.client.force_login(self.other)
        self.assertFalse(self.client.get(URL).json()["can_manage"])
        self.assertEqual(self.client.post(URL, json.dumps({"action": "approve", "role": "main"}), content_type="application/json").status_code, 403)
        self.assertEqual(settings.ALFRED_MEMORY_OLLAMA_MODEL, "qwen3.5:4b")
        self.client.force_login(self.manager)
        for bad in ({"action": "approve", "role": "deep"}, {"action": "approve", "role": "x"}, {"action": "delete"}):
            self.assertEqual(self.client.post(URL, json.dumps(bad), content_type="application/json").status_code, 400)
        response = self.client.post(URL, json.dumps({"action": "approve", "role": "main"}), content_type="application/json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(settings.ALFRED_MEMORY_OLLAMA_MODEL, "qwen3.5:9b")
        self.assertEqual(ai_speed.approved_contexts(), {"qwen3.5:9b": 8192})
        saved = (self.root / "config" / "local.env").read_text(encoding="utf-8")
        self.assertIn("ALFRED_LOCAL_AI_CONTEXT_BY_MODEL='qwen3.5:9b=8192'", saved)
        reasoner = OllamaReasoner()
        with patch.dict(_windows, {"qwen3.5:9b": ("d", 262144), "qwen3.5:4b": ("d", 262144)}):
            self.assertEqual(context_tokens(reasoner), 8192)  # the approved size, every call: no reload
            reasoner.model = "qwen3.5:4b"
            self.assertEqual(context_tokens(reasoner), 32768)  # not approved: the owner's cap as before
        self.assertEqual(response.json()["contexts"], {"qwen3.5:9b": 8192})

    def test_the_speed_test_runs_in_the_background_once(self):
        with patch.object(ai_speed, "advise") as advise, patch("threading.Thread") as thread:
            self.assertTrue(ai_speed.start_advisor())
            self.assertFalse(ai_speed.start_advisor())  # already running
            thread.call_args.kwargs["target"]()
            advise.assert_called_once()
        self.assertFalse(ai_speed._advisor["running"])

    def test_bad_saved_context_sizes_are_ignored(self):
        with override_settings(ALFRED_LOCAL_AI_CONTEXT_BY_MODEL="good:1b=8192,bad name=4096,x:1b=12,y:1b=abc,=4096"):
            self.assertEqual(ai_speed.approved_contexts(), {"good:1b": 8192})


class PromptOrderTests(TestCase):
    def test_the_conversation_comes_first_and_the_time_and_question_last_with_nothing_changed(self):
        from apps.ml_engine.services.hybrid_intelligence import prompt_order
        payload = {"query": "And next week?", "sources": [{"ref": "s1"}], "response_style": "concise",
                   "history": [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}],
                   "earlier_summary": "older", "web_search_text": "w"}
        ordered = prompt_order(payload)
        self.assertEqual(list(ordered), ["response_style", "earlier_summary", "history", "sources", "web_search_text", "today", "query"])
        self.assertEqual({key: value for key, value in ordered.items() if key != "today"}, payload)
        self.assertRegex(ordered["today"], r"^\w+day \d+ \w+ \d{4}, \d\d:\d\d \(")

    def test_the_system_prompt_no_longer_changes_every_minute(self):
        from apps.ml_engine.services.hybrid_intelligence import OllamaReasoner
        bodies = []

        def chat(client, method, path, payload=None, **kwargs):
            if path == "/api/tags":
                return {"models": [{"name": client.model, "digest": "a" * 64}]}
            if path == "/api/show":
                return {"model_info": {"x.context_length": 8192}}
            bodies.append(payload)
            return answer(client.model)
        with override_settings(ALFRED_MEMORY_OLLAMA_MODEL="synthetic:1b"), \
                patch.object(OllamaEmbeddings, "_request", autospec=True, side_effect=chat), \
                patch("django.utils.timezone.now", side_effect=lambda: moment[0]):
            moment = [datetime(2027, 1, 4, 3, 30, tzinfo=tz.utc)]
            reasoner = OllamaReasoner()
            reasoner.reason({"query": "q1", "sources": []}, deadline=10**12)
            moment[0] = datetime(2027, 1, 4, 3, 41, tzinfo=tz.utc)  # eleven minutes later
            reasoner.reason({"query": "q2", "sources": []}, deadline=10**12)
        self.assertEqual(bodies[0]["messages"][0], bodies[1]["messages"][0])
        self.assertNotEqual(json.loads(bodies[0]["messages"][1]["content"])["today"], json.loads(bodies[1]["messages"][1]["content"])["today"])
