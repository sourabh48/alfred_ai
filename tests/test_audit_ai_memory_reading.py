"""AI-08, AI-16, AI-17, AI-18, AI-25: memories reach only the right reader, survive an update of the local reading model, a
reset removes waiting scans, and an old outside answer is dated, listed and not kept for changing facts."""
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings

from apps.ml_engine.services import brain
from apps.ml_engine.services.hybrid_intelligence import hybrid_answer
from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
from apps.ml_engine.services.memory_reasoning import MockReasoner, reason_with_memory
from apps.ml_engine.services.persistent_memory import MemoryStore


class Reader:
    """Two directions: text about hills, and everything else. The name stands for the installed model's version."""
    def __init__(self, name="synthetic@1"):
        self.name = name

    def embed(self, text, *, deadline=None):
        return ([1.0, 0.0] if "hill" in text.casefold() else [0.0, 1.0]), self.name


class MemoryReadingTests(TestCase):
    def setUp(self):
        cache.clear()
        self.directory = self.enterContext(TemporaryDirectory(prefix="alfred-reading-synthetic-"))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=self.directory))
        self.store = MemoryStore(self.directory, embedder=Reader())
        self.user = get_user_model().objects.create_user("synthetic-reader", password="synthetic-pass-123")

    def save(self, text, sensitivity="sensitive", store=None):
        return (store or self.store).save_verified(self.user, {"statement": text}, {"source": "Synthetic"}, sensitivity=sensitivity, verified=True)

    def test_a_private_memory_neither_reaches_nor_blocks_the_outside_model(self):
        self.save("Synthetic private hill cottage"); self.save("Synthetic public pottery class", "public")
        provider = Mock(wraps=MockReasoner())
        with patch("apps.ml_engine.services.memory_reasoning.settings", SimpleNamespace(ALFRED_MEMORY_RELEVANCE_MIN_SCORE=0.45)):
            reply = reason_with_memory(self.store, self.user, "Which hill is highest?", consent=True, query_sensitivity="public", provider=provider)
        self.assertEqual(provider.reason.call_args.args[0]["memories"], [])  # one is private, the other is about something else
        self.assertEqual(reply["grounding"], "public_query_only")

    def test_memories_are_read_again_after_the_reading_model_changed(self):
        old = self.save("Synthetic hill walk")
        self.store.embedder = Reader("synthetic@2")
        new = self.save("Synthetic hill song")
        with patch("apps.ml_engine.services.document_corpus.dispatch") as queued:
            found = self.store.retrieve(self.user, "hill")
        self.assertEqual(([item["id"] for item in found], found.unread), ([new], 1))
        queued.assert_called_once()
        before = self.store.list_memories(self.user)
        self.assertEqual((self.store.reread_memories(self.user), self.store.reread_memories(self.user)), (1, 0))
        found = self.store.retrieve(self.user, "hill")
        self.assertEqual(({item["id"] for item in found}, found.unread), ({old, new}, 0))
        self.assertEqual(self.store.list_memories(self.user), before)  # same text, source and dates
        self.assertEqual(self.store.restore_owner(self.user), 2)       # the journal still opens

    def test_one_memory_that_cannot_be_read_again_stops_neither_the_others_nor_the_documents(self):
        from apps.ml_engine.tasks import index_documents_task
        for text in ("Synthetic hill one", "Synthetic hill bad", "Synthetic hill three"):
            self.save(text)

        class Picky(Reader):
            def embed(self, text, *, deadline=None):
                if "bad" in text or self.name == "off":
                    raise EmbeddingUnavailable("Synthetic refusal.")
                return super().embed(text)
        self.store.embedder = Picky("synthetic@2")
        self.assertEqual(self.store.reread_memories(self.user), 2)
        self.store.embedder = Picky("off")
        with self.assertRaises(EmbeddingUnavailable):  # the whole reading model is away: asked again later, not once per memory
            self.store.reread_memories(self.user)
        with patch("apps.ml_engine.api.memory.memory_store", return_value=self.store), \
                patch("apps.ml_engine.services.document_corpus.DocumentCorpus.index_meaning", return_value=4):
            self.assertEqual(index_documents_task.run(self.user.pk), {"memories": "local model unavailable", "indexed": 4})

    def test_the_answer_says_which_memories_were_left_out(self):
        self.save("Synthetic hill walk")
        self.store.embedder = Reader("synthetic@2"); self.save("Synthetic hill song")
        local = Mock(); local.reason.return_value = "Synthetic answer."
        reply = hybrid_answer(self.store, self.user, "Tell me the hill I like", local=local)
        self.assertIn("1 of your saved memories are being read again", reply["retrieval_error"]["detail"])

    def test_with_nothing_readable_memory_is_unavailable_not_empty(self):
        self.save("Synthetic hill walk")
        self.store.embedder = Reader("synthetic@2")
        with self.assertRaises(EmbeddingUnavailable):
            self.store.retrieve(self.user, "hill")

    def test_a_reset_removes_waiting_scans_of_that_person_only(self):
        from apps.ml_engine.services.document_corpus import DocumentCorpus
        other = get_user_model().objects.create_user("synthetic-other-reader", password="synthetic-pass-123")
        for person in (self.user, other):
            folder = DocumentCorpus(self.store)._scans(person)
            folder.mkdir(parents=True); (folder / ("b" * 32 + ".scan")).write_bytes(b"synthetic")
        self.store.reset_owner(self.user)
        self.assertFalse(DocumentCorpus(self.store)._scans(self.user).exists())
        self.assertTrue(DocumentCorpus(self.store)._scans(other).exists())


