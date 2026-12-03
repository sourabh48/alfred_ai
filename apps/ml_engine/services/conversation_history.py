"""Local-only transcripts in the existing vault; never memory facts or sync events."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings

from .persistent_memory import _owner, _json, MemoryConflict
from .memory_sync import valid_id

MAX_CONVERSATIONS = 200
MAX_TURNS = 50
MAX_DAYS = 365
KEEP_UNTIL_DELETED = 3650  # days; a chat with no age limit still needs an expiry date in its record
MAX_RECORD = 1048576  # 50 turns of detailed answers (owner 2026-11-26)


class ConversationConflict(MemoryConflict):
    pass


class ConversationPermission(PermissionError):
    pass


def _encoded(record):
    encoded = json.dumps(record, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    if len(encoded) > MAX_RECORD:
        raise ValueError('Conversation size limit reached. Start a new conversation.')
    return encoded


def _title(value):
    if not isinstance(value, str) or not 1 <= len(value.strip().encode()) <= 128 or any(ord(c) < 32 for c in value):
        raise ValueError('Use a bounded conversation title.')
    return value.strip()


class ConversationHistory:
    def __init__(self, store):
        self.store = store

    def _policy(self, db, owner):
        row = db.execute('SELECT encrypted FROM conversation_policies WHERE owner=?', (owner,)).fetchone()
        if not row:
            # On until the person turns it off; no age limit until they choose one (owner decision 2026-11-14).
            return dict(owner=owner, enabled=settings.ALFRED_CONVERSATION_HISTORY_AUTHORIZED, days=None, generation=0)
        try:
            policy = json.loads(self.store._cipher(db).decrypt(row[0]))
            if (policy['owner'] != owner or type(policy['enabled']) is not bool or type(policy['generation']) is not int
                    or policy['generation'] < 0 or (policy['days'] is not None and
                    (type(policy['days']) is not int or not 1 <= policy['days'] <= MAX_DAYS))):
                raise ValueError()
            return policy
        except (InvalidToken, ValueError, KeyError, TypeError):
            raise RuntimeError('Private conversation policy verification failed.') from None

    def _write_policy(self, db, owner, policy):
        encrypted = self.store._cipher(db).encrypt(_json(policy).encode())
        db.execute('INSERT INTO conversation_policies VALUES(?,?) ON CONFLICT(owner) DO UPDATE SET encrypted=excluded.encrypted', (owner, encrypted))

    def _enabled(self, db, owner):
        policy = self._policy(db, owner)
        if not settings.ALFRED_CONVERSATION_HISTORY_AUTHORIZED or not policy['enabled']:
            raise ConversationPermission('Private history requires operator availability and owner opt-in.')
        return policy

    def _read(self, db, owner, identity, wrapped, ciphertext):
        try:
            key = self.store._cipher(db).decrypt(wrapped)
            record = json.loads(Fernet(key).decrypt(ciphertext))
            if (record['kind'] != 'assistant_conversation' or type(record['schema']) is not int or record['schema'] != 1
                    or record['owner'] != owner or record['id'] != identity or type(record['revision']) is not int
                    or record['revision'] < 0 or not isinstance(record['turns'], list) or len(record['turns']) > MAX_TURNS
                    or not isinstance(record['title'], str) or not 1 <= len(record['title'].encode()) <= 128):
                raise ValueError()
            for field in ('created_at', 'updated_at', 'expires_at'):
                if datetime.fromisoformat(record[field]).tzinfo is None: raise ValueError()
            _encoded(record)
            return record
        except (InvalidToken, ValueError, KeyError, TypeError):
            raise RuntimeError('Private conversation verification failed; existing data is preserved.') from None

    def _rows(self, db, owner):
        rows = db.execute('SELECT id,wrapped,record FROM conversations WHERE owner=? ORDER BY id LIMIT ?',
                          (owner, MAX_CONVERSATIONS+1)).fetchall()
        if len(rows) > MAX_CONVERSATIONS: raise RuntimeError('Private conversation count exceeds its limit.')
        return rows

    def _expire(self, db, owner):
        policy = self._policy(db, owner)
        now = datetime.now(timezone.utc)
        for identity, wrapped, ciphertext in self._rows(db, owner):
            record = self._read(db, owner, identity, wrapped, ciphertext)
            expiry = datetime.fromisoformat(record['expires_at'])
            if policy['days'] is not None:
                expiry = min(expiry, datetime.fromisoformat(record['created_at'])+timedelta(days=policy['days']))
            if not policy['enabled'] or expiry <= now:
                db.execute('DELETE FROM conversations WHERE id=? AND owner=?', (identity, owner))
            elif expiry < datetime.fromisoformat(record['expires_at']):
                record['expires_at'] = expiry.isoformat()
                cipher = Fernet(self.store._cipher(db).decrypt(wrapped))
                db.execute('UPDATE conversations SET record=? WHERE id=? AND owner=?',
                           (cipher.encrypt(_encoded(record)), identity, owner))

    def _clear(self, db, owner, *, disable=False):
        policy = self._policy(db, owner)
        count = db.execute('SELECT COUNT(*) FROM conversations WHERE owner=?', (owner,)).fetchone()[0]
        if count or db.execute('SELECT 1 FROM conversation_policies WHERE owner=?', (owner,)).fetchone():
            policy['generation'] += 1
            if disable: policy['enabled'] = False
            self._write_policy(db, owner, policy)
            db.execute('DELETE FROM conversations WHERE owner=?', (owner,))
        return count

    def policy(self, user):
        owner = _owner(user)
        with self.store._transaction() as db:
            self._expire(db, owner)
            policy = self._policy(db, owner)
            count = db.execute('SELECT COUNT(*) FROM conversations WHERE owner=?', (owner,)).fetchone()[0]
        return dict(available=settings.ALFRED_CONVERSATION_HISTORY_AUTHORIZED, enabled=policy['enabled'],
                    retention_days=policy['days'], conversations=count, maximum_days=MAX_DAYS,
                    rollback_requires_clear=policy['enabled'] or count > 0, learning_paused=policy.get('learning_paused') is True)

    def pause_learning(self, user, paused):
        """APP2-006: while paused, nothing this person says teaches ALFRED; kept in the same encrypted policy row."""
        if type(paused) is not bool:
            raise ValueError('Choose to pause or resume learning.')
        owner = _owner(user)
        with self.store._transaction() as db:
            policy = self._policy(db, owner)
            policy['learning_paused'] = paused
            self._write_policy(db, owner, policy)
        return self.policy(user)

    def configure(self, user, *, enabled, consent=False, days=None):
        if type(enabled) is not bool or type(consent) is not bool:
            raise ValueError('Choose an explicit private history policy.')
        if enabled and (not settings.ALFRED_CONVERSATION_HISTORY_AUTHORIZED or consent is not True):
            raise ConversationPermission('Private history requires explicit local-only consent.')
        if enabled and days is not None and (type(days) is not int or not 1 <= days <= MAX_DAYS):
            raise ValueError('Keep chats until you delete them, or choose 1 to 365 days.')
        owner = _owner(user)
        with self.store._transaction() as db:
            if not enabled: self._clear(db, owner, disable=True)
            policy = self._policy(db, owner)
            policy.update(enabled=enabled, days=days if enabled else policy['days'], generation=policy['generation']+1)
            self._write_policy(db, owner, policy)
            self._expire(db, owner)
        return self.policy(user)

    def clear(self, user):
        with self.store._transaction() as db:
            return self._clear(db, _owner(user))

    def list(self, user, *, search=None):
        if search is not None:
            if (not isinstance(search, str) or not search.strip() or len(search) > 128
                    or any(ord(c) < 32 or ord(c) == 127 for c in search)):
                raise ValueError('Use a search phrase of one to 128 characters.')
            search = search.strip().casefold()
        owner = _owner(user)
        with self.store._transaction() as db:
            self._enabled(db, owner); self._expire(db, owner)
            records = [self._read(db, owner, *row) for row in self._rows(db, owner)]
        results = []
        for record in sorted(records, key=lambda r:r['updated_at'], reverse=True):
            item = {key: record[key] for key in ('id', 'title', 'created_at', 'updated_at', 'expires_at', 'revision')}
            if search is not None:
                texts = [record['title']]
                for turn in record['turns']:
                    if not isinstance(turn, dict) or any(not isinstance(turn.get(key), str) for key in ('query', 'answer')):
                        raise RuntimeError('Private conversation verification failed; existing data is preserved.')
                    texts.extend((turn['query'], turn['answer']))
                item['matches_search'] = any(search in text.casefold() for text in texts)
            results.append(item)
        return results

    def create(self, user, title):
        title = _title(title)
        owner = _owner(user)
        with self.store._transaction() as db:
            policy = self._enabled(db, owner); self._expire(db, owner)
            if len(self._rows(db, owner)) >= MAX_CONVERSATIONS: raise ValueError('Private conversation limit reached.')
            now = datetime.now(timezone.utc)
            record = dict(kind='assistant_conversation', schema=1, owner=owner, id=uuid4().hex, title=title,
                revision=0, turns=[], created_at=now.isoformat(), updated_at=now.isoformat(),
                expires_at=(now+timedelta(days=policy['days'] or KEEP_UNTIL_DELETED)).isoformat())
            key = Fernet.generate_key()
            db.execute('INSERT INTO conversations VALUES(?,?,?,?)', (record['id'], owner,
                self.store._cipher(db).encrypt(key), Fernet(key).encrypt(_encoded(record))))
        created = self.get(user, record['id'])
        if created is None: raise ConversationConflict('Conversation was cleared during creation.')
        return created

    def _get(self, db, owner, identity):
        if not valid_id(identity): raise ValueError('Choose a saved private conversation.')
        row = db.execute('SELECT wrapped,record FROM conversations WHERE id=? AND owner=?', (identity, owner)).fetchone()
        if row is None: return None
        return self._read(db, owner, identity, *row)

    def get(self, user, identity):
        owner = _owner(user)
        with self.store._transaction() as db:
            self._enabled(db, owner); self._expire(db, owner)
            record = self._get(db, owner, identity)
        return {key:value for key,value in record.items() if key not in ('owner','kind','schema')} if record else None

    def delete(self, user, identity):
        if not valid_id(identity): raise ValueError('Choose a saved private conversation.')
        with self.store._transaction() as db:
            return db.execute('DELETE FROM conversations WHERE id=? AND owner=?', (identity, _owner(user))).rowcount

    def rename(self, user, identity, title, revision):
        title = _title(title)
        if type(revision) is not int or revision < 0: raise ValueError('Choose the current conversation revision.')
        owner = _owner(user)
        with self.store._transaction() as db:
            self._enabled(db, owner); self._expire(db, owner)
            record = self._get(db, owner, identity)
            if record is None: return None
            if record['revision'] != revision: raise ConversationConflict('Conversation changed. Reopen it before renaming.')
            record.update(title=title,revision=revision+1,updated_at=datetime.now(timezone.utc).isoformat())
            wrapped = db.execute('SELECT wrapped FROM conversations WHERE id=? AND owner=?', (identity, owner)).fetchone()[0]
            cipher = Fernet(self.store._cipher(db).decrypt(wrapped))
            db.execute('UPDATE conversations SET record=? WHERE id=? AND owner=?', (cipher.encrypt(_encoded(record)), identity, owner))
        return {key: record[key] for key in ('id','title','created_at','updated_at','expires_at','revision')}

    def prepare(self, user, identity, revision, request_id, question):
        if not valid_id(request_id) or type(revision) is not int or revision < 0: raise ValueError('Invalid conversation revision/request.')
        owner = _owner(user)
        digest = sha256(_json(question).encode()).hexdigest()
        with self.store._transaction() as db:
            policy = self._enabled(db, owner); self._expire(db, owner)
            record = self._get(db, owner, identity)
            if record is None: raise ConversationConflict('Conversation is no longer available.')
            for turn in record['turns']:
                if turn['request_id'] == request_id:
                    if turn['input_digest'] != digest: raise ConversationConflict('Request identity changed.')
                    return policy['generation'], turn
            if record['revision'] != revision or len(record['turns']) >= MAX_TURNS:
                raise ConversationConflict('Conversation changed or reached its turn limit.')
        return policy['generation'], None

    def context(self, user, identity, revision, generation):
        owner = _owner(user)
        with self.store._transaction() as db:
            policy = self._enabled(db, owner); self._expire(db, owner)
            record = self._get(db, owner, identity)
            if record is None or record['revision'] != revision or policy['generation'] != generation:
                raise ConversationConflict('Conversation or consent changed before inference.')
            turns = record['turns'][-3:]
        context = []
        for turn in turns:
            if turn.get('scope') != 'general' or turn.get('narrative_withheld'):
                continue
            if not isinstance(turn.get('query'), str) or not isinstance(turn.get('answer'), str):
                raise RuntimeError('Private conversation verification failed.')
            context.extend([{'role': role, 'content': text.encode()[:768].decode('utf-8', errors='ignore')}
                            for role, text in (('user', turn['query']), ('assistant', turn['answer']))])
        return context

    def append(self, user, identity, revision, request_id, question, result, generation, *, check=None):
        owner = _owner(user)
        # The local model's answers, and Gemini's answers to public questions (owner 2026-11-26); 'mock' is the synthetic test stand-in.
        if (result.get('provider') not in ('ollama', 'gemini', 'mock') or result.get('classification') != 'ai_generated_hypothesis'
                or result.get('financial_authority') is not False or not isinstance(result.get('answer'), str)
                or not 1 <= len(result['answer'].encode()) <= 16384):  # the longest answer either model may give
            raise ValueError('Only a validated assistant answer can be retained.')
        # Historical citations keep references only, never copied canonical amounts or memory content.
        sources = [{key:source[key] for key in ('ref','classification','url','verified_at') if key in source}
                   for source in result.get('sources', [])]
        for source in result.get('sources', []):
            if source.get('data', {}).get('document_selection', {}).get('mode') == 'explicit':
                sources += [dict(ref=f"{source['ref']}-document-{item['document_id']}",
                    classification='selected_document_reference',url=item['url'])
                    for item in source['data']['document_sources'] if item['url'] != source.get('url')]
        turn = dict(request_id=request_id, input_digest=sha256(_json(question).encode()).hexdigest(),
                    **question, answer=result['answer'], provider=result['provider'], classification='ai_generated_hypothesis',
                    financial_authority=False, sources=sources, narrative_withheld=bool(result.get('narrative_withheld')),
                    saved_at=datetime.now(timezone.utc).isoformat())
        with self.store._transaction() as db:
            if check is not None: check()
            policy = self._enabled(db, owner); self._expire(db, owner)
            record = self._get(db, owner, identity)
            if record is None or policy['generation'] != generation: raise ConversationConflict('Private history policy changed.')
            for existing in record['turns']:
                if existing['request_id'] == request_id:
                    if existing['input_digest'] != turn['input_digest']: raise ConversationConflict('Request identity changed.')
                    return record['revision']
            if record['revision'] != revision or len(record['turns']) >= MAX_TURNS: raise ConversationConflict('Conversation changed during inference.')
            record['turns'].append(turn); record['revision'] += 1; record['updated_at'] = turn['saved_at']
            wrapped = db.execute('SELECT wrapped FROM conversations WHERE id=? AND owner=?', (identity, owner)).fetchone()[0]
            cipher = Fernet(self.store._cipher(db).decrypt(wrapped))
            db.execute('UPDATE conversations SET record=? WHERE id=? AND owner=?', (cipher.encrypt(_encoded(record)), identity, owner))
            if check is not None: check()
            return record['revision']
