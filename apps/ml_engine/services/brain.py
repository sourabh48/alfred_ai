"""ALFRED's central brain (owner decision 2026-11-20): examples the local models learn from.

Each example is encrypted with the private memory vault's key and kept per owner in the vault database on this PC.
That folder is inside the encrypted recovery archive that scripts/cloud_backup.py copies to R2, so the brain is backed up
with it and never leaves the PC unencrypted. Like a chat app (owner 2026-11-26, "like Claude and Codex"), general know-how is
shared and a person's own words are not: public answers and made-up practice messages teach ALFRED for everyone, while each
person's real travel messages and corrections are read back only for that person. A reset still removes all of a person's own.
"""
from contextvars import ContextVar
import logging
from pathlib import Path
import re
import time
from uuid import uuid4

from cryptography.fernet import InvalidToken
from django.conf import settings

from .persistent_memory import MemoryStore, _json, _owner

logger = logging.getLogger(__name__)
KINDS = ("travel_reading", "travel_practice", "public_answer", "correction")  # correction: APP2-015, the person's own  # travel_practice: Gemini's made-up messages, never lessons
SHARED = ("public_answer", "travel_practice")  # never a person's own messages
ANSWER_DAYS = 180  # an outside answer older than this is not used again
PER_KIND = 500  # shortcut: the oldest examples are dropped past this; raise it with a measured fine-tuning budget
PRIVATE_CHAT = ContextVar("alfred_private_chat", default=False)  # APP2-006: a private chat teaches nothing


def _store():
    return MemoryStore(Path(settings.ALFRED_MEMORY_DIR))


def remember(user, kind, example, *, store=None):
    """Save one example; a bounded JSON object, newest kept."""
    if kind not in KINDS or not isinstance(example, dict) or not example:
        raise ValueError("Choose a known example kind and a non-empty example.")
    owner, text, store = _owner(user), _json(example), store or _store()
    with store._transaction() as db:
        db.execute("INSERT INTO brain_examples(id,owner,kind,created,record) VALUES(?,?,?,?,?)",
                   (uuid4().hex, owner, kind, time.time(), store._cipher(db).encrypt(text.encode())))
        db.execute("DELETE FROM brain_examples WHERE owner=? AND kind=? AND id NOT IN "
                   "(SELECT id FROM brain_examples WHERE owner=? AND kind=? ORDER BY created DESC LIMIT ?)",
                   (owner, kind, owner, kind, PER_KIND))


def examples(user, kind, *, limit=PER_KIND, store=None, dated=False):
    """Examples of one kind, newest first: everyone's for a shared kind, else only this owner's; unreadable ones are skipped.
    `dated` adds the day each was saved, as `answered_on`."""
    import json
    from datetime import datetime
    owner, store, found = _owner(user), store or _store(), []
    with store._transaction() as db:
        cipher = store._cipher(db)
        rows = (db.execute("SELECT record,created FROM brain_examples WHERE kind=? ORDER BY created DESC LIMIT ?", (kind, int(limit)))
                if kind in SHARED else
                db.execute("SELECT record,created FROM brain_examples WHERE owner=? AND kind=? ORDER BY created DESC LIMIT ?",
                           (owner, kind, int(limit)))).fetchall()
        for record, created in rows:
            try:
                item = json.loads(cipher.decrypt(record))
                found.append(item | {"answered_on": datetime.fromtimestamp(created).date().isoformat()} if dated else item)
            except (InvalidToken, ValueError):
                continue
    return found


def try_remember(user, kind, example, *, store=None):
    """remember(), but a closed or busy vault never stops the conversation that taught it.
    Nothing is kept from a private chat or while the person paused learning (APP2-006)."""
    if PRIVATE_CHAT.get():
        return False
    try:
        from .conversation_history import ConversationHistory
        if ConversationHistory(store or _store()).policy(user)["learning_paused"]:
            return False
        remember(user, kind, example, store=store)
        return True
    except Exception as exc:
        logger.info("Brain example not saved: %s", type(exc).__name__)
        return False


def try_examples(user, kind, **options):
    try:
        return examples(user, kind, **options)
    except Exception as exc:
        logger.info("Brain examples not read: %s", type(exc).__name__)
        return []


def reading_messages(message, today):
    """System and user turns exactly as the travel reader sends them (LocalChat.ask), so training matches use."""
    import json
    from apps.mobility.services.travel.understanding import SCHEMA, system_prompt
    return [{"role": "system", "content": system_prompt(today) + " Output schema: " + json.dumps(SCHEMA, separators=(",", ":"))},
            {"role": "user", "content": json.dumps({"message": message, "alfred_last_asked": None}, ensure_ascii=False)}]


def reading_answer(meant):
    """Every reader field in the schema's order, null or [] when unstated, the way the base model answers: the reader's
    JSON grammar keeps that order, so an answer learned in another order skipped the destination (2026-12-17)."""
    import json
    from apps.mobility.services.travel.understanding import SCHEMA
    return json.dumps({key: meant.get(key, [] if spec.get("type") == "array" else None)
                       for key, spec in SCHEMA["properties"].items()}, ensure_ascii=False)


def _readings(user, store):
    """(message, meant, held back) for the made-up practice, oldest first; every tenth example is held back."""
    for item in reversed(examples(user, "travel_practice", store=store)):
        if isinstance(item.get("message"), str) and isinstance(item.get("meant"), dict):
            yield item["message"], item["meant"], item.get("held_back") is True


