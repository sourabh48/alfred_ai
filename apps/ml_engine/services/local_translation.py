"""ASSIST2-017: translate an answer or a document excerpt with the local model only. Nothing is saved or sent out.

The original text is always shown beside the translation, so a cited source keeps its own words. A translation that
contains a number the original does not is withheld: the model must not change or add figures.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter

LANGUAGES = ("English", "Hindi", "Bengali", "Marathi", "Tamil", "Telugu", "Kannada", "Malayalam", "Gujarati", "Punjabi",
             "Urdu", "Odia", "French", "German", "Spanish", "Japanese", "Chinese", "Arabic")
# APP2-014: a question written in one of these scripts is answered in its language (translated on this PC).
SCRIPTS = {"DEVANAGARI": "Hindi", "BENGALI": "Bengali", "GUJARATI": "Gujarati", "GURMUKHI": "Punjabi", "TAMIL": "Tamil",
           "TELUGU": "Telugu", "KANNADA": "Kannada", "MALAYALAM": "Malayalam", "ORIYA": "Odia", "ARABIC": "Urdu"}
INDIAN = {*SCRIPTS.values(), "Marathi"}
MAX_CHARS = 3000
NOTE = "Translated on this PC by the local AI. Check it against the original beside it; nothing was saved or sent."


class TranslationError(ValueError):
    pass


def _numbers(text):
    plain = "".join(str(unicodedata.digit(char)) if char.isdigit() else char for char in text)
    return re.findall(r"\d+", re.sub(r"(?<=\d)[,.](?=\d)", "", plain))


def written_in(text: str) -> str | None:
    """The Indian language a text is mostly written in, by script (Devanagari is taken as Hindi), else None."""
    scripts = Counter(unicodedata.name(char, "").split(" ")[0] for char in text if char.isalpha())
    script = scripts.most_common(1)[0][0] if scripts else ""
    return SCRIPTS.get(script)


def in_script(text: str, language: str) -> bool:
    return written_in(text) == ("Hindi" if language == "Marathi" else language)


def question_in_english(query: str, *, local=None) -> str:
    """A spoken or typed question in English, so instant answers, action cards and record lookups understand it: asked in
    Hindi as it was, the model made up an answer (2026-12-23). The words as asked when it cannot be translated safely."""
    from .instant_answers import intent
    try:
        reply, _ = _reply(query, "English", local)
    except Exception:  # the local model is busy or off
        return query
    if reply and not set(_numbers(reply)) - set(_numbers(query)):
        return reply
    # The small model often turns "how much did I spend?" into "I spent ₹1,200": ALFRED's own figures replace the made-up one.
    asked = " ".join(re.sub(r"₹?\s*\d[\d,.]*\d|₹?\s*\d", "", reply).split())
    return asked if intent(asked) and not _numbers(query) else query


def _reply(text, language, local=None):
    """The local model's own translation, unchecked except for invented source refs, and the model's name."""
    from .hybrid_intelligence import ANSWER_STYLES, OllamaReasoner
    from .local_ai_limits import deadline, max_output_tokens as output_token_cap

    if language not in LANGUAGES:
        raise TranslationError("Choose one of the listed languages.")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_CHARS:
        raise TranslationError(f"Give up to {MAX_CHARS} characters to translate.")
    reasoner = local if local is not None else OllamaReasoner()
    script = f" Write it only in {language} script." if language in INDIAN else ""
    query = f"Translate into {language}.{script} Keep source refs in square brackets exactly as written.\n\n{text.strip()}"
    reply = reasoner.reason({"query": query, "sources": [], "response_style": "translate"},
                            max_output_tokens=min(ANSWER_STYLES["translate"][0], output_token_cap()), deadline=deadline())
    reply = reply.strip() if isinstance(reply, str) else ""
    # A source ref the original does not have is invented (qwen3.5:4b added "[web-1]", 2026-12-03): drop it, never show it.
    reply = re.sub(r"\s*\[[^\[\]]{1,40}\]", lambda ref: ref.group(0) if ref.group(0).strip() in text else "", reply).strip()
    return reply, getattr(reasoner, "model", None)


def translate(text, language, *, local=None) -> dict:
    reply, model = _reply(text, language, local)
    result = {"original": text, "language": language, "model": model if isinstance(model, str) else None, "note": NOTE}
    added = sorted(set(_numbers(reply)) - set(_numbers(text)))
    if reply and language in INDIAN and not in_script(reply, language):  # asked for Tamil, the small model sometimes repeats the English
        return result | {"translation": None, "withheld": True,
                         "note": f"The local AI did not write this in {language}. Nothing was saved or sent."}
    if not reply or added:  # shortcut: compares digit groups only; a reordered date with the same digits passes
        return result | {"translation": None, "withheld": True,
                         "note": "The translation was withheld because its numbers did not match the original. Nothing was saved or sent."}
    return result | {"translation": reply, "withheld": False}
