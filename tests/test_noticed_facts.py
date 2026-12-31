"""ASSIST2-028: facts noticed in saved chats are only suggested. Synthetic text; the model is replaced."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.ml_engine.services import noticed_facts
from apps.ml_engine.services.brain import PRIVATE_CHAT
from apps.ml_engine.services.conversation_history import ConversationHistory
from apps.ml_engine.services.memory_learning import MemoryLearning
from apps.ml_engine.services.persistent_memory import MemoryStore
from tests.test_persistent_memory import SyntheticEmbeddings


class Model:
    model = "synthetic"

    def __init__(self, *facts):
        self.facts, self.asked = facts, []

    def _digest(self, *, deadline=None):
        return "0" * 64

    def _request(self, method, path, body, *, deadline=None):
        self.asked.append(body)
        return {"message": {"content": json.dumps({"facts": self.facts})}}


class NoticedFactTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-noticed-synthetic-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        self.owner = get_user_model().objects.create_user("synthetic-noticed")
        self.store = MemoryStore(settings.ALFRED_MEMORY_DIR)
        self.history = ConversationHistory(self.store)
        self.history.configure(self.owner, enabled=True, consent=True, days=7)

    def notice(self, text, *facts):
        chat, request = self.history.create(self.owner, "Synthetic"), uuid4().hex
        generation, _ = self.history.prepare(self.owner, chat["id"], 0, request, {"query": text, "scope": "general"})
        self.history.append(self.owner, chat["id"], 0, request, {"query": text, "scope": "general"}, {"answer": "Synthetic.", "provider": "ollama",
            "classification": "ai_generated_hypothesis", "financial_authority": False, "sources": []}, generation)
        self.model = Model(*facts)
        return noticed_facts.notice(self.owner, self.store, chat["id"], request, client=self.model)

    def suggestions(self):
        return [item["content"]["statement"] for item in MemoryLearning(self.store).candidates(self.owner)]

    def test_a_stated_fact_is_suggested_once_and_kept_only_on_a_yes(self):
        text = "My daughter is allergic to peanuts, suggest a snack"
        self.assertEqual(self.notice(text, "My daughter is allergic to peanuts."), 1)
        self.assertEqual((self.suggestions(), self.store.list_memories(self.owner)), (["My daughter is allergic to peanuts."], []))
        self.assertEqual(self.notice(text, "My daughter is allergic to peanuts."), 0)
        self.store.delete_memory(self.owner, MemoryLearning(self.store).candidates(self.owner)[0]["id"])  # refused
        self.assertEqual(self.notice(text, "My daughter is allergic to peanuts."), 0)
        self.assertEqual(self.suggestions(), [])

    def test_only_what_the_message_says_is_suggested(self):
        cases = {("I live in Pune now", "I live in Mumbai."), ("I don't eat eggs", "I eat eggs."), ("I have 2 cats at home", "I have 3 cats at home."),
                 ("I like the answer you gave", "I like the answer you gave."), ("I work nights", "I work nights as a doctor in a large hospital.")}
        for text, invented in cases:
            with self.subTest(text=text):
                self.assertEqual(self.notice(text, invented), 0)
        self.assertEqual(self.notice("I live in Pune. I do not drive.", "I live in Pune.", "I do not drive."), 2)

    def test_a_fact_about_someone_else_never_becomes_one_about_the_person(self):
        for text, invented in (("My brother is allergic to peanuts", "I am allergic to peanuts."), ("My father has diabetes", "I have diabetes."),
                               ("My brother lives in Delhi. I live in Pune.", "I live in Delhi."), ("My brother lives in Delhi and I live in Pune", "I live in Delhi."),
                               ("Rahul works at a bank. I like trains.", "I work at a bank."), ("My wife's car is a synthetic hatchback", "My car is a synthetic hatchback."),
                               ("My father has diabetes", "My mother has diabetes.")):
            with self.subTest(text=text, invented=invented):
                self.assertEqual(self.notice(text, invented), 0)
        self.assertEqual(self.notice("My brother lives in Delhi and I live in Pune", "My brother lives in Delhi.", "I live in Pune."), 2)
        self.assertEqual(self.notice("I live in Kochi with my parents", "I live in Kochi."), 1)

    def test_questions_and_secrets_never_reach_the_model(self):
        for text in ("What is compound interest?", "I have a card, the pin is 4321", "My account is 1234 5678 9012"):
            with self.subTest(text=text):
                self.assertEqual(self.notice(text, "I have a card."), 0)
                self.assertEqual(self.model.asked, [])

    def test_paused_learning_and_private_chats_teach_nothing_and_the_queue_holds_no_words(self):
        self.history.pause_learning(self.owner, True)
        self.assertEqual(self.notice("I live in Pune", "I live in Pune."), 0)
        self.assertEqual(self.model.asked, [])
        with patch("apps.ml_engine.services.document_corpus.dispatch") as queued:
            noticed_facts.soon(self.owner, "a" * 32, "b" * 32, "I live in Pune")
            self.assertEqual(queued.call_args.args[1:], (self.owner.pk, "a" * 32, "b" * 32))
            queued.reset_mock()
            token = PRIVATE_CHAT.set(True)
            try:
                noticed_facts.soon(self.owner, "a" * 32, "b" * 32, "I live in Pune")
            finally:
                PRIVATE_CHAT.reset(token)
            noticed_facts.soon(self.owner, "a" * 32, "b" * 32, "What is inflation?")
            queued.assert_not_called()

    def test_a_reset_forgets_what_was_suggested(self):
        self.assertEqual(self.notice("I live in Pune", "I live in Pune."), 1)
        self.store.reset_owner(self.owner)
        self.history.configure(self.owner, enabled=True, consent=True, days=7)
        self.assertEqual(self.notice("I live in Pune", "I live in Pune."), 1)