class EarlierAnswerTests(TestCase):
    def setUp(self):
        self.store = MemoryStore(self.enterContext(TemporaryDirectory(prefix="alfred-earlier-synthetic-")), embedder=Reader())
        self.user = get_user_model().objects.create_user("synthetic-earlier", password="synthetic-pass-123")

    def keep(self, question, days=0):
        import time
        with patch.object(brain.time, "time", return_value=time.time() - days * 86400):
            brain.remember(self.user, "public_answer", {"question": question, "answer": "Synthetic answer."}, store=self.store)

    def test_changing_facts_and_old_answers_are_neither_reused_nor_learned(self):
        self.keep("Latest repo rate in India"); self.keep("What makes pottery glaze shiny?")
        self.keep("Why does pottery glaze crack?", days=181)
        self.assertEqual(brain.similar_public_answers(self.user, "Latest repo rate in India", store=self.store), [])
        reused = brain.similar_public_answers(self.user, "Explain pottery glaze", store=self.store)
        self.assertEqual([item["question"] for item in reused], ["What makes pottery glaze shiny?"])
        self.assertRegex(reused[0]["answered_on"], r"^\d{4}-\d\d-\d\d$")
        self.assertNotIn("repo rate", str(brain.training_chats(self.user, store=self.store)))

    def test_an_earlier_answer_that_was_used_is_listed_with_its_date(self):
        self.keep("What makes pottery glaze shiny?")
        local = Mock(); local.reason.return_value = "Silica melts into glass [learned-1]."
        reply = hybrid_answer(self.store, self.user, "Explain pottery glaze", local=local)
        self.assertIn("[learned-1]", reply["answer"])
        source = next(item for item in reply["sources"] if item["ref"] == "learned-1")
        self.assertEqual(source["classification"], "learned_public_answer")
        self.assertIn("answered_on", source["data"])

    def test_another_persons_exact_question_is_never_shown(self):
        # Public answers are shared between the accounts on this PC; who asked what is not.
        self.keep("What makes pottery glaze shiny in Asha's kiln?")
        other = get_user_model().objects.create_user("synthetic-earlier-two", password="synthetic-pass-123")
        local = Mock(); local.reason.return_value = "Silica melts into glass [learned-1]."
        reply = hybrid_answer(self.store, other, "Explain pottery glaze", local=local)
        self.assertIn("learned-1", [item["ref"] for item in reply["sources"]])
        self.assertNotIn("Asha", str(reply))
