"""ASSIST2-030: what ALFRED did for a person, in a log that shows if it was changed afterwards (owner 2026-12-23).

Every entry carries a fingerprint of itself and of the entry before it, and the vault keeps the newest fingerprint and the
count, so a changed, removed, added or reordered entry breaks the chain. Entries are encrypted in the person's local vault.
Limit: replacing the whole vault with an older copy of itself is not detected; the backup is the reference for that.
"""
from __future__ import annotations

import json
import logging
from hashlib import sha256

from cryptography.fernet import InvalidToken
from django.db import transaction
from django.utils import timezone

from .chat_reminders import _store

logger = logging.getLogger(__name__)
KEY, START = "activity_head", "0" * 64
SHOWN = 30


def _digest(previous, number, body):
    return sha256(f"{previous}\n{number}\n{body}".encode()).hexdigest()


def add(user, what, how):
    """Write one entry. A log that cannot be written never undoes or blocks what was already done."""
    from .persistent_memory import _owner
    try:
        store, owner = _store(), _owner(user)
        body = json.dumps({"at": timezone.now().isoformat(timespec="seconds"), "what": str(what)[:400], "how": how}, ensure_ascii=False, sort_keys=True)
        with store._transaction() as db:
            state = store._sync_state(db, owner)
            count, previous = state.get(KEY, [0, START])
            digest = _digest(previous, count + 1, body)
            db.execute("INSERT INTO activity_log VALUES(?,?,?)", (owner, count + 1, store._cipher(db).encrypt(json.dumps([body, digest]).encode())))
            state[KEY] = [count + 1, digest]
            store._write_sync_state(db, owner, state)
    except Exception as error:
        logger.warning("An action could not be written to the activity log (%s)", type(error).__name__)


def after_commit(user, what, how):
    transaction.on_commit(lambda: add(user, what, how))


def review(user):
    """The newest entries and whether the whole chain still holds.
    shortcut: walks every entry each time; keep a checked-up-to mark when a log passes some 20,000 entries."""
    from .persistent_memory import _owner
    store, owner = _store(), _owner(user)
    with store._transaction() as db:
        count, head = store._sync_state(db, owner).get(KEY, [0, START])
        rows, cipher = db.execute("SELECT number,record FROM activity_log WHERE owner=? ORDER BY number", (owner,)).fetchall(), store._cipher(db)
    previous, broken, entries = START, None, []
    for place, (number, record) in enumerate(rows, 1):
        try:
            body, digest = json.loads(cipher.decrypt(record))
        except (InvalidToken, ValueError):
            broken = broken or place
            continue
        if number != place or digest != _digest(previous, place, body):
            broken = broken or place
        previous = digest
        entries.append(json.loads(body))
    if broken is None and (len(rows), previous) != (count, head):
        broken = min(len(rows), count) + 1
    return {"entries": entries[-SHOWN:][::-1], "count": len(rows), "intact": broken is None, "broken_at": broken}
