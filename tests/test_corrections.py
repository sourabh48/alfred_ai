"""APP2-015: thumbs up/down and "that's wrong, it's X" teach ALFRED for that person only, listed and undoable."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.ml_engine.services import brain
from apps.ml_engine.services.conversation_history import ConversationHistory
from apps.ml_engine.services.hybrid_intelligence import hybrid_answer
from apps.ml_engine.services.persistent_memory import MemoryStore
from tests.test_persistent_memory import SyntheticEmbeddings

QUESTION = "What is the service interval for my Himalayan bike?"


class CorrectionTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-corrections-synthetic-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault"), ALFRED_MEMORY_MOCK_REASONING=False,
                                            ALFRED_ABUSE_THROTTLE_DIR=str(root / "limits")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        self.store = MemoryStore(root / "vault")
        users = get_user_model().objects
        self.owner, self.other = users.create_user("correct-synthetic"), users.create_user("correct-other")
        self.client.force_login(self.owner)

    def post(self, body):
        return self.client.post("/api/ai/corrections/", body, content_type="application/json")

    def test_a_correction_is_listed_changes_the_next_answer_and_training_and_undo_removes_it(self):
        reply = self.post({"question": QUESTION, "answer": "Every 3,000 km.", "verdict": "down", "correction": "Every 5,000 km or 6 months."})
        self.assertEqual((reply.status_code, reply.json()["saved"]), (200, True))
        items = self.client.get("/api/ai/corrections/").json()["items"]
        self.assertEqual([(i["question"], i["verdict"], i["correction"]) for i in items], [(QUESTION, "down", "Every 5,000 km or 6 months.")])
        local = Mock(model="synthetic"); local.reason.return_value = "Every 5,000 km or 6 months."
        result = hybrid_answer(self.store, self.owner, "What service interval does my Himalayan bike need?", local=local)
        sent = local.reason.call_args.args[0]["sources"]
        self.assertIn({"ref": "correction-1", "classification": "owner_correction",
                       "data": {"question": QUESTION, "right_answer": "Every 5,000 km or 6 months."}}, sent)
        self.assertIn("correction-1", [source["ref"] for source in result["sources"]])
        self.assertIn([{"role": "user", "content": QUESTION}, {"role": "assistant", "content": "Every 5,000 km or 6 months."}],
                      [chat["messages"] for chat in brain.training_chats(self.owner, store=self.store)])
        self.assertEqual(brain.training_chats(self.other, store=self.store), [])  # never another person's
        self.client.force_login(self.other)
        self.assertEqual(self.client.get("/api/ai/corrections/").json()["items"], [])
        self.assertEqual(self.client.delete(f"/api/ai/corrections/{items[0]['id']}/").status_code, 404)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.delete(f"/api/ai/corrections/{items[0]['id']}/").status_code, 200)
        self.assertEqual(self.client.get("/api/ai/corrections/").json()["items"], [])
        self.assertEqual(brain.training_chats(self.owner, store=self.store), [])

    def test_thumbs_up_teaches_the_answer_and_bad_feedback_is_refused(self):
        self.assertTrue(self.post({"question": QUESTION, "answer": "Every 5,000 km.", "verdict": "up"}).json()["saved"])
        self.assertEqual(brain.similar_corrections(self.owner, QUESTION, store=self.store),
                         [{"question": QUESTION, "right_answer": "Every 5,000 km."}])
        self.assertIn("Tell ALFRED what the right answer is", self.post({"question": QUESTION, "answer": "x", "verdict": "down"}).json()["message"])
        for bad in ({"question": QUESTION, "answer": "x", "verdict": "maybe"}, {"question": "", "answer": "x", "verdict": "up"},
                    {"question": QUESTION, "answer": "x", "verdict": "up", "correction": "y"}, {"question": QUESTION, "answer": "x", "verdict": "down", "extra": 1}):
            self.assertEqual(self.post(bad).status_code, 400, bad)

    def test_nothing_is_kept_while_learning_is_paused(self):
        ConversationHistory(self.store).pause_learning(self.owner, True)
        reply = self.post({"question": QUESTION, "answer": "x", "verdict": "down", "correction": "y"}).json()
        self.assertEqual(reply, {"saved": False, "message": "Learning is paused, so this was not kept."})
        self.assertEqual(brain.corrections(self.owner, store=self.store), [])

    def test_the_pc_switch_pauses_and_resumes_learning_for_that_person_only(self):
        url = "/api/ai/corrections/"
        self.assertFalse(self.client.get(url).json()["learning_paused"])
        self.assertTrue(self.client.put(url, {"learning_paused": True}, content_type="application/json").json()["learning_paused"])
        self.assertTrue(ConversationHistory(self.store).policy(self.owner)["learning_paused"])
        self.assertFalse(ConversationHistory(self.store).policy(self.other)["learning_paused"])
        for bad in ({"learning_paused": "yes"}, {"learning_paused": True, "owner": self.other.pk}):
            self.assertEqual(self.client.put(url, bad, content_type="application/json").status_code, 400, bad)
        self.assertFalse(self.client.put(url, {"learning_paused": False}, content_type="application/json").json()["learning_paused"])
