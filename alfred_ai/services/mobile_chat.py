"""Ask ALFRED in the phone app (LINK2-006, owner 2026-12-03): the PC's own Ask ALFRED answers; the phone keeps nothing.

A question goes through the same answer path as Ask ALFRED on the PC (local first, sensitive data stays on this PC,
sources and trust labels), at the AI lane's live-chat level (a web request), and is saved in the PC's chat history when
the person turned history on. A reminder or watch asked for in chat waits for a confirm tap; a savings-goal change touches
money, so it also needs a passkey in the last five minutes. Deleting and settings stay on the PC.
"""
from __future__ import annotations

import base64
import logging

from django.core.cache import cache
from django.utils import timezone

from alfred_ai.services.mobile_devices import MobileError
from apps.ml_engine.services.local_translation import question_in_english, written_in
from apps.ml_engine.services.memory_sync import valid_id

LOGGER = logging.getLogger(__name__)

RATE, WINDOW = 20, 300  # questions per paired phone per five minutes
FIELDS = ("answer", "provider", "grounding", "narrative_withheld", "local_model", "answer_seconds", "how")


def _limit(device):
    key = f"mobile-chat:{device['id']}"
    cache.add(key, 0, WINDOW)
    if cache.incr(key) > RATE:
        raise MobileError(f"That is {RATE} questions in five minutes from this phone. Wait a few minutes.", 429)


def _history(user):
    from apps.ml_engine.api.memory import memory_store
    from apps.ml_engine.services.conversation_history import ConversationHistory
    history = ConversationHistory(memory_store())
    return history if history.policy(user)["enabled"] else None


def _in_language(reply: dict, language: str | None) -> dict:
    """APP2-014: the answer in the question's language by this PC's own model; the English original stays beside it."""
    if not language or language == "English" or not reply.get("answer"):
        return reply
    from apps.ml_engine.services.local_translation import MAX_CHARS, in_script, translate
    if in_script(reply["answer"], language):  # the question went in as asked and the model replied in its language
        return reply
    try:
        done = translate(reply["answer"][:MAX_CHARS], language)
    except Exception:  # the local model is busy or off: the English answer is still right
        done = {"withheld": True}
    if done["withheld"]:
        return {**reply, "language_note": f"ALFRED could not put this answer into {language} on this PC, so it is in English."}
    return {**reply, "answer": done["translation"], "original": reply["answer"],
            "language_note": f"Translated into {language} on this PC. The English original is below it."}


def ask(user, device, data, still_signed_in, *, language=None, counted=False):
    """One answer for the phone: {"answer": …} or {"proposal": …} for an action that waits for a tap."""
    from types import SimpleNamespace
    from uuid import uuid4
    from apps.ml_engine.api.views import AlfredPersonalInsightsAPI
    from apps.ml_engine.services.assistant_actions import MONEY_ACTIONS, ActionError, prepare
    query = data.get("query")
    if not isinstance(query, str) or not query.strip() or len(query.encode()) > 1024 or set(data) - {"query", "conversation", "private"} \
            or data.get("private", False) not in (True, False):
        raise MobileError("Ask one question of up to 1,000 characters.", 400)
    if not counted:
        _limit(device)
    from apps.behavioral.wellbeing import chat_helplines, crisis_in_chat
    if crisis_in_chat(query) == "help":  # in the person's own words, before any translation
        return {"answer": chat_helplines(query), "provider": "local_evidence", "sources": []}
    language = language or written_in(query)
    if language and language != "English":
        query = question_in_english(query)[:1000]
    from .pocket_documents import find
    if pocket := find(user, query):  # APP2-011: "show my bike insurance"
        return pocket
    from apps.ml_engine.services import everyday
    try:
        if done := everyday.run(user, query):  # an alarm set from the phone rings on the PC, and notifies the phone if it asked for that
            return _in_language({"answer": done, "provider": "local_evidence", "sources": []}, language)
        proposal = prepare(user, query, timezone.localdate())
    except (ActionError, everyday.ReminderError) as exc:
        return {"answer": str(exc), "provider": "local_evidence", "sources": []}
    except (RuntimeError, OSError):
        raise MobileError(everyday.LOCKED, 503) from None
    if proposal:
        return {"proposal": {**proposal, "needs_passkey": proposal["action"] in MONEY_ACTIONS}}
    payload = {"query": query, "scope": "general", "cloud_consent": False, "query_sensitivity": "sensitive"}
    conversation = data.get("conversation")
    request = SimpleNamespace(user=user)  # answer() reads only the person; the phone's token check replaces the PC session
    from apps.ml_engine.services.brain import PRIVATE_CHAT
    private = data.get("private") is True  # APP2-006: no history and nothing learned
    token = PRIVATE_CHAT.set(private)
    try:
        history = None if private else _history(user)
        if history:  # the same private history as Ask ALFRED on the PC; the phone holds only the conversation id
            wanted = conversation.get("id") if isinstance(conversation, dict) else None
            record = history.get(user, wanted) if valid_id(wanted) else None
            record = record or history.create(user, query[:80])
            payload.update(conversation_id=record["id"], conversation_revision=record["revision"], request_id=uuid4().hex)
        result = AlfredPersonalInsightsAPI().answer(request, payload, still_signed_in=still_signed_in).data
        still_signed_in()  # a phone removed while the PC was answering gets nothing, with or without history
    except MobileError:
        raise
    except ValueError as exc:
        raise MobileError(str(exc) or "ALFRED could not take that question.", 400) from None
    except Exception:  # the model, vault or index failed: say so, keep nothing
        LOGGER.warning("A phone question could not be answered.", exc_info=True)
        raise MobileError("ALFRED could not answer just now. Try again in a moment.", 503) from None
    finally:
        PRIVATE_CHAT.reset(token)
    reply = {key: result[key] for key in FIELDS if key in result}
    reply["sources"] = [{key: source.get(key) for key in ("ref", "classification", "verified_at") if source.get(key) is not None}
                        for source in result.get("sources", []) if isinstance(source, dict)][:8]
    if "conversation" in result:
        reply["conversation"] = result["conversation"]
    return _in_language(reply, language)


