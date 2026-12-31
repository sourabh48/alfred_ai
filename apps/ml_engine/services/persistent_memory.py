"""Verified owner-scoped local memories and an encrypted append-only restore journal."""
from contextlib import contextmanager, closing
from collections import Counter
from datetime import datetime, timezone, timedelta
from hashlib import sha256
import json
import logging
from math import hypot, isfinite
import os
import re
from pathlib import Path
import shutil
import sqlite3
import time
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken

from .local_embeddings import OllamaEmbeddings, validate_vector, EmbeddingUnavailable
from .memory_key import private_directory, protect_key, MemoryStorageUnavailable


logger = logging.getLogger(__name__)
SENSITIVITIES = {'public', 'personal', 'sensitive'}
RETRIEVAL_PROTOCOLS = ('owner-cosine-top3-v1', 'owner-statement-specificity-top3-v1')


def _statement_text(content):
    return content['statement'] if set(content)=={'statement'} and isinstance(content['statement'],str) else _json(content)


def _specific_sources(query, results, *, corpus=None):
    """Prefer complete discriminating word matches; preserve dense-only paraphrase fallback."""
    stop=set('the and for with from what which when where does how why who whose that this these those are was were has have can should would could'.split())
    def words(text): return set(re.findall(r'[^\W\d_]{3,}',text.casefold()))-stop
    corpus=results if corpus is None else corpus
    terms={row['id']:words(_statement_text(row['content'])) for row in corpus}
    frequency=Counter(word for value in terms.values() for word in value)
    informative={word for word in words(query) if 0<frequency[word]<len(corpus)}
    specific=[row for row in results if informative and informative<=terms[row['id']]]
    return specific or results


class MemoryConflict(ValueError):
    """A reviewed memory changed before the operation could finish."""


def _json(value, limit=8192):
    try:
        encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)
        if len(encoded.encode('utf-8')) > limit:
            raise ValueError()
        return encoded
    except (ValueError, TypeError):
        raise ValueError('Memory/provenance must be bounded valid JSON.') from None


def _owner(user):
    if not getattr(user, 'is_authenticated', False) or not isinstance(getattr(user, 'pk', None), int) or user.pk < 1 or not getattr(user, 'created_at', None):
        raise PermissionError('An authenticated persisted owner is required.')
    timestamp = user.created_at.astimezone(timezone.utc).isoformat()
    return sha256(f'{user.pk}:{timestamp}'.encode()).hexdigest()


def set_aside_damaged(directory):
    """Rename a vault file SQLite itself calls damaged, so ALFRED can start a new one; nothing is deleted. The key file stays:
    the damaged file and every backup need it. Returns the new path, or None when the file is not damaged."""
    database = Path(directory) / 'verified.sqlite3'
    try:
        with closing(sqlite3.connect(database.as_uri() + '?mode=rw', uri=True, timeout=10)) as db:
            if db.execute('PRAGMA quick_check(1)').fetchone()[0] == 'ok':
                return None
    except sqlite3.DatabaseError as exc:
        if getattr(exc, 'sqlite_errorcode', 0) & 0xFF not in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
            return None  # busy, or not readable just now: no proof of damage
    aside = database.with_name(f'verified.damaged-{datetime.now():%Y%m%d-%H%M%S}.sqlite3')
    database.rename(aside)
    journal = database.with_name(database.name + '-journal')
    if journal.exists():
        journal.rename(aside.with_name(aside.name + '-journal'))
    return aside


def damaged_files(directory):
    """[(path, when it was put aside)], newest first."""
    found = []
    for path in Path(directory).glob('verified.damaged-*.sqlite3'):
        try:
            found.append((path, datetime.strptime(path.name, 'verified.damaged-%Y%m%d-%H%M%S.sqlite3')))
        except ValueError:
            continue
    return sorted(found, key=lambda pair: pair[1], reverse=True)


