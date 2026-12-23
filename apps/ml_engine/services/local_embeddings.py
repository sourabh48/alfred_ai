"""Bounded embedding calls to the fixed local Ollama listener; no cloud fallback."""
from http.client import HTTPConnection, HTTPException
import json
import time
from math import isfinite, hypot

from .local_ai_limits import ollama_address, timeout_seconds


# Owner decision 2026-11-05: keep a model loaded for five idle minutes (Ollama's default). Reloading on every call
# took 23-30 s on this PC against the 30-second deadline.
KEEP_ALIVE = '5m'


class EmbeddingUnavailable(RuntimeError):
    pass


def validate_vector(value):
    if (not isinstance(value, list) or not 1 <= len(value) <= 4096
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not isfinite(v) or abs(v) > 1_000_000 for v in value)
            or not hypot(*value)):
        raise EmbeddingUnavailable('Local embedding response is invalid.')
    return value


class OllamaEmbeddings:
    model = 'all-minilm:latest'
    READ_SECONDS = None  # per socket wait; None uses ALFRED_LOCAL_AI_TIMEOUT_SECONDS
    cancellation = None

    def _request(self, method, path, payload=None, *, deadline=None, record=True):
        from .ai_lane import gives_way, turn  # AI speed S6: chat first, then alerts, then background
        lane_deadline = deadline if deadline is not None else getattr(self.cancellation, 'deadline', None)

        def once():
            with turn(lane_deadline):
                return self._send(method, path, payload, deadline=deadline, record=record)
        return gives_way(once)

    def _send(self, method, path, payload=None, *, deadline=None, record=True):
        if self.cancellation is not None:
            self.cancellation.check()
            deadline = min(deadline if deadline is not None else self.cancellation.deadline, self.cancellation.deadline)
        read_seconds=self.READ_SECONDS or timeout_seconds()
        timeout=read_seconds if deadline is None else min(read_seconds,deadline-time.monotonic())
        if timeout<=0: raise EmbeddingUnavailable('Local inference deadline exceeded.')
        connection = HTTPConnection(*ollama_address(), timeout=timeout)
        from .ai_lane import Yielded, watch
        watcher = watch(connection) if method == 'POST' and path in ('/api/chat', '/api/generate') else None
        try:
            if self.cancellation is not None:
                connection.connect()
                connection.auto_open = 0
                self.cancellation.attach(connection)
            body = json.dumps(payload, allow_nan=False).encode() if payload is not None else None
            connection.request(method, path, body=body, headers={'Content-Type': 'application/json', 'Accept-Encoding': 'identity'})
            response = connection.getresponse()
            if response.status != 200 or response.getheader('Content-Encoding', 'identity') != 'identity':
                raise EmbeddingUnavailable('Local embedding service is unavailable.')
            if deadline is None:
                raw = response.read(256 * 1024 + 1)
            else:
                raw=bytearray()
                while len(raw)<=256*1024:
                    left=deadline-time.monotonic()
                    if left<=0: raise EmbeddingUnavailable('Local inference deadline exceeded.')
                    sock=connection.sock or response.fp.raw._sock
                    sock.settimeout(min(read_seconds,left))
                    chunk=response.read1(min(8192,256*1024+1-len(raw)))
                    if not chunk: break
                    raw.extend(chunk)
            if len(raw) > 256 * 1024:
                raise EmbeddingUnavailable('Local embedding response exceeds its limit.')
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise ValueError()
            if record and path in ('/api/chat', '/api/generate') and isinstance(payload, dict):
                from .ai_speed import record as remember_speed  # S1 speed ledger: timings only, never text
                remember_speed(self, payload, result)
            return result
        except (OSError, HTTPException, ValueError, KeyError, TypeError, UnicodeError):
            if watcher is not None and watcher.stopped: raise Yielded() from None  # a chat took the model: try again after it
            if self.cancellation is not None: self.cancellation.check()
            raise EmbeddingUnavailable('Local embedding service is unavailable.') from None
        finally:
            if watcher is not None: watcher.done.set()
            if self.cancellation is not None: self.cancellation.detach(connection)
            connection.close()

    def _digest(self, *, deadline=None):
        models = self._request('GET', '/api/tags', **({'deadline':deadline} if deadline is not None else {})).get('models', [])
        if not isinstance(models, list) or any(not isinstance(item, dict) for item in models):
            raise EmbeddingUnavailable('Local embedding response is invalid.')
        item = next((item for item in models if item.get('name') == self.model), {})
        if item.get('remote_host') or item.get('remote_model'):
            raise EmbeddingUnavailable('A local embedding model is required.')
        digest = item.get('digest')
        if not isinstance(digest, str) or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
            raise EmbeddingUnavailable('The local embedding model is unavailable.')
        return digest

    def embed_many(self, texts, *, deadline=None):
        """Vectors for a few passages in one call; an over-long passage is cut to the model's window."""
        budget = {'deadline': deadline} if deadline is not None else {}
        before = self._digest(**budget)
        result = self._request('POST', '/api/embed', {'model': self.model, 'input': texts, 'truncate': True, 'keep_alive': KEEP_ALIVE}, **budget)
        vectors = result.get('embeddings')
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise EmbeddingUnavailable('Local embedding response is invalid.')
        vectors = [validate_vector(vector) for vector in vectors]
        if self._digest(**budget) != before:
            raise EmbeddingUnavailable('Local embedding model changed during processing.')
        return vectors, f'{self.model}@{before}'

    def embed(self, text, *, deadline=None):
        if not isinstance(text, str) or not text.strip() or len(text.encode('utf-8')) > 8192:
            raise ValueError('Enter a non-empty memory/query within 8192 bytes.')
        if deadline is not None and (isinstance(deadline,bool) or not isinstance(deadline,(int,float)) or not isfinite(deadline)):
            raise ValueError('Choose a finite local processing deadline.')
        budget={'deadline':deadline} if deadline is not None else {}
        before = self._digest(**budget)
        result = self._request('POST', '/api/embed', {'model': self.model, 'input': text, 'truncate': False, 'keep_alive': KEEP_ALIVE},**budget)
        try:
            vector = validate_vector(result['embeddings'][0])
        except (KeyError, IndexError, TypeError):
            raise EmbeddingUnavailable('Local embedding response is invalid.') from None
        if self._digest(**budget) != before:
            raise EmbeddingUnavailable('Local embedding model changed during processing.')
        return vector, f'{self.model}@{before}'