def voice(user, device, audio: bytes, language: str, still_signed_in):
    """APP2-002/014: hold to talk. This PC's Whisper turns the recording into words, Ask ALFRED answers them, and this PC's
    Piper reads the answer back in the same language. The audio is never stored and no other host hears it."""
    from apps.ml_engine.services import speech
    if language not in speech.LANGUAGES:
        raise MobileError("Choose one of the listed languages.", 400)
    _limit(device)  # before the PC works on the recording
    try:
        heard = speech.transcribe(audio, language)
    except speech.SpeechError as exc:
        raise MobileError(str(exc), 400) from None
    except speech.SpeechUnavailable as exc:
        raise MobileError(str(exc), 503) from None
    if not heard:
        return {"heard": "", "answer": "ALFRED did not hear any words. Hold the button while you speak.", "provider": "local_evidence", "sources": []}
    reply = {**ask(user, device, {"query": heard[:1000]}, still_signed_in, language=speech.LANGUAGES[language], counted=True), "heard": heard}
    if reply.get("answer"):
        try:  # shortcut: reads the first 600 characters aloud; split into pieces if long spoken answers are wanted
            reply["audio"] = base64.b64encode(speech.speak(reply["answer"], language)).decode("ascii")
        except (speech.SpeechError, speech.SpeechUnavailable):
            reply["voice_note"] = f"No {speech.LANGUAGES[language]} voice is installed on your PC, so the answer is shown, not read aloud."
    return reply


def receipt(user, device, photo: bytes):
    """APP2-003: "Snap a receipt" in the phone chat. The photo (redrawn smaller on the phone, which also drops its location
    data) is read by this PC's own vision model and becomes a spend card; nothing is kept, and the spend needs a fresh
    passkey to confirm."""
    from apps.ml_engine.services.assistant_actions import ActionError, prepare_receipt
    from apps.ml_engine.services.image_questions import ImageQuestionError
    from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
    _limit(device)
    try:
        return {"proposal": {**prepare_receipt(user, photo, timezone.localdate()), "needs_passkey": True}}
    except (ActionError, ImageQuestionError) as exc:
        raise MobileError(str(exc), 400) from None
    except EmbeddingUnavailable as exc:
        raise MobileError(str(exc) if "image" in str(exc) or "photo" in str(exc) else "ALFRED on your PC could not read it just now.", 503) from None


def confirm(user, device, data):
    """Apply one action the person tapped Confirm on; savings goals need a fresh passkey (checked by the caller)."""
    from apps.ml_engine.services.assistant_actions import ActionError, cancel, confirm as apply
    if data.get("cancel") is True and set(data) == {"cancel", "proposal_id"}:
        try:
            return cancel(user, data["proposal_id"])
        except ActionError as exc:
            raise MobileError(str(exc), 400) from None
    if set(data) != {"proposal_id", "action", "fields", "confirmed"} or data.get("confirmed") is not True:
        raise MobileError("Confirm the action shown.", 400)
    try:
        return apply(user, data["proposal_id"], data["action"], data["fields"])
    except ActionError as exc:
        raise MobileError(str(exc), 409) from None


def memory(user, device, data):
    """APP2-006: what ALFRED remembers, each with its source, and the pause-learning switch. Editing and forgetting stay
    on the PC, because deleting is PC-only."""
    from apps.ml_engine.api.memory import memory_store
    from apps.ml_engine.services.conversation_history import ConversationHistory
    if set(data) - {"learning_paused"} or data.get("learning_paused", False) not in (True, False):
        raise MobileError("Choose to pause or resume learning.", 400)
    store = memory_store()
    history = ConversationHistory(store)
    policy = history.pause_learning(user, data["learning_paused"]) if "learning_paused" in data else history.policy(user)
    items = []
    for item in store.list_memories(user)[:100]:
        content, source = item.get("content"), item.get("provenance")
        text = content.get("statement") if isinstance(content, dict) and isinstance(content.get("statement"), str) else None
        items.append({"text": (text or "A saved memory (open it on your PC)")[:300],
                      "source": (source.get("source") if isinstance(source, dict) and isinstance(source.get("source"), str)
                                 else "Saved by you")[:120],
                      "saved": item.get("verified_at")})
    return {"items": items, "learning_paused": policy["learning_paused"], "history_on": policy["enabled"],
            "note": "Edit or forget a memory on your PC: Settings, Memory."}
