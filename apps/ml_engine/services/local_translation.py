"""ASSIST2-017: translate an answer or a document excerpt with the local model only. Nothing is saved or sent out.

The original text is always shown beside the translation, so a cited source keeps its own words. A translation that
contains a number the original does not is withheld: the model must not change or add figures.
"""
from __future__ import annotations

import re
import unicodedata

LANGUAGES = ("English", "Hindi", "Bengali", "Marathi", "Tamil", "Telugu", "Kannada", "Malayalam", "Gujarati", "Punjabi",
             "Urdu", "Odia", "French", "German", "Spanish", "Japanese", "Chinese", "Arabic")
MAX_CHARS = 3000
NOTE = "Translated on this PC by the local AI. Check it against the original beside it; nothing was saved or sent."


class TranslationError(ValueError):
    pass


def _numbers(text):
    plain = "".join(str(unicodedata.digit(char)) if char.isdigit() else char for char in text)
    return re.findall(r"\d+", re.sub(r"(?<=\d)[,.](?=\d)", "", plain))


def translate(text, language, *, local=None) -> dict:
    from .hybrid_intelligence import ANSWER_STYLES, OllamaReasoner
    from .local_ai_limits import deadline, max_output_tokens as output_token_cap

    if language not in LANGUAGES:
        raise TranslationError("Choose one of the listed languages.")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_CHARS:
        raise TranslationError(f"Give up to {MAX_CHARS} characters to translate.")
    reasoner = local if local is not None else OllamaReasoner()
    query = f"Translate into {language}. Keep source refs in square brackets exactly as written.\n\n{text.strip()}"
    reply = reasoner.reason({"query": query, "sources": [], "response_style": "translate"},
                            max_output_tokens=min(ANSWER_STYLES["translate"][0], output_token_cap()), deadline=deadline())
    reply = reply.strip() if isinstance(reply, str) else ""
    # A source ref the original does not have is invented (qwen3.5:4b added "[web-1]", 2026-12-03): drop it, never show it.
    reply = re.sub(r"\s*\[[^\[\]]{1,40}\]", lambda ref: ref.group(0) if ref.group(0).strip() in text else "", reply).strip()
    model = getattr(reasoner, "model", None)
    result = {"original": text, "language": language, "model": model if isinstance(model, str) else None, "note": NOTE}
    added = sorted(set(_numbers(reply)) - set(_numbers(text)))
    if not reply or added:  # shortcut: compares digit groups only; a reordered date with the same digits passes
        return result | {"translation": None, "withheld": True,
                         "note": "The translation was withheld because its numbers did not match the original. Nothing was saved or sent."}
    return result | {"translation": reply, "withheld": False}
