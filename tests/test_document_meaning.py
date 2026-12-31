"""ASSIST2-026: stored documents are found by meaning, on this PC only. Synthetic text; no model is called."""
from unittest.mock import patch

from django.conf import settings
from django.test import TestCase

from apps.ml_engine.services import document_corpus as corpus
from apps.ml_engine.services import hybrid_intelligence
from apps.ml_engine.services.document_questions import answer_question
from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
from apps.ml_engine.services.persistent_memory import MemoryStore
from tests import test_document_corpus as fixtures

THEFT = 'If the vehicle is stolen, tell the police within 24 hours. The compulsory deductible is INR 1,000.'
PETS = 'Animals are not allowed in the flat without written consent.'


class FakeEmbeddings:
    """Two topics; anything else sits between them."""
    model = 'synthetic'
    digest = 'a' * 64
    down = False

    def _digest(self, *, deadline=None):
        if self.down: raise EmbeddingUnavailable('off')
        return self.digest

    def _one(self, text):
        text = text.casefold()
        return [float('stolen' in text or 'theft' in text), float('animals' in text or 'dog' in text), 0.1]

    def embed(self, text, *, deadline=None):
        return self._one(text), f'{self.model}@{self._digest()}'

    def embed_many(self, texts, *, deadline=None):
        return [self._one(text) for text in texts], f'{self.model}@{self._digest()}'


