"""Synthetic encrypted document lifecycle; no provider, financial mutation or production data."""
from datetime import datetime, timedelta
import json
from unittest.mock import Mock, patch

from cryptography.fernet import Fernet
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import Http404
from django.test import Client, TestCase
from django.utils import timezone

from apps.investments.models import InvestmentImportDocument
from apps.ml_engine.services.canonical_evidence import document_record_page, SourceSelectionConflict
from apps.ml_engine.services import document_corpus as corpus
from apps.ml_engine.services.persistent_memory import MemoryStore, MemoryConflict, _owner
from tests import test_canonical_evidence as fixtures
from tests.test_persistent_memory import SyntheticEmbeddings


class DocumentCorpusTests(TestCase):
    def setUp(self):
        fixtures.CanonicalEvidenceTests.setUp(self)
        self.embedder = Mock(embed=Mock(side_effect=AssertionError('No inference for document indexing')))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings', return_value=self.embedder))
        self.store = MemoryStore(settings.ALFRED_MEMORY_DIR, embedder=SyntheticEmbeddings())
        self.corpus = corpus.DocumentCorpus(self.store)
        self.document = self.make_document()
        self.client.force_login(self.owner)
        self.url = '/api/ai/document-corpus/'

    def make_document(self, user=None, text='LOCAL-CORPUS-SECRET. Exit load applies for thirty days. Past returns are not guaranteed.'):
        document = InvestmentImportDocument.objects.create(user=user or self.owner, file_name='Synthetic prospectus.pdf',
            uploaded_file=SimpleUploadedFile('synthetic.pdf', b'%PDF synthetic original'),
            parser_status='parsed', extracted_text=text)
        if user is None or user == self.owner:
            document.linked_investments.add(self.investment)
        return document

    def ingest(self, document=None, user=None, **changes):
        document = document or self.document; user = user or self.owner
        args = dict(catalog_token=document_record_page(user, 'investment', document.pk)['catalog_token'], consent=True, days=30)
        return self.corpus.ingest(user, 'investment', document.pk, **(args | changes))

    def search(self, identities, query='exit load', user=None):
        return self.corpus.search(user or self.owner, identities, query)

    def count(self):
        with self.store._transaction() as db:
            return db.execute('SELECT COUNT(*) FROM document_corpus').fetchone()[0]

    def test_consent_and_retention_are_explicit_and_no_record_is_written_on_rejection(self):
        for args in ({'consent':False}, {'consent':'true'}, {'days':True}, {'days':0}, {'days':corpus.MAX_RETENTION_DAYS+1}):
            with self.subTest(args=args), self.assertRaises(ValueError): self.ingest(**args)
        with self.assertRaises(ValueError): self.ingest(catalog_token='wrong-token')
        with self.assertRaises(Http404): self.ingest(self.make_document(self.other))
        self.assertEqual(self.count(), 0)

    def test_encrypted_index_survives_reopen_with_exact_citations_and_no_fact_or_history(self):
        before = list(type(self.investment).objects.values())
        result = self.ingest(); identity = result['document']['id']
        fresh = corpus.DocumentCorpus(MemoryStore(settings.ALFRED_MEMORY_DIR, embedder=SyntheticEmbeddings()))
        found = fresh.search(self.owner, [identity], 'EXIT load')
        self.assertEqual(len(found['results']), 1)
        hit = found['results'][0]
        self.assertEqual(hit['excerpt'], self.document.extracted_text[hit['start']:hit['end']])
        self.assertEqual(hit['document_id'], self.document.pk)
        self.assertEqual(hit['source_fingerprint'], result['document']['source_fingerprint'])
        response = self.client.get(hit['source_url']); self.assertEqual(response.status_code, 200); response.close()
        self.assertFalse(found['financial_authority']); self.assertFalse(found['full_text_qa'])
        self.assertNotIn(b'LOCAL-CORPUS-SECRET', self.store.database.read_bytes())
        self.assertNotIn(b'Synthetic prospectus', self.store.database.read_bytes())
        with self.store._transaction() as db:
            for table in ('memories', 'events', 'conversations', 'memory_sync'):
                self.assertEqual(db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0], 0)
        self.embedder.embed.assert_not_called()
        self.assertEqual(list(type(self.investment).objects.values()), before)
        self.assertTrue(fresh.list(self.owner)['rollback_requires_clear'])

    def test_multi_document_selection_is_owner_scoped_and_never_combines_partial_matches(self):
        first = self.ingest()['document']['id']
        second = self.ingest(self.make_document(text='Exit fees are discussed. Load estimates may be wrong.'))['document']['id']
        third = self.ingest(self.make_document(text='A different private topic.'))['document']['id']
        self.assertEqual({hit['id'] for hit in self.search([second, first])['results']}, {first, second})
        self.assertEqual(self.search([third])['results'], [])
        foreign = self.ingest(self.make_document(self.other), self.other)['document']['id']
        # An empty selection now searches every copy (see the next test); a selection must still be distinct and the owner's.
        for identities in ([foreign], [first,foreign], [first,first], [first,second,third,foreign], [True], 'all', {}):
            with self.subTest(ids=identities), self.assertRaises((ValueError, SourceSelectionConflict)):
                self.search(identities)
        self.assertEqual(self.corpus.list(self.other)['documents'][0]['id'], foreign)
        self.assertEqual(len(self.corpus.list(self.owner)['documents']), 3)

    def test_no_selection_searches_every_copy_of_this_owner_only_best_passages_first(self):
        first = self.ingest()['document']['id']
        second = self.ingest(self.make_document(text='Exit load, exit load and exit load again.'))['document']['id']
        self.ingest(self.make_document(text='Exit options only, nothing about the other word.'))
        foreign = self.ingest(self.make_document(self.other), self.other)['document']['id']
        everything = self.search(None)
        self.assertEqual([hit['id'] for hit in everything['results']], [second, first])  # most hits first; partial matches never
        self.assertEqual((everything['searched_documents'], everything['result_limit']), (3, corpus.RESULT_LIMIT_ALL))
        self.assertEqual(self.search([])['results'], everything['results'])
        self.assertEqual([hit['id'] for hit in self.search(None, user=self.other)['results']], [foreign])
        with self.assertRaises(ValueError):
            self.corpus.search(self.owner, None, None, full_context=True)

    def test_query_terms_do_not_match_across_documents_or_inside_words(self):
        first = self.ingest(self.make_document(text='Exit options only.'))['document']['id']
        second = self.ingest(self.make_document(text='Load options only.'))['document']['id']
        self.assertEqual(self.search([first,second])['results'], [])
        self.assertEqual(self.search([first], 'exiting')['results'], [])

    def test_document_and_financial_corrections_invalidate_and_remove_index(self):
        identity = self.ingest()['document']['id']
        self.investment.refresh_from_db()
        self.investment.current_value += 1; self.investment.save()
        with self.assertRaises(SourceSelectionConflict): self.search([identity])
        self.assertEqual(self.count(), 0)
        identity = self.ingest()['document']['id']
        self.document.extracted_text += ' Revised extraction.'; self.document.save()
        with self.assertRaises(SourceSelectionConflict): self.search([identity])
        self.assertEqual(self.count(), 0)

    def test_file_and_ownership_changes_invalidate_without_leaking_old_text(self):
        identity = self.ingest()['document']['id']
        with self.document.uploaded_file.open('wb') as stream: stream.write(b'%PDF changed source')
        self.assertEqual(self.corpus.list(self.owner)['documents'], [])
        with self.assertRaises(SourceSelectionConflict): self.search([identity])
        identity = self.ingest()['document']['id']
        InvestmentImportDocument.objects.filter(pk=self.document.pk).update(user=self.other)
        with self.assertRaises(SourceSelectionConflict): self.search([identity])
        self.assertEqual(self.count(), 0)

    def test_source_deleted_revokes_copy_immediately(self):
        self.ingest()
        self.document.delete()
        self.assertEqual(self.count(), 0)

    def test_search_rechecks_sources_after_matching_and_commits_invalidation(self):
        identity = self.ingest()['document']['id']; original = corpus.matching_passages
        def change(*args):
            InvestmentImportDocument.objects.filter(pk=self.document.pk).update(extracted_text='Changed during retrieval')
            return original(*args)
        with patch.object(corpus, 'matching_passages', side_effect=change), self.assertRaises(SourceSelectionConflict):
            self.search([identity])
        self.assertEqual(self.count(), 0)

    def test_reset_during_ingestion_cannot_recreate_a_copy(self):
        original = corpus.document_text
        def reset(*args, **kwargs):
            self.store.reset_owner(self.owner)
            return original(*args, **kwargs)
        with patch.object(corpus, 'document_text', side_effect=reset), self.assertRaises(MemoryConflict): self.ingest()
        self.assertEqual(self.count(), 0)

    def test_retention_can_shorten_but_never_extend_existing_expiry(self):
        identity = self.ingest()['document']['id']; now = timezone.now()
        self.store.set_retention(self.owner, 1)
        expiry = self.corpus.list(self.owner)['documents'][0]['expires_at']
        self.store.set_retention(self.owner, 30)
        self.assertEqual(self.corpus.list(self.owner)['documents'][0]['expires_at'], expiry)
        with patch.object(corpus.timezone, 'now', return_value=now + timedelta(days=2)):
            self.store.expire_all()
            with self.assertRaises(SourceSelectionConflict): self.search([identity])
        self.assertEqual(self.count(), 0)

    def test_owner_reset_and_restore_do_not_resurrect_document_knowledge(self):
        identity = self.ingest()['document']['id']
        foreign = self.ingest(self.make_document(self.other), self.other)['document']['id']
        self.store.reset_owner(self.owner); self.store.restore_owner(self.owner)
        self.assertEqual(self.corpus.list(self.owner)['documents'], [])
        with self.assertRaises(SourceSelectionConflict): self.search([identity])
        self.assertEqual(self.corpus.list(self.other)['documents'][0]['id'], foreign)

    def test_missing_key_is_not_regenerated_and_corruption_is_preserved(self):
        identity = self.ingest()['document']['id']; original = self.store.key_file.read_bytes()
        preserved = self.store.key_file.with_suffix('.preserved')
        self.store.key_file.rename(preserved)
        try:
            with self.assertRaises(RuntimeError): self.corpus.list(self.owner)
            self.assertFalse(self.store.key_file.exists()); self.assertEqual(self.count(), 1)
            response = self.client.get(self.url)
            self.assertEqual(response.status_code, 503); self.assertNotIn('LOCAL-CORPUS-SECRET', response.content.decode())
        finally:
            preserved.rename(self.store.key_file)
        self.assertEqual(self.store.key_file.read_bytes(), original)
        with self.store._transaction() as db: db.execute('UPDATE document_corpus SET record=? WHERE id=?', (b'corrupt', identity))
        with self.assertRaises(RuntimeError): self.search([identity])
        self.assertEqual(self.count(), 1)
        with self.store._transaction() as db: self.assertEqual(db.execute('SELECT record FROM document_corpus').fetchone()[0], b'corrupt')

    def test_ciphertext_cannot_be_transplanted_between_owners(self):
        identity = self.ingest()['document']['id']
        with self.store._transaction() as db:
            db.execute('UPDATE document_corpus SET owner=? WHERE id=?', (_owner(self.other), identity))
        with self.assertRaises(RuntimeError): self.corpus.list(self.other)
        self.assertEqual(self.count(), 1)

    def test_quota_rejection_preserves_previous_copy_and_enforces_token_and_global_limits(self):
        identity = self.ingest()['document']['id']
        with patch.object(corpus, 'MAX_OWNER_BYTES', 0), self.assertRaises(ValueError): self.ingest()
        self.assertEqual(self.search([identity])['results'][0]['id'], identity)
        with patch.object(corpus, 'MAX_TOKENS', 1), self.assertRaises(ValueError): self.ingest()
        with patch.object(corpus, 'MAX_GLOBAL_DOCUMENTS', 1), self.assertRaises(ValueError):
            self.ingest(self.make_document(self.other), self.other)
        self.assertEqual(self.count(), 1)

    def test_api_auth_csrf_validation_no_store_and_owner_delete(self):
        unauthenticated = Client()
        self.assertEqual(unauthenticated.get(self.url).status_code, 403)
        client = Client(enforce_csrf_checks=True); client.force_login(self.owner)
        data = dict(kind='investment', document_id=self.document.pk,
            catalog_token=document_record_page(self.owner,'investment',self.document.pk)['catalog_token'], consent=True, days=7)
        self.assertEqual(client.post(self.url, data, content_type='application/json').status_code, 403)
        client.get('/documents/'); token = client.cookies['csrftoken'].value
        response = client.post(self.url, data, content_type='application/json', HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn('no-store', response['Cache-Control'])
        identity = response.json()['document']['id']
        found = client.post(self.url+'search/', dict(ids=[identity],query='exit load'), content_type='application/json', HTTP_X_CSRFTOKEN=token)
        self.assertEqual(found.status_code, 200); self.assertTrue(found.json()['results'])
        self.assertEqual(client.post(self.url+'?query=secret', data, content_type='application/json', HTTP_X_CSRFTOKEN=token).status_code, 400)
        self.client.force_login(self.other)
        self.assertEqual(self.client.delete(self.url+identity+'/').status_code, 404)
        self.assertEqual(client.delete(self.url+identity+'/').status_code, 403)
        self.assertEqual(client.delete(self.url+identity+'/', HTTP_X_CSRFTOKEN=token).status_code, 200)
        self.assertEqual(self.count(), 0)

    def test_bank_text_layer_is_indexed_but_scans_and_foreign_parent_accounts_are_refused(self):
        from apps.expenses.models import BankAccount, StatementUpload
        from tests.test_document_knowledge import text_pdf, image_pdf
        document = StatementUpload.objects.create(user=self.owner, bank_account=self.account,
            source='bank_statement', file_name='Synthetic bank.pdf', parser_status='parsed',
            original_file=SimpleUploadedFile('bank.pdf', text_pdf()))
        def ingest():
            token = document_record_page(self.owner, 'expense', document.pk)['catalog_token']
            return self.corpus.ingest(self.owner, 'expense', document.pk, catalog_token=token, consent=True, days=1)
        identity = ingest()['document']['id']
        with patch.object(corpus, 'document_text', side_effect=AssertionError('Search must use the retained index')):
            found = self.search([identity], 'maintenance waiver')['results'][0]
        self.assertEqual(found['text_origin'], 'original_text_layer')
        self.assertIn('Annual maintenance waiver applies.', found['excerpt'])
        foreign = BankAccount.objects.create(user=self.other, account_number='SYNTHETIC-FOREIGN')
        StatementUpload.objects.filter(pk=document.pk).update(bank_account=foreign)
        with self.assertRaises(SourceSelectionConflict): self.search([identity], 'maintenance waiver')
        self.assertEqual(self.count(), 0)
        with self.assertRaises(Http404): ingest()
        document.bank_account = self.account; document.save()
        document.original_file.save('scan.pdf', SimpleUploadedFile('scan.pdf', image_pdf()))
        self.assertFalse(ingest()['stored']); self.assertEqual(self.count(), 0)

    def test_count_linked_record_text_and_global_byte_limits_do_not_discard_existing_copy(self):
        identity = self.ingest()['document']['id']
        with patch.object(corpus, 'MAX_DOCUMENTS', 1), self.assertRaises(ValueError):
            self.ingest(self.make_document())
        with patch.object(corpus, 'MAX_LINKED_RECORDS', 0), self.assertRaises(ValueError): self.ingest()
        with patch.object(corpus, 'MAX_GLOBAL_BYTES', 0), self.assertRaises(ValueError): self.ingest()
        oversized = self.make_document(text='x' * (corpus.TEXT_BYTES + 1))
        self.assertFalse(self.ingest(oversized)['stored'])
        self.assertEqual(self.search([identity])['results'][0]['id'], identity)
        self.assertEqual(self.count(), 1)

    def test_authenticated_but_invalid_index_and_corrupt_wrapped_key_are_preserved(self):
        identity = self.ingest()['document']['id']
        with self.store._transaction() as db:
            wrapped, ciphertext = db.execute('SELECT wrapped,record FROM document_corpus WHERE id=?', (identity,)).fetchone()
            cipher = Fernet(self.store._cipher(db).decrypt(wrapped))
            record = json.loads(cipher.decrypt(ciphertext))
            record['index']['exit'][0][1] += 1
            db.execute('UPDATE document_corpus SET record=? WHERE id=?', (cipher.encrypt(json.dumps(record).encode()), identity))
        with self.assertRaises(RuntimeError): self.search([identity])
        self.assertEqual(self.count(), 1)
        with self.store._transaction() as db:
            db.execute('UPDATE document_corpus SET record=?,wrapped=? WHERE id=?', (ciphertext, b'corrupt-key', identity))
        with self.assertRaises(RuntimeError): self.corpus.list(self.owner)
        self.assertEqual(self.count(), 1)

    def test_source_change_during_ingestion_cannot_store_old_text(self):
        original = corpus.document_text
        def change(*args, **kwargs):
            result = original(*args, **kwargs)
            InvestmentImportDocument.objects.filter(pk=self.document.pk).update(extracted_text='Changed after extraction')
            return result
        with patch.object(corpus, 'document_text', side_effect=change), self.assertRaises(SourceSelectionConflict): self.ingest()
        self.assertEqual(self.count(), 0)

    def test_account_clear_and_deletion_revoke_only_that_owners_copies(self):
        self.ingest()
        foreign = self.ingest(self.make_document(self.other), self.other)['document']['id']
        response = self.client.post('/api/users/profile/clear-data/', {}, content_type='application/json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.corpus.list(self.owner)['documents'], [])
        self.assertEqual(self.corpus.list(self.other)['documents'][0]['id'], foreign)
        self.other.delete()
        self.assertEqual(self.count(), 0)

    def test_general_utf8_upload_retains_encrypted_original_and_exact_search_citations(self):
        from base64 import b64encode
        from hashlib import sha256
        from apps.expenses.models import Expense
        from apps.loans.models import Loan
        before = [list(model.objects.values()) for model in (Expense, Loan, type(self.investment))]
        raw = b'\xef\xbb\xbfSYNTHETIC-UPLOAD-SECRET. Exit load caf\xc3\xa9 Stra\xc3\x9fe. <script>untrusted()</script>'
        result = self.corpus.upload(self.owner, SimpleUploadedFile('Synthetic notes.txt', raw), consent=True, days=7)
        source = result['document']; identity = source['id']
        self.assertEqual(source['source_fingerprint'], sha256(raw).hexdigest())
        found = self.search([identity], 'CAFÉ STRASSE')['results'][0]
        text = raw.decode('utf-8-sig')
        self.assertEqual(found['excerpt'], text[found['start']:found['end']])
        self.assertEqual(self.corpus.original(self.owner, identity)[1], raw)
        response = self.client.get(source['source_url'])
        try:
            self.assertEqual(response.status_code, 200)
            self.assertEqual(b''.join(response.streaming_content), raw)
            self.assertEqual(response['Cache-Control'], 'no-store, private')
            self.assertEqual(response['X-Content-Type-Options'], 'nosniff')
            self.assertIn('attachment;', response['Content-Disposition'])
            self.assertEqual(response['Content-Type'], 'text/plain; charset=utf-8')
        finally: response.close()
        database = self.store.database.read_bytes()
        self.assertNotIn(raw, database); self.assertNotIn(b64encode(raw), database)
        self.assertNotIn(b'Synthetic notes', database)
        self.assertEqual([list(model.objects.values()) for model in (Expense, Loan, type(self.investment))], before)
        with self.store._transaction() as db:
            for table in ('memories', 'events', 'conversations', 'memory_sync'):
                self.assertEqual(db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0], 0)
        self.embedder.embed.assert_not_called()

    def test_general_pdf_uses_its_text_layer_and_scans_are_read_by_local_ocr(self):
        import fitz
        from tests.test_document_knowledge import text_pdf, image_pdf
        raw = text_pdf()
        source = self.corpus.upload(self.owner, SimpleUploadedFile('Synthetic general.pdf', raw), consent=True, days=1)['document']
        found = self.search([source['id']], 'maintenance waiver')['results'][0]
        self.assertEqual(found['text_origin'], 'uploaded_pdf_text_layer')
        self.assertIn('Annual maintenance waiver applies.', found['excerpt'])
        self.assertEqual(self.corpus.original(self.owner, source['id'])[1], raw)
        with fitz.open(stream=image_pdf(), filetype='pdf') as raster:
            scanned_bytes = raster.tobytes(deflate=True)
        self.assertLess(len(scanned_bytes), corpus.MAX_UPLOAD_BYTES)
        held = self.corpus.upload(self.owner, SimpleUploadedFile('Synthetic scan.pdf', scanned_bytes), consent=True, days=1)
        self.assertEqual((held['stored'], held['status']), (False, 'reading')); self.assertEqual(self.count(), 1)
        # DOC-07: held encrypted with the vault key until the background reader stores it
        folder = self.corpus._scans(self.owner)
        self.assertNotIn(b'Synthetic scan', b''.join(path.read_bytes() for path in folder.iterdir()))
        self.assertNotIn(scanned_bytes[200:400], (folder / f"{held['scan']}.scan").read_bytes())
        self.assertEqual([(s['document_name'], s['state']) for s in self.corpus.list(self.owner)['scans']], [('Synthetic scan.pdf', 'reading')])
        self.assertEqual(self.corpus.list(self.other)['scans'], [])
        with self.assertRaises(Http404): self.corpus.read_scan(self.other, held['scan'])  # owner isolation
        self.assertEqual(self.corpus.read_scan(self.owner, held['scan'])['state'], 'done')  # a scan is read by local OCR, never a cloud service
        self.assertEqual(self.count(), 2); self.assertEqual(list(folder.iterdir()), []); self.assertEqual(self.corpus.scans(self.owner), [])
        found = self.search([held['scan']], 'maintenance')['results'][0]
        self.assertEqual(found['text_origin'], 'scanned_pdf_local_ocr')
        self.assertIn('maintenance', found['excerpt'].lower())
        self.assertEqual(self.corpus.original(self.owner, held['scan'])[1], scanned_bytes)
        white = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 50, 50), 0)
        white.clear_with(255)  # a new pixmap holds leftover memory, which OCR read as text after other tests (CI 274-276)
        with fitz.open() as blank:
            blank.new_page().insert_image(fitz.Rect(0, 0, 200, 200), pixmap=white)
            empty = blank.tobytes()
        blank = self.corpus.upload(self.owner, SimpleUploadedFile('Synthetic blank.pdf', empty), consent=True, days=1)
        failed = self.corpus.read_scan(self.owner, blank['scan'])
        self.assertEqual((failed['state'], failed['note']), ('failed', 'No readable text was found on the scanned pages.'))
        self.assertEqual(self.count(), 2)  # nothing readable: nothing kept
        self.assertEqual([s['state'] for s in self.corpus.scans(self.owner)], ['failed'])
        self.assertFalse((folder / f"{blank['scan']}.scan").exists())  # the refused scan's bytes are gone
        self.assertEqual(self.client.delete(f"/api/ai/document-corpus/{blank['scan']}/").status_code, 200)
        self.assertEqual(self.corpus.scans(self.owner), [])

    def test_scans_waiting_are_capped_per_person_and_a_reader_that_never_finished_shows_as_failed(self):
        import fitz
        from tests.test_document_knowledge import image_pdf
        with fitz.open(stream=image_pdf(), filetype='pdf') as raster:
            scanned = raster.tobytes(deflate=True)
        held = [self.corpus.upload(self.owner, SimpleUploadedFile(f'Scan {n}.pdf', scanned), consent=True, days=1)['scan']
                for n in range(corpus.SCANS_WAITING)]
        with self.assertRaisesRegex(ValueError, 'already waiting'):
            self.corpus.upload(self.owner, SimpleUploadedFile('One more.pdf', scanned), consent=True, days=1)
        self.corpus.upload(self.other, SimpleUploadedFile('Other person.pdf', scanned), consent=True, days=1)  # their own cap
        later = timezone.now() + timedelta(seconds=2 * corpus.OCR_SECONDS + 301)
        with patch('apps.ml_engine.services.document_corpus.timezone.now', return_value=later):
            self.assertEqual({s['state'] for s in self.corpus.scans(self.owner)}, {'failed'})
        self.corpus.delete(self.owner, held[0])
        with self.assertRaises(Http404): self.corpus.delete(self.other, held[1])
        self.assertEqual(len(self.corpus.scans(self.owner)), corpus.SCANS_WAITING - 1)

    def test_general_upload_validates_consent_encoding_format_and_size_without_storage(self):
        from alfred_ai.services.upload_limits import UploadLimitExceeded
        for name,raw,changes in (('notes.txt',b'Exit load',{'consent':False}),
                ('notes.txt',b'Exit load',{'days':corpus.MAX_RETENTION_DAYS+1}), ('notes.txt',b'\xff\xfe',{}),
                ('notes.txt',b'Private\0binary',{}), ('notes.html',b'<p>Untrusted</p>',{}),
                ('x'*157+'.txt',b'Private text',{})):
            with self.subTest(name=name,changes=changes), self.assertRaises(ValueError):
                self.corpus.upload(self.owner, SimpleUploadedFile(name,raw), **(dict(consent=True,days=1)|changes))
        for raw in (b'x'*(corpus.MAX_UPLOAD_BYTES+1), b'x'*(corpus.TEXT_BYTES+1)):
            with self.assertRaises(UploadLimitExceeded):
                self.corpus.upload(self.owner, SimpleUploadedFile('notes.txt',raw), consent=True, days=1)
        self.assertFalse(self.corpus.upload(self.owner, SimpleUploadedFile('empty.txt',b' \n'), consent=True, days=1)['stored'])
        with self.assertRaises(ValueError):
            self.corpus.upload(self.owner, SimpleUploadedFile(None,b'Private text'), consent=True, days=1)
        self.assertEqual(self.count(), 0)

    def test_general_original_is_owner_scoped_expiry_and_deletion_remove_original_too(self):
        source = self.corpus.upload(self.owner, SimpleUploadedFile('notes.txt',b'Exit load'), consent=True, days=1)['document']
        with self.assertRaises(Http404): self.corpus.original(self.other, source['id'])
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(source['source_url']).status_code, 404)
        self.client.force_login(self.owner)
        with patch.object(corpus.timezone, 'now', return_value=timezone.now()+timedelta(days=2)):
            with self.assertRaises(Http404): self.corpus.original(self.owner, source['id'])
        self.assertEqual(self.client.get(source['source_url']).status_code, 404)
        self.assertEqual(self.count(), 0)
        source = self.corpus.upload(self.owner, SimpleUploadedFile('notes.txt',b'Exit load'), consent=True, days=1)['document']
        self.corpus.delete(self.owner, source['id'])
        with self.assertRaises(Http404): self.corpus.original(self.owner, source['id'])
        self.assertEqual(self.count(), 0)
        source = self.corpus.upload(self.owner, SimpleUploadedFile('notes.txt',b'Exit load'), consent=True, days=30)['document']
        self.store.set_retention(self.owner, 1)
        listed = self.corpus.list(self.owner)['documents'][0]
        self.assertLessEqual(datetime.fromisoformat(listed['expires_at']), timezone.now()+timedelta(days=1))
        self.store.reset_owner(self.owner); self.store.restore_owner(self.owner)
        with self.assertRaises(Http404): self.corpus.original(self.owner, source['id'])

    def test_general_original_tampering_is_preserved_and_reset_during_extraction_is_rejected(self):
        source = self.corpus.upload(self.owner, SimpleUploadedFile('notes.txt',b'Exit load'), consent=True, days=1)['document']
        with self.store._transaction() as db:
            wrapped, ciphertext = db.execute('SELECT wrapped,record FROM document_corpus WHERE id=?', (source['id'],)).fetchone()
            cipher = Fernet(self.store._cipher(db).decrypt(wrapped))
            record = json.loads(cipher.decrypt(ciphertext)); record['original'] = 'eA=='
            db.execute('UPDATE document_corpus SET record=? WHERE id=?', (cipher.encrypt(json.dumps(record).encode()), source['id']))
        with self.assertRaises(RuntimeError): self.corpus.original(self.owner, source['id'])
        self.assertEqual(self.count(), 1)
        self.corpus.delete(self.owner, source['id'])
        def reset(*args):
            self.store.reset_owner(self.owner)
            return dict(text='Exit load', method='synthetic_bounded_parser')
        with patch.object(corpus, 'run_bounded_parser', side_effect=reset), self.assertRaises(MemoryConflict):
            self.corpus.upload(self.owner, SimpleUploadedFile('notes.pdf',b'%PDF synthetic'), consent=True, days=1)
        self.assertEqual(self.count(), 0)

    def test_general_upload_api_rejects_bad_fields_and_requires_session_and_csrf(self):
        url = self.url+'upload/'
        def data(): return dict(file=SimpleUploadedFile('notes.txt',b'Exit load'), consent='true', days='7')
        self.assertEqual(Client().post(url,data()).status_code, 403)
        client = Client(enforce_csrf_checks=True); client.force_login(self.owner)
        self.assertEqual(client.post(url,data()).status_code, 403)
        client.get('/documents/'); token = client.cookies['csrftoken'].value
        for changes in ({'consent':'yes'}, {'days':'1.0'}, {'days':'01x'}, {'days':['1','2']},
                {'days':SimpleUploadedFile('days.txt',b'1')}, {'file':'not-a-file'}, {'other':'private'},
                {'file':[SimpleUploadedFile('a.txt',b'One'),SimpleUploadedFile('b.txt',b'Two')]}):
            with self.subTest(keys=list(changes)):
                self.assertEqual(client.post(url,data()|changes, HTTP_X_CSRFTOKEN=token).status_code, 400)
        response = client.post(url,data(), HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(self.count(), 1)