def training_chats(user, *, store=None, today=None):
    """The SHARED examples as chat records for fine-tuning, oldest first; held-back practice is left out. Every account on
    this PC talks to the trained model, so a person's own trip messages and corrections never train it (owner 2026-12-23);
    they still guide that person's own answers."""
    import json
    from django.utils import timezone
    today, out = today or timezone.localdate(), []
    for message, meant, held_back in _readings(user, store):
        if not held_back:
            out.append({"messages": [*reading_messages(message, today),
                                     {"role": "assistant", "content": reading_answer(meant)}]})
    for item in reversed(examples(user, "public_answer", store=store)):
        if _lasting(item.get("question")) and isinstance(item.get("answer"), str):
            out.append({"messages": [{"role": "user", "content": item["question"]},
                                     {"role": "assistant", "content": item["answer"]}]})
    return out


def held_back(user, *, store=None, today=None):
    """Practice examples kept out of training, to score the fine-tuned model against the current one."""
    from django.utils import timezone
    today = today or timezone.localdate()
    return [{"messages": reading_messages(message, today), "expected": meant}
            for message, meant, kept_back in _readings(user, store) if kept_back]


STOP = set("the and for with from what which when where does how why who whose that this these those are was were has have "
           "can should would could about tell give explain mean means".split())


def _lasting(question):
    """A question whose answer does not change with time: "Latest repo rate" is out of date in weeks, so ALFRED neither
    learns that answer nor uses it again."""
    from .web_lookup import CURRENT
    return isinstance(question, str) and not CURRENT.search(question)


def _words(text):
    return set(re.findall(r"[^\W\d_]{3,}", str(text).casefold())) - STOP


def similar_public_answers(user, query, *, store=None, limit=2):
    """Gemini answers of the last ANSWER_DAYS to questions sharing most of this one's words, each with its date."""
    from datetime import date, timedelta
    words = _words(query)
    if len(words) < 2 or not _lasting(query):
        return []
    scored, oldest = [], (date.today() - timedelta(days=ANSWER_DAYS)).isoformat()
    for item in try_examples(user, "public_answer", limit=200, store=store, dated=True):
        if item["answered_on"] < oldest or not _lasting(item.get("question")):
            continue
        shared = words & _words(item.get("question", ""))
        if len(shared) >= max(2, (len(words) + 1) // 2) and isinstance(item.get("answer"), str):
            scored.append((len(shared), item))
    return [item for _, item in sorted(scored, key=lambda pair: -pair[0])[:limit]]


def give_feedback(user, data, *, store=None):
    """APP2-015: thumbs up or down on an answer, with an optional "that's wrong, it's X". Kept as this person's own
    example (never shared), listed under "Learned from your corrections" and undoable; nothing is kept while learning is
    paused."""
    if not isinstance(data, dict) or set(data) - {"question", "answer", "verdict", "correction"}:
        raise ValueError("Send the question, the answer and a thumbs up or down.")
    question, answer, verdict, fix = data.get("question"), data.get("answer"), data.get("verdict"), data.get("correction")
    bad_fix = fix is not None and (verdict == "up" or not isinstance(fix, str) or not fix.strip())
    if verdict not in ("up", "down") or bad_fix or not all(isinstance(text, str) and text.strip() for text in (question, answer)):
        raise ValueError("Send the question, the answer and a thumbs up or down; a correction goes with thumbs down.")
    from .conversation_history import ConversationHistory
    store = store or _store()
    if PRIVATE_CHAT.get() or ConversationHistory(store).policy(user)["learning_paused"]:
        return {"saved": False, "message": "Learning is paused, so this was not kept."}
    example = {"question": question.strip()[:500], "answer": answer.strip()[:3000], "verdict": verdict,
               **({"correction": fix.strip()[:1000]} if fix else {})}
    remember(user, "correction", example, store=store)
    return {"saved": True, "message": "Thanks. ALFRED will use this from now on." if fix or verdict == "up" else
            "Thanks. Tell ALFRED what the right answer is, and it will use that from now on."}


def corrections(user, *, store=None):
    """This person's feedback, newest first, with ids for undo."""
    import json
    owner, store, found = _owner(user), store or _store(), []
    with store._transaction() as db:
        cipher = store._cipher(db)
        for identity, created, record in db.execute(
                "SELECT id,created,record FROM brain_examples WHERE owner=? AND kind='correction' ORDER BY created DESC LIMIT 200", (owner,)):
            try:
                found.append({"id": identity, "created": created, **json.loads(cipher.decrypt(record))})
            except (InvalidToken, ValueError):
                continue
    return found


def undo_correction(user, identity, *, store=None):
    """Remove one of this person's corrections; another person's id removes nothing."""
    store = store or _store()
    with store._transaction() as db:
        return db.execute("DELETE FROM brain_examples WHERE id=? AND owner=? AND kind='correction'",
                          (str(identity), _owner(user))).rowcount


def similar_corrections(user, query, *, store=None, limit=2):
    """This person's corrected or thumbs-up answers to questions sharing most of this one's words; the model reads them."""
    words = _words(query)
    if len(words) < 2:
        return []
    scored = []
    for item in try_examples(user, "correction", limit=200, store=store):
        right = item.get("correction") or (item.get("answer") if item.get("verdict") == "up" else None)
        shared = words & _words(item.get("question", ""))
        if right and len(shared) >= max(2, (len(words) + 1) // 2):
            scored.append((len(shared), {"question": item.get("question"), "right_answer": right}))
    return [item for _, item in sorted(scored, key=lambda pair: -pair[0])[:limit]]
