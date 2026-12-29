"""Owner-consented unverified text/index in the existing Windows vault, never sync facts."""
from datetime import datetime, timedelta
from base64 import b64encode, b64decode
from hashlib import sha256
from itertools import islice
import json
from math import log
from pathlib import Path
import re
import time
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.cache import cache
from django.http import Http404
from django.core.files.uploadedfile import UploadedFile
from django.utils import timezone

from alfred_ai.services.bounded_parser import run_bounded_parser
from alfred_ai.services.upload_limits import UploadLimitExceeded
from .canonical_evidence import _discovery_catalog, SourceSelectionConflict
from .document_knowledge import (document_text, matching_passages, _passages, _terms, TEXT_BYTES, RESULT_LIMIT, EVIDENCE_LIMITATION,
    PASSAGE_CHARS, OVERLAP_CHARS)
from .local_embeddings import EmbeddingUnavailable
from .memory_sync import valid_id
from .persistent_memory import _owner, MemoryConflict

# Owner decision 2026-11-12: limits come from config/local.env (alfred_ai/settings.py), with generous defaults.
MAX_DOCUMENTS = max(1, settings.ALFRED_DOCUMENT_KNOWLEDGE_MAX_DOCUMENTS)
OCR_PAGES = max(1, settings.ALFRED_DOCUMENT_KNOWLEDGE_OCR_PAGES)
OCR_SECONDS = max(90, settings.ALFRED_DOCUMENT_KNOWLEDGE_OCR_SECONDS)
SCANS_WAITING = 5  # scans held for reading per person at one time
MAX_GLOBAL_DOCUMENTS = max(128, 8 * MAX_DOCUMENTS)
MAX_UPLOAD_BYTES = max(512 * 1024, settings.ALFRED_DOCUMENT_KNOWLEDGE_MAX_UPLOAD_BYTES)
MAX_TOKENS = max(20000, TEXT_BYTES // 4)
# Base64 original + text + span index ([start,end] is about 20 bytes a word) + metadata.
MAX_RECORD_BYTES = 2 * MAX_UPLOAD_BYTES + 2 * TEXT_BYTES + 24 * MAX_TOKENS + 1024 * 1024
MAX_OWNER_BYTES = MAX_GLOBAL_BYTES = max(32 * 1024 * 1024, settings.ALFRED_DOCUMENT_KNOWLEDGE_MAX_STORAGE_BYTES)
MAX_RETENTION_DAYS = max(1, settings.ALFRED_DOCUMENT_KNOWLEDGE_RETENTION_DAYS)
RESULT_LIMIT_ALL = max(RESULT_LIMIT, settings.ALFRED_DOCUMENT_KNOWLEDGE_RESULT_LIMIT)
MAX_LINKED_RECORDS = 256
# shortcut: a whole-file question reads at most this many passages, about 200,000 letters or 70 pages; raise it with the time limit.
WHOLE_PASSAGES = 400
MEANING_FLOOR = 0.25  # measured 2026-12-23 on made-up files: unrelated questions reached 0.23, related ones started at 0.36
CHAT_FLOOR = 0.35  # a chat question reads a stored file only when a passage is plainly about it
OWN_FLOOR = 0.27  # "my" or "I" makes it personal: such questions came to 0.28-0.60 of the right file (measured 2026-12-23)
OWN = re.compile(r'\b(?:my|mine|i|me|we|our)\b', re.I)
MEANING_SECONDS = 10  # a busy local model must not hold up a search: whole words answer instead
EMBED_BATCH = 16
FUSION = 60  # reciprocal rank fusion's usual constant: a passage high in both lists comes first
LIMITATION = (EVIDENCE_LIMITATION + 'Only explicitly selected local encrypted copies are searched. '
    'With no selection, the most relevant passages across all your retained copies are searched. '
    'Passages are found by whole words and by meaning, using a small model on this PC; no verified memory, conversation history '
    'or cloud service is used. Missing matches do not prove absence. '
    'Linked financial sources are checked again on access; changed/unavailable copies are removed. '
    'Uploaded originals remain encrypted with their index until deletion or expiry. Scanned PDFs are read by local OCR on this PC (first six pages), which can misread characters.')


def source_revision(user, kind, document_id):
    _, rows, stamp, count = _discovery_catalog(user, kind, document_id)
    if count > MAX_LINKED_RECORDS:
        raise ValueError('The document exceeds the linked-record revision limit.')
    digest = sha256(); size = 0
    for row in rows.order_by('pk').values().iterator(chunk_size=64):
        encoded = json.dumps(row, sort_keys=True, allow_nan=False, default=str).encode()
        size += len(encoded)
        if size > MAX_RECORD_BYTES:
            raise ValueError('The source revision exceeds its size limit.')
        digest.update(len(encoded).to_bytes(8, 'big')); digest.update(encoded)
    return dict(stamp, linked_records=digest.hexdigest())


def _encoded(record):
    encoded = json.dumps(record, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    if len(encoded) > MAX_RECORD_BYTES:
        raise ValueError('The document index exceeds its size limit.')
    return encoded


def dispatch(task, *args):
    """Queue for the worker; skipped under the test runner, where tests call the reader themselves."""
    import sys
    if any(arg in {'test', 'makemigrations', 'migrate'} for arg in sys.argv[1:]):
        return
    task.delay(*args)


class DocumentCorpus:
    def __init__(self, store):
        self.store = store

    def _rows(self, db, owner):
        rows = db.execute('SELECT id,wrapped,record FROM document_corpus WHERE owner=? ORDER BY id LIMIT ?',
            (owner, MAX_DOCUMENTS + 1)).fetchall()
        if len(rows) > MAX_DOCUMENTS:
            raise RuntimeError('Document knowledge count exceeds its limit; existing data is preserved.')
        return rows

    def _decode(self, db, owner, identity, wrapped, ciphertext):
        try:
            if len(ciphertext) > 2 * MAX_RECORD_BYTES or len(wrapped) > 1024:
                raise ValueError()
            cipher = Fernet(self.store._cipher(db).decrypt(wrapped))
            record = json.loads(cipher.decrypt(ciphertext))
            if (record['schema'] != 'document-corpus-v1' or record['owner'] != owner or record['id'] != identity
                    or record['verified'] is not False or record['financial_authority'] is not False
                    or record['source']['kind'] not in ('expense', 'loan', 'investment', 'upload')
                    or not isinstance(record['revision'], dict)
                    or not isinstance(record['text'], str) or len(record['text'].encode()) > TEXT_BYTES
                    or sha256(record['text'].encode()).hexdigest() != record['text_digest']
                    or not isinstance(record['index'], dict)
                    or any(not isinstance(key, str) or not isinstance(spans, list) for key, spans in record['index'].items())
                    or sum(map(len, record['index'].values())) > MAX_TOKENS):
                raise ValueError()
            if record['source']['kind'] == 'upload':
                original = b64decode(record['original'], validate=True)
                if (not 0 < len(original) <= MAX_UPLOAD_BYTES or record['source']['document_id'] != identity
                        or record['source']['original_format'] not in ('pdf', 'txt')
                        or sha256(original).hexdigest() != record['source']['source_fingerprint']
                        or record['revision'] != {'original': record['source']['source_fingerprint']}
                        or record['source']['source_url'] != f'/api/ai/document-corpus/{identity}/original/'):
                    raise ValueError()
            elif type(record['source']['document_id']) is not int or record['source']['document_id'] < 1:
                raise ValueError()
            for term, spans in record['index'].items():
                previous = -1
                for span in spans:
                    if (not isinstance(span, list) or len(span) != 2 or any(type(n) is not int for n in span)
                            or not previous < span[0] < span[1] <= len(record['text'])
                            or record['text'][span[0]:span[1]].casefold() != term):
                        raise ValueError()
                    previous = span[0]
            created, expiry = (datetime.fromisoformat(record[key]) for key in ('created_at', 'expires_at'))
            if created.tzinfo is None or expiry.tzinfo is None or not created < expiry <= created + timedelta(days=MAX_RETENTION_DAYS):
                raise ValueError()
            _encoded(record)
            return record
        except (InvalidToken, ValueError, TypeError, KeyError, AttributeError):
            raise RuntimeError('Document knowledge verification failed; existing data is preserved.') from None

    def _prune(self, db, owner):
        now = timezone.now(); days = min(MAX_RETENTION_DAYS, self.store._retention(db, owner))
        for identity, wrapped, ciphertext in self._rows(db, owner):
            record = self._decode(db, owner, identity, wrapped, ciphertext)
            expiry = min(datetime.fromisoformat(record['expires_at']),
                datetime.fromisoformat(record['created_at']) + timedelta(days=days))
            if expiry <= now:
                db.execute('DELETE FROM document_corpus WHERE id=? AND owner=?', (identity, owner))
            elif expiry < datetime.fromisoformat(record['expires_at']):
                record['expires_at'] = expiry.isoformat()
                cipher = Fernet(self.store._cipher(db).decrypt(wrapped))
                db.execute('UPDATE document_corpus SET record=? WHERE id=? AND owner=?',
                    (cipher.encrypt(_encoded(record)), identity, owner))

    def _clear(self, db, owner):
        if db.execute('SELECT 1 FROM document_corpus WHERE owner=?', (owner,)).fetchone():
            self.store._cipher(db)
            db.execute('DELETE FROM document_corpus WHERE owner=?', (owner,))

    def _live(self, db, user, records):
        owner = _owner(user); live = []
        for record in records:
            if record['source']['kind'] == 'upload':
                live.append(record)
                continue
            try:
                current = source_revision(user, record['source']['kind'], record['source']['document_id'])
            except (Http404, ValueError):
                current = None
            if current != record['revision']:
                db.execute('DELETE FROM document_corpus WHERE id=? AND owner=?', (record['id'], owner))
            else:
                live.append(record)
        return live

    @staticmethod
    def _summary(record):
        return dict(record['source'], id=record['id'], created_at=record['created_at'], expires_at=record['expires_at'])

    def list(self, user):
        owner = _owner(user); scans = self.scans(user)  # read before the vault transaction below; it opens its own
        with self.store._transaction() as db:
            self.store._cipher(db); self._prune(db, owner)
            records = [self._decode(db, owner, *row) for row in self._rows(db, owner)]
            records = self._live(db, user, records)
            return dict(documents=[self._summary(record) for record in records], maximum_documents=MAX_DOCUMENTS,
                maximum_selected=MAX_DOCUMENTS, maximum_retention_days=min(MAX_RETENTION_DAYS, self.store._retention(db, owner)),
                result_limit=RESULT_LIMIT_ALL, local_ai_timeout_seconds=settings.ALFRED_LOCAL_AI_TIMEOUT_SECONDS,
                maximum_text_bytes=TEXT_BYTES, maximum_index_tokens=MAX_TOKENS, maximum_owner_bytes=MAX_OWNER_BYTES,
                maximum_linked_records=MAX_LINKED_RECORDS, maximum_upload_bytes=MAX_UPLOAD_BYTES,
                maximum_record_bytes=MAX_RECORD_BYTES, scans=scans, ocr_pages=OCR_PAGES,
                rollback_requires_clear=bool(records), limitation=LIMITATION)

    def _begin(self, user, consent, days):
        owner = _owner(user)
        if consent is not True or type(days) is not int or not 1 <= days <= MAX_RETENTION_DAYS:
            raise ValueError(f'Explicit local document consent and 1–{MAX_RETENTION_DAYS} days retention are required.')
        with self.store._transaction() as db:
            self.store._cipher(db)
            return db.execute('SELECT epoch FROM owner_epochs WHERE owner=?', (owner,)).fetchone()

    def ingest(self, user, kind, document_id, *, catalog_token, consent, days):
        if kind not in ('expense', 'loan', 'investment') or type(document_id) is not int or document_id < 1:
            raise ValueError('Choose a supported owned document.')
        epoch = self._begin(user, consent, days)
        revision = source_revision(user, kind, document_id)
        source, text, _ = document_text(user, kind, document_id, catalog_token=catalog_token)
        if source['status'] != 'searched':
            return dict(stored=False, **source, limitation=LIMITATION)
        return self._save(user, source, text, revision, days, epoch)

    def upload(self, user, upload, *, consent, days):
        epoch = self._begin(user, consent, days)
        if not isinstance(upload, UploadedFile) or not isinstance(upload.name, str):
            raise ValueError('Choose one PDF or UTF-8 text file.')
        name = Path(upload.name.replace('\\', '/')).name
        extension = Path(name).suffix.lower()
        if not name.strip() or len(name) > 160 or any(ord(c) < 32 or ord(c) == 127 for c in name) or extension not in ('.pdf', '.txt'):
            raise ValueError('Choose a PDF or UTF-8 .txt file with a short valid name.')
        upload.seek(0); raw = upload.read(MAX_UPLOAD_BYTES + 1)
        if len(raw) > MAX_UPLOAD_BYTES:
            raise UploadLimitExceeded()
        origin = 'uploaded_pdf_text_layer' if extension == '.pdf' else 'uploaded_utf8_text'
        if extension == '.pdf':
            parsed = run_bounded_parser('document_text_layer', raw, name)
            if not parsed['text'].strip():  # a scanned PDF: local OCR reads it in the background (DOC-07)
                return self._hold_scan(user, name, raw, days, epoch)
            text, method = parsed['text'], parsed['method']
        else:
            try:
                text = raw.decode('utf-8-sig')
            except UnicodeError:
                raise ValueError('Text documents must use UTF-8 encoding.') from None
            if any(ord(c) < 32 and c not in '\n\r\t' or ord(c) == 127 for c in text):
                raise ValueError('Binary/control characters are not supported in text documents.')
            method = 'utf8_text'
        if len(text.encode()) > TEXT_BYTES:
            raise UploadLimitExceeded()
        if not text.strip():
            return dict(stored=False, status='extraction_unavailable', limitation=LIMITATION)
        identity = uuid4().hex; fingerprint = sha256(raw).hexdigest()
        source = dict(status='searched', kind='upload', document_id=identity, document_name=name,
            source_fingerprint=fingerprint, source_url=f'/api/ai/document-corpus/{identity}/original/',
            text_origin=origin,
            original_format=extension[1:], extraction_method=method)
        return self._save(user, source, text, {'original': fingerprint}, days, epoch, original=raw)

    def _scans(self, user):
        return self.store.directory / 'document-scans' / _owner(user)

    def _hold_scan(self, user, name, raw, days, epoch):
        """Keep the scan encrypted with the vault key until the background reader has stored or refused it."""
        from alfred_private_storage import private_directory
        folder = self._scans(user)
        private_directory(folder.parent); private_directory(folder)
        if len(list(folder.glob('*.meta'))) >= SCANS_WAITING:
            raise ValueError(f'{SCANS_WAITING} scans are already waiting to be read. Try again when they are done.')
        identity = uuid4().hex
        meta = dict(name=name, days=days, epoch=list(epoch) if epoch else None, state='reading', started=timezone.now().isoformat())
        with self.store._transaction() as db:
            cipher = self.store._cipher(db)
            (folder / f'{identity}.scan').write_bytes(cipher.encrypt(raw))
            (folder / f'{identity}.meta').write_bytes(cipher.encrypt(json.dumps(meta).encode()))
        from apps.ml_engine.tasks import read_scan_task
        dispatch(read_scan_task, user.pk, identity)
        return dict(stored=False, status='reading', scan=identity, limitation=LIMITATION)

    def _scan_meta(self, user, identity):
        if not valid_id(identity):
            raise Http404
        path = self._scans(user) / f'{identity}.meta'
        with self.store._transaction() as db:
            try:
                return path, json.loads(self.store._cipher(db).decrypt(path.read_bytes()))
            except (OSError, InvalidToken, ValueError):
                raise Http404 from None

    def read_scan(self, user, identity):
        """The background reader: local OCR of up to OCR_PAGES pages within OCR_SECONDS, then the usual encrypted save."""
        path, meta = self._scan_meta(user, identity)
        raw_path = path.with_suffix('.scan')
        if meta['state'] != 'reading' or not raw_path.exists():
            return meta
        with self.store._transaction() as db:
            raw = self.store._cipher(db).decrypt(raw_path.read_bytes())
        try:
            parsed = run_bounded_parser('document', raw, meta['name'], seconds=OCR_SECONDS, ocr_page_limit=OCR_PAGES)
            if not parsed['text'].strip():
                raise ValueError('No readable text was found on the scanned pages.')
            if len(parsed['text'].encode()) > TEXT_BYTES:
                raise UploadLimitExceeded()
            source = dict(status='searched', kind='upload', document_id=identity, document_name=meta['name'],
                source_fingerprint=sha256(raw).hexdigest(), source_url=f'/api/ai/document-corpus/{identity}/original/',
                text_origin='scanned_pdf_local_ocr', original_format='pdf', extraction_method=parsed['method'])
            self._save(user, source, parsed['text'], {'original': source['source_fingerprint']}, meta['days'],
                       tuple(meta['epoch']) if meta['epoch'] else None, original=raw)
            meta = dict(meta, state='done')
            path.unlink(missing_ok=True)
        except UploadLimitExceeded:
            meta = dict(meta, state='failed', note=f'The scan needed more than {OCR_SECONDS} seconds or another limit. '
                        'Split it into smaller PDFs, or raise ALFRED_DOCUMENT_KNOWLEDGE_OCR_SECONDS in config/local.env.')
        except (ValueError, MemoryConflict) as error:
            meta = dict(meta, state='failed', note=str(error))
        finally:
            raw_path.unlink(missing_ok=True)  # the original lives in the stored record now, or nowhere
        if meta['state'] == 'failed':
            with self.store._transaction() as db:
                path.write_bytes(self.store._cipher(db).encrypt(json.dumps(meta).encode()))
        return meta

    def scans(self, user):
        found = []
        folder = self._scans(user)
        for path in sorted(folder.glob('*.meta')) if folder.exists() else []:
            try:
                _, meta = self._scan_meta(user, path.stem)
            except Http404:
                continue
            if meta['state'] == 'reading' and timezone.now() - datetime.fromisoformat(meta['started']) > timedelta(seconds=2 * OCR_SECONDS + 300):
                meta = dict(meta, state='failed', note='The background reader did not finish (was ALFRED closed?). Remove it and upload the scan again.')
            found.append(dict(id=path.stem, document_name=meta['name'], state=meta['state'], started=meta['started'], note=meta.get('note', '')))
        return found

    def _save(self, user, source, text, revision, days, epoch, *, original=None):
        owner = _owner(user); kind = source['kind']; document_id = source['document_id']
        index = {}; count = 0
        for match in re.finditer(r'\w+', text):
            term = match.group().casefold()
            if len(term) < 2:
                continue
            count += 1
            if count > MAX_TOKENS:
                raise ValueError('The document exceeds the index token limit.')
            index.setdefault(term, []).append([match.start(), match.end()])
        with self.store._transaction() as db:
            if db.execute('SELECT epoch FROM owner_epochs WHERE owner=?', (owner,)).fetchone() != epoch:
                raise MemoryConflict('Document ingestion was invalidated by an owner reset.')
            self._prune(db, owner)
            records = self._live(db, user, [self._decode(db, owner, *row) for row in self._rows(db, owner)])
            if kind != 'upload' and source_revision(user, kind, document_id) != revision:
                raise SourceSelectionConflict()
            existing = [record['id'] for record in records if (record['source']['kind'], record['source']['document_id']) == (kind, document_id)]
            if len(records) - len(existing) >= MAX_DOCUMENTS:
                raise ValueError('Document knowledge count limit reached.')
            now = timezone.now()
            record = dict(schema='document-corpus-v1', id=document_id if kind == 'upload' else uuid4().hex, owner=owner, verified=False,
                financial_authority=False, source=source, revision=revision, text=text,
                text_digest=sha256(text.encode()).hexdigest(), index=index, created_at=now.isoformat(),
                expires_at=(now + timedelta(days=min(days, self.store._retention(db, owner)))).isoformat())
            if original is not None:
                record['original'] = b64encode(original).decode('ascii')
            key = Fernet.generate_key(); ciphertext = Fernet(key).encrypt(_encoded(record))
            for identity in existing:
                db.execute('DELETE FROM document_corpus WHERE id=? AND owner=?', (identity, owner))
            total, size = db.execute('SELECT COUNT(*),COALESCE(SUM(LENGTH(record)),0) FROM document_corpus').fetchone()
            owner_size = db.execute('SELECT COALESCE(SUM(LENGTH(record)),0) FROM document_corpus WHERE owner=?', (owner,)).fetchone()[0]
            if total >= MAX_GLOBAL_DOCUMENTS or size + len(ciphertext) > MAX_GLOBAL_BYTES or owner_size + len(ciphertext) > MAX_OWNER_BYTES:
                raise ValueError('Document knowledge storage quota reached.')
            db.execute('INSERT INTO document_corpus VALUES(?,?,?,?)',
                (record['id'], owner, self.store._cipher(db).encrypt(key), ciphertext))
        self._index_soon(user)
        return dict(stored=True, document=self._summary(record), limitation=LIMITATION)

    def _index_soon(self, user):
        if cache.add(f'document-meaning:{user.pk}', 1, 300):
            from apps.ml_engine.tasks import index_documents_task
            dispatch(index_documents_task, user.pk)

    def _vectors(self, db, owner, identity, wrapped, text_digest):
        """(model, unit vectors of the passages in order), or None when the copy has not been read for meaning yet."""
        import numpy
        row = db.execute('SELECT record FROM document_vectors WHERE id=? AND owner=?', (identity, owner)).fetchone()
        if row is None:
            return None
        try:
            saved = json.loads(Fernet(self.store._cipher(db).decrypt(wrapped)).decrypt(row[0]))
            vectors = numpy.frombuffer(b64decode(saved['vectors'], validate=True), dtype='<f4').reshape(-1, saved['size'])
            return (saved['model'], vectors) if text_digest in (None, saved['text']) else None
        except (InvalidToken, ValueError, KeyError, TypeError):
            return None  # it is only an index: the next background pass writes it again

    def index_meaning(self, user):
        """Background: read every copy that has no current vectors. They are encrypted with the copy's own key and go with it."""
        import numpy
        owner = _owner(user); done = 0
        cache.delete(f'document-meaning:{user.pk}')
        current = 'none@' + self.store.embedder._digest()
        with self.store._transaction() as db:
            rows = {row[0]: row for row in self._rows(db, owner)}
            waiting = []
            for identity, row in rows.items():
                record = self._decode(db, owner, *row)
                saved = self._vectors(db, owner, identity, row[1], record['text_digest'])
                if saved is None or saved[0].rpartition('@')[2] != current.rpartition('@')[2]:
                    waiting.append((identity, row[1], record['text'], record['text_digest']))
        for identity, wrapped, text, digest in waiting:
            passages = [excerpt if excerpt.strip() else '-' for _, _, excerpt in _passages(text)]
            vectors, model = [], None
            for at in range(0, len(passages), EMBED_BATCH):
                found, model = self.store.embedder.embed_many(passages[at:at + EMBED_BATCH])
                vectors.extend(found)
            array = numpy.asarray(vectors, dtype='<f4')
            array /= numpy.linalg.norm(array, axis=1, keepdims=True)
            saved = json.dumps(dict(model=model, text=digest, size=array.shape[1], vectors=b64encode(array.tobytes()).decode('ascii')))
            with self.store._transaction() as db:
                # The copy may have been deleted or replaced while it was read.
                if db.execute('SELECT 1 FROM document_corpus WHERE id=? AND owner=? AND wrapped=?', (identity, owner, wrapped)).fetchone():
                    db.execute('INSERT OR REPLACE INTO document_vectors VALUES(?,?,?)',
                        (identity, owner, Fernet(self.store._cipher(db).decrypt(wrapped)).encrypt(saved.encode())))
                    done += 1
        return done

    def _question_vector(self, user, query):
        """The question's own vector, or None when nothing is indexed or the local model is busy or off."""
        import numpy
        owner = _owner(user)
        with self.store._transaction() as db:
            unread = db.execute('SELECT 1 FROM document_corpus WHERE owner=? AND id NOT IN (SELECT id FROM document_vectors)', (owner,)).fetchone()
            ready = db.execute('SELECT 1 FROM document_vectors WHERE owner=?', (owner,)).fetchone()
        if unread:
            self._index_soon(user)
        if not ready:
            return None
        try:
            vector, model = self.store.embedder.embed(query, deadline=time.monotonic() + MEANING_SECONDS)
        except EmbeddingUnavailable:
            return None
        vector = numpy.asarray(vector, dtype='<f4')
        return model, vector / numpy.linalg.norm(vector)

    def _ranked(self, db, owner, rows, records, words, asked):
        """Passages by word and by meaning in one order, and whether every copy could be searched by meaning."""
        model, question = asked
        holding, near, complete = {}, {}, True
        step = PASSAGE_CHARS - OVERLAP_CHARS
        passages = 0
        for record in records:
            identity, length = record['id'], len(record['text'])
            count = 1 + max(0, -(-(length - PASSAGE_CHARS) // step)); passages += count
            for term in words:
                for start, end in record['index'].get(term, []):
                    for number in {max(0, (start - OVERLAP_CHARS) // step), start // step}:
                        if number < count and number * step <= start and end <= number * step + PASSAGE_CHARS:
                            holding.setdefault((identity, number), set()).add(term)
            saved = self._vectors(db, owner, identity, rows[identity][1], record['text_digest'])
            if saved is None or saved[0] != model or saved[1].shape != (count, len(question)):
                complete = False
                continue
            for number, score in enumerate(saved[1] @ question):
                if score >= MEANING_FLOOR:
                    near[identity, number] = round(float(score), 4)
        # A rare word says more than a common one; a passage must hold at least half of what the question's words say.
        spread = {term: sum(term in found for found in holding.values()) for term in words}
        weight = {term: log((passages + 1) / (seen + 0.5)) if seen else 0 for term, seen in spread.items()}
        whole = sum(weight.values())
        by_word = {key: sum(weight[term] for term in found) for key, found in holding.items()}
        by_word = {key: score for key, score in by_word.items() if whole > 0 and 2 * score >= whole}
        fused = {}
        for scores in (by_word, near):
            for rank, key in enumerate(sorted(scores, key=lambda key: (-scores[key], key)), 1):
                fused[key] = fused.get(key, 0) + 1 / (FUSION + rank)
        texts = {record['id']: record for record in records}
        hits = []
        for identity, number in sorted(fused, key=lambda key: (-fused[key], key)):
            start = number * step; text = texts[identity]['text']; end = min(len(text), start + PASSAGE_CHARS)
            match = 'words and meaning' if (identity, number) in by_word and (identity, number) in near else (
                'words' if (identity, number) in by_word else 'meaning')
            hits.append(dict(start=start, end=end, excerpt=text[start:end], match=match,
                closeness=near.get((identity, number)), **self._summary(texts[identity])))
        return hits, complete

    def for_chat(self, user, query, *, limit=3):
        """The few passages of this person's stored files that are clearly about a chat question; usually none."""
        owner = _owner(user); asked = self._question_vector(user, query); floor = OWN_FLOOR if OWN.search(query) else CHAT_FLOOR
        if asked is None:
            return []
        found = []
        with self.store._transaction() as db:
            self._prune(db, owner)
            for row in self._rows(db, owner):
                # Vectors first: a copy that is not about the question is never decrypted and checked in full.
                saved = db.execute('SELECT 1 FROM document_vectors WHERE id=? AND owner=?', (row[0], owner)).fetchone() and self._vectors(
                    db, owner, row[0], row[1], None)
                if not saved or saved[0] != asked[0] or saved[1].shape[1] != len(asked[1]) or (saved[1] @ asked[1]).max() < floor:
                    continue
                found.append(row)
            records = self._live(db, user, [self._decode(db, owner, *row) for row in found])
            hits, _ = self._ranked(db, owner, {row[0]: row for row in found}, records, set(), asked)
        return [hit for hit in hits if hit['closeness'] >= floor][:limit]

    def still_current(self, user, hits):
        """Whether every passage shown is still in a live copy, word for word."""
        owner = _owner(user); wanted = {hit['id'] for hit in hits}
        with self.store._transaction() as db:
            self._prune(db, owner)
            records = self._live(db, user, [self._decode(db, owner, *row) for row in self._rows(db, owner) if row[0] in wanted])
        texts = {record['id']: record['text'] for record in records}
        return all(texts.get(hit['id'], '')[hit['start']:hit['end']] == hit['excerpt'] for hit in hits)

    def original(self, user, identity):
        if not valid_id(identity):
            raise ValueError('Choose a valid private document.')
        result = None; owner = _owner(user)
        with self.store._transaction() as db:
            self._prune(db, owner)
            for row in self._rows(db, owner):
                if row[0] == identity:
                    record = self._decode(db, owner, *row)
                    if record['source']['kind'] == 'upload':
                        result = self._summary(record), b64decode(record['original'], validate=True)
        if result is None:
            raise Http404
        return result

    def search(self, user, identities, query, *, full_context=False):
        owner = _owner(user); asked = None
        if not full_context:
            if (not isinstance(query, str) or not 1 <= len(query.strip()) <= 512 or len(query.encode()) > 1024
                    or any(ord(char) < 32 or ord(char) == 127 for char in query)):
                raise ValueError('Enter up to 512 characters to search for.')
            asked = self._question_vector(user, query)
        # A whole question is fine once meaning can find it; words alone keep the one-to-eight keyword rule.
        terms = None if full_context else _terms(query) if asked is None else {
            word for word in re.findall(r'\w+', query.casefold()) if len(word) > 1}
        if identities in (None, []):
            if full_context:
                raise ValueError('Whole-extraction mode needs selected documents; search all copies with keywords.')
            return self._search_all(user, owner, terms, asked)
        if (not isinstance(identities, list) or not 1 <= len(identities) <= MAX_DOCUMENTS
                or any(not valid_id(identity) for identity in identities) or len(set(identities)) != len(identities)):
            raise ValueError('Select distinct private documents, or none to search all of them.')
        with self.store._transaction() as db:
            self._prune(db, owner)
            rows = {row[0]: row for row in self._rows(db, owner) if row[0] in identities}
            records = self._live(db, user, [self._decode(db, owner, *rows[identity]) for identity in identities if identity in rows])
            matches = []; complete = asked is not None
            if asked:
                matches, complete = self._ranked(db, owner, rows, records, terms, asked)
                best = {}
                for hit in matches:
                    best.setdefault(hit['id'], hit)
                matches = list(best.values()) + [hit for hit in matches if hit is not best[hit['id']]]  # every chosen copy is heard first
            for record in records if not asked else ():
                if full_context:
                    passages = (dict(start=start, end=end, excerpt=excerpt)
                        for start, end, excerpt in _passages(record['text']))
                    matches.extend(dict(hit, **self._summary(record)) for hit in islice(passages, WHOLE_PASSAGES + 1))
                else:
                    matches.extend(dict(hit, **self._summary(record)) for hit in matching_passages(record['text'], terms, record['index']))
            live = self._live(db, user, records)
            conflict = len(records) != len(identities) or len(live) != len(records)
        # Commit expiry/invalidation before reporting a stale selection.
        if conflict:
            raise SourceSelectionConflict()
        if not full_context and not complete:
            self._index_soon(user)
        limit = WHOLE_PASSAGES if full_context else RESULT_LIMIT
        return dict(results=matches[:limit], meaning=None if full_context else complete, more_matches=len(matches) > limit,
            checked_at=timezone.now().isoformat(), result_limit=limit,
            full_text_qa=False, financial_authority=False, limitation=LIMITATION)

    def _search_all(self, user, owner, terms, asked=None):
        """The best passages of every retained copy: by word and meaning, or by all keywords while no copy is indexed."""
        with self.store._transaction() as db:
            self._prune(db, owner)
            rows = {row[0]: row for row in self._rows(db, owner)}
            records = self._live(db, user, [self._decode(db, owner, *row) for row in rows.values()])
            scored = []; complete = not records
            if asked:
                ranked, complete = self._ranked(db, owner, rows, records, terms, asked)
                scored = [(0, hit) for hit in ranked]
            for record in records if not asked else ():
                for hit in matching_passages(record['text'], terms, record['index']):
                    hits = sum(1 for word in re.finditer(r'\w+', hit['excerpt']) if word.group().casefold() in terms)
                    scored.append((hits, dict(hit, **self._summary(record))))
            scored.sort(key=lambda item: item[0], reverse=True)  # stable: equal scores keep document order
            ids = [record['id'] for record in records]
            if [record['id'] for record in self._live(db, user, records)] != ids:
                raise SourceSelectionConflict()
        if not complete:
            self._index_soon(user)
        return dict(results=[hit for _, hit in scored[:RESULT_LIMIT_ALL]], meaning=complete, more_matches=len(scored) > RESULT_LIMIT_ALL,
            checked_at=timezone.now().isoformat(), result_limit=RESULT_LIMIT_ALL, searched_documents=len(ids),
            full_text_qa=False, financial_authority=False, limitation=LIMITATION)

    def delete(self, user, identity):
        if not valid_id(identity):
            raise ValueError('Choose a valid private document.')
        with self.store._transaction() as db:
            self.store._cipher(db)
            if db.execute('DELETE FROM document_corpus WHERE id=? AND owner=?', (identity, _owner(user))).rowcount:
                return
        path, _meta = self._scan_meta(user, identity)  # a scan waiting or refused: forget it (Http404 when unknown)
        path.with_suffix('.scan').unlink(missing_ok=True); path.unlink(missing_ok=True)

    def delete_source(self, user, kind, document_id):
        owner = _owner(user)
        with self.store._transaction() as db:
            for row in self._rows(db, owner):
                record = self._decode(db, owner, *row)
                if (record['source']['kind'], record['source']['document_id']) == (kind, document_id):
                    db.execute('DELETE FROM document_corpus WHERE id=? AND owner=?', (record['id'], owner))