class DocumentMeaningTests(TestCase):
    make_document = fixtures.DocumentCorpusTests.make_document
    ingest = fixtures.DocumentCorpusTests.ingest

    def setUp(self):
        fixtures.fixtures.CanonicalEvidenceTests.setUp(self)
        self.embedder = FakeEmbeddings()
        self.store = MemoryStore(settings.ALFRED_MEMORY_DIR, embedder=self.embedder)
        self.corpus = corpus.DocumentCorpus(self.store)
        self.policy = self.ingest(self.make_document(text=THEFT))['document']['id']
        self.rent = self.ingest(self.make_document(text=PETS))['document']['id']

    def vectors(self):
        with self.store._transaction() as db:
            return [row[0] for row in db.execute('SELECT id FROM document_vectors ORDER BY id')]

    def test_a_question_in_other_words_finds_the_passage_once_the_copies_are_read(self):
        self.assertEqual(self.corpus.search(self.owner, None, 'theft claim')['results'], [])  # words only: neither word is there
        self.assertEqual(self.corpus.index_meaning(self.owner), 2)
        self.assertEqual(self.corpus.index_meaning(self.owner), 0)  # nothing left to read
        found = self.corpus.search(self.owner, None, 'what should I do first after a theft of my own bike, please?')
        self.assertEqual([hit['id'] for hit in found['results']], [self.policy])
        self.assertEqual((found['results'][0]['excerpt'], found['results'][0]['match'], found['meaning']), (THEFT, 'meaning', True))
        both = self.corpus.search(self.owner, None, 'stolen vehicle')['results'][0]
        self.assertEqual(both['match'], 'words and meaning')
        self.assertEqual(self.corpus.search(self.owner, None, 'cooking rice')['results'], [])
        # A selected copy is searched by meaning too, and only that copy.
        self.assertEqual(self.corpus.search(self.owner, [self.rent], 'may I keep a dog')['results'][0]['excerpt'], PETS)
        self.assertEqual(self.corpus.search(self.owner, [self.rent], 'theft')['results'], [])

    def test_vectors_are_encrypted_owned_and_leave_with_the_copy(self):
        self.corpus.index_meaning(self.owner)
        self.assertNotIn(b'synthetic@', self.store.database.read_bytes())
        self.ingest(self.make_document(self.other, text=THEFT), self.other)
        self.assertEqual(self.corpus.search(self.other, None, 'stolen')['results'][0]['excerpt'], THEFT)
        self.assertFalse(any('match' in hit for hit in self.corpus.search(self.other, None, 'stolen')['results']))
        self.corpus.delete(self.owner, self.policy)
        self.assertEqual(self.vectors(), [self.rent])
        self.store.reset_owner(self.owner)
        self.assertEqual(self.vectors(), [])

    def test_words_still_answer_when_the_model_is_off_or_was_changed(self):
        self.corpus.index_meaning(self.owner)
        self.embedder.down = True
        found = self.corpus.search(self.owner, None, 'police')
        self.assertEqual(([hit['id'] for hit in found['results']], found['meaning']), ([self.policy], False))
        with self.assertRaises(EmbeddingUnavailable): self.corpus.index_meaning(self.owner)
        self.embedder.down = False; self.embedder.digest = 'b' * 64  # another model: old vectors are not compared with new ones
        with patch.object(self.corpus, '_index_soon') as soon:
            found = self.corpus.search(self.owner, None, 'theft claim')
        self.assertEqual((found['results'], found['meaning']), ([], False)); soon.assert_called_once()
        self.assertEqual(self.corpus.index_meaning(self.owner), 2)
        self.assertEqual(len(self.corpus.search(self.owner, None, 'theft claim')['results']), 1)

    def test_long_text_passages_line_up_with_their_vectors(self):
        text = 'Ordinary filler words only. ' * 60 + 'The vehicle was stolen at night. ' + 'More filler words here. ' * 60
        identity = self.ingest(self.make_document(text=text))['document']['id']
        self.corpus.index_meaning(self.owner)
        found = self.corpus.search(self.owner, [identity], 'theft')['results']
        self.assertTrue(found)
        self.assertTrue(all('stolen' in hit['excerpt'] and text[hit['start']:hit['end']] == hit['excerpt'] for hit in found))

    def test_a_question_needs_no_keywords_and_a_changed_file_is_refused(self):
        self.corpus.index_meaning(self.owner)
        class Local:
            def select(self, payload, *, deadline):
                return '{"state":"evidence","evidence":[0]}'
        answer = answer_question(self.corpus, self.owner, None, 'How soon must I report a theft?', local=Local())
        self.assertEqual((answer['status'], answer['results'][0]['excerpt']), ('excerpt_evidence', THEFT))
        class Deletes(Local):
            def select(inner, payload, *, deadline):
                self.corpus.delete(self.owner, self.policy)
                return super().select(payload, deadline=deadline)
        with self.assertRaises(corpus.SourceSelectionConflict):
            answer_question(self.corpus, self.owner, None, 'How soon must I report a theft?', local=Deletes())

    def test_chat_reads_a_stored_file_only_when_the_question_is_about_it(self):
        self.corpus.index_meaning(self.owner)
        seen = []
        class Local:
            model = 'synthetic'
            def reason(self, payload, **options):
                seen.append(payload)
                return 'Tell the police within 24 hours; the deductible is INR 1,000 [document-1].\nThe fine is INR 9,999 [document-1].'
        with patch.object(hybrid_intelligence, '_gemini_by_itself', return_value=False):
            answer = hybrid_intelligence.hybrid_answer(self.store, self.owner, 'what happens after a theft of my bike', local=Local())
            hybrid_intelligence.hybrid_answer(self.store, self.owner, 'tell me a joke about cooking', local=Local())
        given = [source for source in seen[0]['sources'] if source['classification'] == 'retained_document_excerpt']
        self.assertEqual([source['data'] for source in given], [{'text': THEFT}])  # no file name or link goes to the model
        self.assertFalse([source for source in seen[1]['sources'] if source['classification'] == 'retained_document_excerpt'])
        shown = next(source for source in answer['sources'] if source['ref'] == 'document-1')
        self.assertEqual((shown['data']['document'], shown['url']), ('Synthetic prospectus.pdf', shown['url']))
        self.client.force_login(self.owner)
        opened = self.client.get(shown['url']); self.assertEqual(opened.status_code, 200); opened.close()  # the link opens the file itself
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(shown['url']).status_code, 404)
        self.assertIn('INR 1,000', answer['answer'])
        self.assertNotIn('9,999', answer['answer'])  # a figure the file does not hold is removed

    def test_chat_keeps_a_question_about_a_stored_file_here_and_never_quotes_a_copy_that_went_meanwhile(self):
        self.corpus.index_meaning(self.owner)
        policy = self.policy
        class Local:
            model = 'synthetic'
            def reason(inner, payload, **options):
                self.corpus.delete(self.owner, policy)
                return 'Tell the police within 24 hours [document-1].'
        with patch('apps.ml_engine.services.memory_reasoning.answers_by_itself', return_value=True):  # Gemini is on
            self.assertTrue(hybrid_intelligence._gemini_by_itself(self.store, self.owner, 'what is the capital of France?'))
            self.assertFalse(hybrid_intelligence._gemini_by_itself(self.store, self.owner, 'what happens after a theft of a bike?'))
            with self.assertRaises(hybrid_intelligence.MemoryConflict):
                hybrid_intelligence.hybrid_answer(self.store, self.owner, 'what happens after a theft of a bike?', local=Local())