def forget_in_damaged_files(user, directory):
    """Remove one person's rows from every file kept aside; other people's rows stay. As in a normal reset the journal's
    rows stay, unreadable for good without the keys removed here. Returns the names of the files that could not be read,
    whose part of this person's data is therefore still there."""
    owner, unread = _owner(user), []
    for path, _ in damaged_files(directory):
        try:
            with closing(sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, timeout=10)) as db, db:
                db.execute('PRAGMA secure_delete=ON')
                for table, in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name!='events'").fetchall():
                    if any(column[1] == 'owner' for column in db.execute(f'PRAGMA table_info("{table}")')):
                        db.execute(f'DELETE FROM "{table}" WHERE owner=?', (owner,))
        except sqlite3.Error:
            logger.warning("One person's part of %s could not be removed: the damaged file cannot be read.", path.name)
            unread.append(path.name)
    return unread


class Retrieved(list):
    """The memories that fit a question; `unread` counts the saved ones left out until they are read again."""
    unread = 0


class MemoryStore:
    def __init__(self, directory, *, embedder=None, timeout=10, retrieval_protocol=RETRIEVAL_PROTOCOLS[0]):
        if retrieval_protocol not in RETRIEVAL_PROTOCOLS: raise ValueError('Choose a supported local retrieval protocol.')
        self.retrieval_protocol=retrieval_protocol
        self.embedding_input='statement-text-v1' if retrieval_protocol==RETRIEVAL_PROTOCOLS[1] else 'legacy-json-v1'
        if not Path(directory).is_absolute():
            raise ValueError('Memory storage requires an absolute persistent directory.')
        deadline=time.monotonic()+timeout
        private_directory(Path(directory).absolute(), deadline=deadline)
        self.directory = Path(directory).resolve()
        self.database = self.directory / 'verified.sqlite3'
        self.key_file = self.directory / 'journal.key'
        self.embedder = embedder if embedder is not None else OllamaEmbeddings()
        if self.database.exists():
            # Existing vaults need SQLite's hot-journal rollback before schema reads.
            with closing(sqlite3.connect(self.database.as_uri() + '?mode=rw', uri=True, timeout=max(0.001,deadline-time.monotonic()))) as old:
                previous = old.execute("SELECT sql FROM sqlite_master WHERE name='memories'").fetchone()
                if previous and 'record TEXT' in previous[0]:
                    raise MemoryStorageUnavailable('Legacy plaintext memory vault is preserved; use a new protected vault.')
        with self._transaction(timeout=max(0.001,deadline-time.monotonic())) as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, record BLOB NOT NULL);
                CREATE INDEX IF NOT EXISTS memories_owner ON memories(owner);
                CREATE TABLE IF NOT EXISTS memory_keys (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, wrapped BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS policies (owner TEXT PRIMARY KEY, encrypted BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS owner_epochs (owner TEXT PRIMARY KEY, epoch INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS memory_sync (owner TEXT PRIMARY KEY, encrypted BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS memory_candidates (id TEXT PRIMARY KEY, owner TEXT NOT NULL, record BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS knowledge_packs (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, wrapped BLOB NOT NULL, record BLOB NOT NULL);
                CREATE INDEX IF NOT EXISTS knowledge_packs_owner ON knowledge_packs(owner);
                CREATE TABLE IF NOT EXISTS conversation_policies (owner TEXT PRIMARY KEY, encrypted BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, wrapped BLOB NOT NULL, record BLOB NOT NULL);
                CREATE INDEX IF NOT EXISTS conversations_owner ON conversations(owner);
                CREATE TABLE IF NOT EXISTS document_corpus (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, wrapped BLOB NOT NULL, record BLOB NOT NULL);
                CREATE INDEX IF NOT EXISTS document_corpus_owner ON document_corpus(owner);
                CREATE TABLE IF NOT EXISTS activity_log (owner TEXT NOT NULL, number INTEGER NOT NULL, record BLOB NOT NULL, PRIMARY KEY(owner, number));
                CREATE TABLE IF NOT EXISTS document_vectors (id TEXT PRIMARY KEY, owner TEXT NOT NULL, record BLOB NOT NULL);
                CREATE TRIGGER IF NOT EXISTS document_vectors_go_with_the_copy AFTER DELETE ON document_corpus
                    BEGIN DELETE FROM document_vectors WHERE id=OLD.id; END;
                CREATE TABLE IF NOT EXISTS brain_examples (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, kind TEXT NOT NULL, created REAL NOT NULL, record BLOB NOT NULL);
                CREATE INDEX IF NOT EXISTS brain_examples_owner ON brain_examples(owner, kind, created);
                CREATE TABLE IF NOT EXISTS events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE,
                    owner TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'save', ciphertext BLOB NOT NULL);
                CREATE INDEX IF NOT EXISTS events_owner ON events(owner, sequence);
                CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
                    BEGIN SELECT RAISE(ABORT, 'Journal events are append-only'); END;
                CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
                    BEGIN SELECT RAISE(ABORT, 'Journal events are append-only'); END;
            ''')

    @contextmanager
    def _transaction(self, timeout=10):
        db = sqlite3.connect(self.database, timeout=timeout)
        try:
            db.execute('PRAGMA journal_mode=DELETE')
            db.execute('PRAGMA secure_delete=ON')
            db.execute('PRAGMA synchronous=FULL')
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _cipher(self, db):
        if not self.key_file.exists():
            if any(db.execute('SELECT EXISTS(SELECT 1 FROM '+table+')').fetchone()[0]
                   for table in ('events', 'memory_keys', 'policies', 'memory_sync', 'conversations', 'conversation_policies', 'document_corpus', 'knowledge_packs')):
                raise RuntimeError('Memory recovery key is missing; restore its protected backup.')
            protected = b'M15DPAPI1\0' + protect_key(Fernet.generate_key())
            descriptor = os.open(self.key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, 'wb') as stream:
                stream.write(protected)
                stream.flush()
                os.fsync(stream.fileno())
        try:
            blob = self.key_file.read_bytes()
            if not blob.startswith(b'M15DPAPI1\0'):
                raise ValueError()
            return Fernet(protect_key(blob[10:], decrypt=True))
        except (ValueError, OSError, MemoryStorageUnavailable):
            raise RuntimeError('Memory recovery key is unavailable; keep its protected backup.') from None

    def _memory_cipher(self, db, identity, owner):
        row = db.execute('SELECT wrapped FROM memory_keys WHERE id=? AND owner=?', (identity, owner)).fetchone()
        if not row:
            raise RuntimeError('Memory access has been revoked.')
        try:
            return Fernet(self._cipher(db).decrypt(row[0]))
        except (InvalidToken, ValueError):
            raise RuntimeError('Memory encryption verification failed.') from None

    def _decode(self, db, identity, owner, ciphertext):
        try:
            record = json.loads(self._memory_cipher(db, identity, owner).decrypt(ciphertext))
            if record['id'] != identity or record['owner'] != owner or record['verified'] is not True or record['sensitivity'] not in SENSITIVITIES:
                raise ValueError()
            validate_vector(record['embedding'])
            _json(record['content'])
            _json(record['provenance'])
            datetime.fromisoformat(record['verified_at']).astimezone(timezone.utc)
            return record
        except (InvalidToken, ValueError, KeyError, TypeError, EmbeddingUnavailable):
            raise RuntimeError('Memory journal verification failed; existing memories are preserved.') from None

    def _retention(self, db, owner):
        row = db.execute('SELECT encrypted FROM policies WHERE owner=?', (owner,)).fetchone()
        return json.loads(self._cipher(db).decrypt(row[0]))['days'] if row else 30

    def _sync_state(self, db, owner):
        row = db.execute('SELECT encrypted FROM memory_sync WHERE owner=?', (owner,)).fetchone()
        state = json.loads(self._cipher(db).decrypt(row[0])) if row else {'owner': owner, 'enabled': False,
            'revision': 0, 'identity': None, 'ack': None, 'pending': False, 'failures': 0, 'retry_at': 0, 'conflict': False}
        if state['owner'] != owner:
            raise RuntimeError('Memory synchronization ownership verification failed.')
        return state

    def _write_sync_state(self, db, owner, state):
        encrypted = self._cipher(db).encrypt(_json(state, 32 * 1024 * 1024).encode())  # one person's lists together, not one memory
        db.execute('INSERT INTO memory_sync VALUES(?,?) ON CONFLICT(owner) DO UPDATE SET encrypted=excluded.encrypted', (owner, encrypted))

    def _sync_dirty(self, db, owner):
        self._learning_dirty(db, owner)
        if db.execute('SELECT 1 FROM memory_sync WHERE owner=?', (owner,)).fetchone():
            state = self._sync_state(db, owner)
            state['pending'] = True
            self._write_sync_state(db, owner, state)

    def _learning_dirty(self, db, owner):
        """Coalesce local learning checkpoints without opting the owner into any upload."""
        state = self._sync_state(db, owner)
        state['learning_revision'] = state.get('learning_revision', 0) + 1
        self._write_sync_state(db, owner, state)

    def _revoke(self, db, owner, identities, *, kind='delete'):
        if not identities:
            return 0
        published=[identity for identity in identities if db.execute('SELECT 1 FROM events WHERE id=? AND owner=? AND kind="save"',(identity,owner)).fetchone()]
        if published:
            event = self._cipher(db).encrypt(json.dumps({'kind': kind, 'ids': published}).encode())
            db.execute('INSERT INTO events(id,owner,kind,ciphertext) VALUES(?,?,?,?)', (uuid4().hex, owner, kind, event))
        for identity in identities:
            db.execute('DELETE FROM memories WHERE id=? AND owner=?', (identity, owner))
            db.execute('DELETE FROM memory_keys WHERE id=? AND owner=?', (identity, owner))
            db.execute('DELETE FROM memory_candidates WHERE id=? AND owner=?', (identity, owner))
        self._learning_dirty(db, owner)
        if published: self._sync_dirty(db, owner)
        return len(identities)

    def _expire(self, db, owner):
        cutoff = datetime.now(timezone.utc) - timedelta(days=self._retention(db, owner))
        expired = []
        for identity, ciphertext in db.execute('SELECT events.id,events.ciphertext FROM events JOIN memory_keys USING(id,owner) WHERE owner=? AND kind="save"', (owner,)):
            record = self._decode(db, identity, owner, ciphertext)
            if datetime.fromisoformat(record['verified_at']) <= cutoff:
                expired.append(identity)
        for identity, ciphertext in db.execute('SELECT id,record FROM memory_candidates WHERE owner=?', (owner,)):
            candidate=json.loads(self._memory_cipher(db,identity,owner).decrypt(ciphertext))
            if candidate['owner']!=owner or candidate['id']!=identity: raise RuntimeError('Candidate ownership verification failed.')
            if datetime.fromisoformat(candidate['created_at'])<=cutoff: expired.append(identity)
        return self._revoke(db, owner, expired, kind='expire')

    def list_memories(self, user):
        owner = _owner(user)
        with self._transaction() as db:
            self._expire(db, owner)
            records = [self._decode(db, identity, owner, ciphertext) for identity, ciphertext in
                db.execute('SELECT id,record FROM memories WHERE owner=? ORDER BY id', (owner,))]
        return [dict(id=r['id'], content=r['content'], provenance=r['provenance'], sensitivity=r['sensitivity'], verified_at=r['verified_at']) for r in records]

    def retrieval_profile(self, user):
        """Describe the owner's indexed model, without exposing vectors or private source data."""
        owner = _owner(user)
        with self._transaction() as db:
            self._expire(db, owner)
            records = [self._decode(db, identity, owner, ciphertext) for identity, ciphertext in
                db.execute('SELECT id,record FROM memories WHERE owner=? ORDER BY id', (owner,))]
        profiles = set()
        for record in records:
            model = record.get('embedding_model')
            if not isinstance(model, str) or not 1 <= len(model) <= 256:
                raise EmbeddingUnavailable('Indexed embedding identity is unavailable.')
            projection=record.get('embedding_input','legacy-json-v1')
            if projection!=self.embedding_input: raise EmbeddingUnavailable('Explicit owner re-embedding is required for this retrieval protocol.')
            identity=model if projection=='legacy-json-v1' else model+'|'+projection
            profiles.add((sha256(identity.encode()).hexdigest(), len(validate_vector(record['embedding']))))
        if len(profiles) > 1:
            raise EmbeddingUnavailable('Stored memories require a consistent local embedding model.')
        identity, dimensions = next(iter(profiles), (None, None))
        return dict(indexed_memories=len(records), embedding_identity=identity, dimensions=dimensions)

    def retention_days(self, user):
        with self._transaction() as db:
            return self._retention(db, _owner(user))

    def set_retention(self, user, days):
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 365:
            raise ValueError('Memory retention must be between 1 and 365 days.')
        owner = _owner(user)
        with self._transaction() as db:
            encrypted = self._cipher(db).encrypt(json.dumps({'days': days}).encode())
            db.execute('INSERT INTO policies(owner,encrypted) VALUES(?,?) ON CONFLICT(owner) DO UPDATE SET encrypted=excluded.encrypted', (owner, encrypted))
            self._sync_dirty(db, owner)
            from .document_corpus import DocumentCorpus
            DocumentCorpus(self)._prune(db, owner)
            return self._expire(db, owner)

    def delete_memory(self, user, identity):
        owner = _owner(user)
        with self._transaction() as db:
            exists = db.execute('SELECT 1 FROM memory_keys WHERE id=? AND owner=?', (identity, owner)).fetchone()
            return self._revoke(db, owner, [identity]) if exists else 0

    def reset_owner(self, user, *, identities=None):
        owner = _owner(user)
        with self._transaction() as db:
            if identities is not None:
                from .memory_sync import valid_id
                if not isinstance(identities,list) or not 1<=len(identities)<=20 or any(not valid_id(i) for i in identities) or len(set(identities))!=len(identities):
                    raise ValueError('Select between one and twenty distinct memories.')
                if any(not db.execute('SELECT 1 FROM memory_keys WHERE id=? AND owner=?',(i,owner)).fetchone() for i in identities):
                    raise MemoryConflict('Selected memory is no longer available.')
                return self._revoke(db, owner, identities)
            from .conversation_history import ConversationHistory
            ConversationHistory(self)._clear(db, owner, disable=True)
            from .document_corpus import DocumentCorpus
            DocumentCorpus(self)._clear(db, owner)
            db.execute('DELETE FROM knowledge_packs WHERE owner=?', (owner,))
            db.execute('DELETE FROM brain_examples WHERE owner=?', (owner,))  # what ALFRED learned goes with the reset
            state=self._sync_state(db,owner)
            state['knowledge_hub'] = {'enabled': False, 'remote_consent': False}
            state.pop('investment_record_review',None); state.pop('noticed_facts',None)
            self._write_sync_state(db,owner,state)
            db.execute('INSERT INTO owner_epochs(owner,epoch) VALUES(?,1) ON CONFLICT(owner) DO UPDATE SET epoch=epoch+1', (owner,))
            self._sync_dirty(db, owner)
            identities = [r[0] for r in db.execute('SELECT id FROM memory_keys WHERE owner=?', (owner,))]
            scans = self.directory / 'document-scans' / owner  # scans still waiting to be read, or refused, go too
            if scans.exists():
                shutil.rmtree(scans)
            return self._revoke(db, owner, identities, kind='reset')

    def clear_everyday(self, user):
        """Remove my data: reminders, alarms, lists, routines, the household list, remembered approvals, the notes folder and the activity log."""
        owner = _owner(user)
        with self._transaction() as db:
            state = self._sync_state(db, owner)
            for key in ('chat_reminders', 'remembered_actions', 'notes_folder', 'activity_head', 'household', 'investment_value_alerts', 'wellbeing'):
                state.pop(key, None)
            self._write_sync_state(db, owner, state)
            db.execute('DELETE FROM activity_log WHERE owner=?', (owner,))

    def expire_all(self):
        with self._transaction() as db:
            owners = [r[0] for r in db.execute('SELECT DISTINCT owner FROM memory_keys ORDER BY owner')]
            expired = sum(self._expire(db, owner) for owner in owners)
            from .conversation_history import ConversationHistory
            history = ConversationHistory(self)
            for owner, in db.execute('SELECT DISTINCT owner FROM conversations').fetchall():
                history._expire(db, owner)
            from .document_corpus import DocumentCorpus
            corpus = DocumentCorpus(self)
            for owner, in db.execute('SELECT DISTINCT owner FROM document_corpus').fetchall():
                corpus._prune(db, owner)
            from apps.investments.services.review_alerts import expire_review_alerts
            for owner, in db.execute('SELECT owner FROM memory_sync').fetchall():
                from apps.behavioral.wellbeing import expire_owner
                expire_owner(self, db, owner)
                from .knowledge_hub import KnowledgeHub
                KnowledgeHub(self)._prune(db, owner)
                state=self._sync_state(db,owner)
                policy=state.get('investment_record_review')
                if policy is not None and expire_review_alerts(policy,datetime.now(timezone.utc)):
                    policy['revision']+=1
                    self._write_sync_state(db,owner,state)
            return expired

    def save_verified(self, user, content, provenance, *, sensitivity='sensitive', verified=False, supersedes=(), candidate_id=None):
        owner = _owner(user)
        if verified is not True or not isinstance(content, dict) or not content or not isinstance(provenance, dict) or not isinstance(provenance.get('source'), str) or not provenance['source'].strip() or sensitivity not in SENSITIVITIES:
            raise ValueError('Confirm a structured memory, its source and sensitivity before saving.')
        text = _json(content)
        content = json.loads(text)
        provenance = json.loads(_json(provenance))
        if not isinstance(supersedes,(list,tuple)) or len(supersedes)>20 or any(not isinstance(i,str) for i in supersedes) or len(set(supersedes))!=len(supersedes):
            raise ValueError('Choose at most twenty distinct owned memories to replace.')
        with self._transaction() as db:
            row = db.execute('SELECT epoch FROM owner_epochs WHERE owner=?', (owner,)).fetchone()
            epoch = row[0] if row else 0
        vector, model = self.embedder.embed(_statement_text(content) if self.embedding_input=='statement-text-v1' else text)
        validate_vector(vector)
        if not isinstance(model, str) or not 1 <= len(model) <= 256:
            raise EmbeddingUnavailable('Local embedding model identity is invalid.')
        record = dict(id=uuid4().hex, owner=owner, content=content, provenance=provenance,
            sensitivity=sensitivity, verified=True, verified_at=datetime.now(timezone.utc).isoformat(),
            embedding=vector, embedding_model=model)
        if self.embedding_input!='legacy-json-v1': record['embedding_input']=self.embedding_input
        encoded = json.dumps(record, sort_keys=True, allow_nan=False).encode()
        with self._transaction() as db:
            row = db.execute('SELECT epoch FROM owner_epochs WHERE owner=?', (owner,)).fetchone()
            if (row[0] if row else 0) != epoch:
                raise ValueError('Memory verification must be repeated after an account reset.')
            self._expire(db, owner)
            for identity in supersedes:
                if not db.execute('SELECT 1 FROM memories WHERE id=? AND owner=?',(identity,owner)).fetchone():
                    raise MemoryConflict('A replaced memory is no longer available.')
            if candidate_id and not db.execute('SELECT 1 FROM memory_candidates WHERE id=? AND owner=?',(candidate_id,owner)).fetchone():
                raise MemoryConflict('Candidate verification is no longer available.')
            if not supersedes and not candidate_id:
                for identity,ciphertext in db.execute('SELECT id,record FROM memories WHERE owner=? ORDER BY id',(owner,)):
                    existing=self._decode(db,identity,owner,ciphertext)
                    if _json(existing['content'])==_json(content) and _json(existing['provenance'])==_json(provenance) and existing['sensitivity']==sensitivity:
                        return identity
            if db.execute('SELECT COUNT(*) FROM memories WHERE owner=?', (owner,)).fetchone()[0]-len(supersedes) >= 512:
                raise ValueError('The local memory slice supports at most 512 verified memories per owner.')
            # shortcut: bound retained encrypted history; add tested journal compaction before raising this cap.
            if db.execute('SELECT COUNT(*) FROM events WHERE owner=?', (owner,)).fetchone()[0]+1+bool(supersedes) > 4096:
                raise ValueError('The local encrypted memory history limit has been reached.')
            key = Fernet.generate_key()
            ciphertext = Fernet(key).encrypt(encoded)
            db.execute('INSERT INTO memory_keys(id,owner,wrapped) VALUES(?,?,?)', (record['id'], owner, self._cipher(db).encrypt(key)))
            db.execute('INSERT INTO events(id,owner,ciphertext) VALUES(?,?,?)', (record['id'], owner, ciphertext))
            db.execute('INSERT INTO memories(id,owner,record) VALUES(?,?,?)', (record['id'], owner, ciphertext))
            self._revoke(db,owner,[*supersedes,*([candidate_id] if candidate_id else [])])
            self._sync_dirty(db, owner)
        return record['id']

    def retrieve(self, user, query, *, limit=3, cloud=False, cloud_consent=False, min_score=None, deadline=None):
        owner = _owner(user)
        if not isinstance(cloud, bool) or not isinstance(cloud_consent, bool):
            raise ValueError('Cloud reasoning requires explicit boolean consent.')
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
            raise ValueError('Retrieval limit must be between 1 and 20.')
        if min_score is not None and (isinstance(min_score,bool) or not isinstance(min_score,(int,float)) or not isfinite(min_score) or not -1<=min_score<=1):
            raise ValueError('Retrieval relevance must be a finite cosine threshold.')
        if cloud and cloud_consent is not True:
            raise PermissionError('Explicit cloud reasoning consent is required.')
        if deadline is not None:
            if isinstance(deadline,bool) or not isinstance(deadline,(int,float)) or not isfinite(deadline):
                raise ValueError('Choose a finite local processing deadline.')
            if time.monotonic()>=deadline: raise EmbeddingUnavailable('Local retrieval deadline exceeded.')
        with self._transaction() as db:
            self._expire(db, owner)
            records = [self._decode(db, identity, owner, ciphertext) for identity, ciphertext in
                db.execute('SELECT id,record FROM memories WHERE owner=? ORDER BY id', (owner,))]
        if deadline is not None and time.monotonic()>=deadline: raise EmbeddingUnavailable('Local retrieval deadline exceeded.')
        if cloud:  # a private memory is never scored for an outside service, so it cannot reach one or block the answer
            records = [record for record in records if record['sensitivity'] == 'public']
        if not records:
            return Retrieved()
        if any(record.get('embedding_input','legacy-json-v1')!=self.embedding_input for record in records):
            raise EmbeddingUnavailable('Explicit owner re-embedding is required for this retrieval protocol.')
        vector, model = self.embedder.embed(query,**({'deadline':deadline} if deadline is not None else {}))
        validate_vector(vector)
        results, unread = [], 0
        # shortcut: cosine scans at most 512 owner memories; add an index before raising that bound.
        for record in records:
            stored = validate_vector(record['embedding'])
            if record['embedding_model'] != model or len(stored) != len(vector):
                unread += 1
                continue
            score = sum(a * b for a, b in zip(vector, stored)) / (hypot(*vector) * hypot(*stored))
            results.append(dict(id=record['id'], content=record['content'], provenance=record['provenance'],
                sensitivity=record['sensitivity'], verified_at=record['verified_at'], score=score))
        if unread:  # the local reading model was updated: these are read again in the background
            from .document_corpus import DocumentCorpus
            DocumentCorpus(self)._index_soon(user)
            if not results:
                raise EmbeddingUnavailable('Your saved memories are being read again after a model update.')
        results.sort(key=lambda item: (-item['score'], item['id']))
        # Re-check revocation after local inference; a concurrent reset cannot return old context.
        with self._transaction() as db:
            self._expire(db, owner)
            live = {r[0] for r in db.execute('SELECT id FROM memory_keys WHERE owner=?', (owner,))}
            current=[item for item in results if item['id'] in live]
            results=[item for item in current if min_score is None or item['score']>=min_score]
            if self.retrieval_protocol==RETRIEVAL_PROTOCOLS[1]: results=_specific_sources(query,results,corpus=current)
            results=Retrieved(results[:limit]); results.unread=unread
        if cloud and any(item['sensitivity'] != 'public' for item in results):
            raise PermissionError('Private memory is not approved for cloud reasoning.')
        if deadline is not None and time.monotonic()>=deadline: raise EmbeddingUnavailable('Local retrieval deadline exceeded.')
        return results

    def reread_memories(self, user):
        """Background: after the local reading model changed, give each saved memory a vector from the present one. Only the
        search index changes; the memory, its source, its date and the journal stay as they are."""
        owner = _owner(user); done = 0
        with self._transaction() as db:
            self._expire(db, owner)
            records = [self._decode(db, identity, owner, ciphertext) for identity, ciphertext in
                db.execute('SELECT id,record FROM memories WHERE owner=? ORDER BY id', (owner,))]
        records = [record for record in records if record.get('embedding_input','legacy-json-v1') == self.embedding_input]
        if not records:
            return 0
        _, current = self.embedder.embed('Which local model reads my memories now?')
        for record in records:
            if record['embedding_model'] == current:
                continue
            try:
                vector, model = self.embedder.embed(_statement_text(record['content']) if self.embedding_input=='statement-text-v1' else _json(record['content']))
            except (EmbeddingUnavailable, ValueError):
                self.embedder.embed('Which local model reads my memories now?')  # raises when the model itself is away
                logger.warning('One saved memory could not be read again; the others go on.')
                continue
            changed = json.dumps(record | dict(embedding=validate_vector(vector), embedding_model=model), sort_keys=True, allow_nan=False).encode()
            with self._transaction() as db:
                # It may have been deleted or corrected while it was read.
                if db.execute('SELECT 1 FROM memories WHERE id=? AND owner=?', (record['id'], owner)).fetchone():
                    db.execute('UPDATE memories SET record=? WHERE id=? AND owner=?',
                        (self._memory_cipher(db, record['id'], owner).encrypt(changed), record['id'], owner))
                    done += 1
        return done

    def restore_owner(self, user):
        owner = _owner(user)
        with self._transaction() as db:
            self._cipher(db)
            self._expire(db, owner)
            records = []
            for event_id, ciphertext in db.execute('SELECT events.id,events.ciphertext FROM events JOIN memory_keys USING(id,owner) WHERE owner=? AND kind="save" ORDER BY sequence', (owner,)):
                records.append(self._decode(db, event_id, owner, ciphertext))
            if len(records) > 512:
                raise ValueError('Memory journal exceeds the local slice limit.')
            existing = {row[0] for row in db.execute('SELECT id FROM memories WHERE owner=?', (owner,))}
            if not existing.issubset({record['id'] for record in records}):
                raise RuntimeError('Memory journal is incomplete; existing memories are preserved.')
            # Verify every event before replacing only this owner's derived memory index.
            db.execute('DELETE FROM memories WHERE owner=?', (owner,))
            for record in records:
                db.execute('INSERT INTO memories(id,owner,record) VALUES(?,?,?)',
                    (record['id'], owner, self._memory_cipher(db, record['id'], owner).encrypt(json.dumps(record, sort_keys=True, allow_nan=False).encode())))
        return len(records)
