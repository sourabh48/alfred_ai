"""ASSIST2-006: choose the local chat models from those installed in this PC's Ollama (OpenJarvis gap, written independently).

Only names the configured local Ollama lists are accepted; cloud-proxied and embedding models are left out. The choice is
saved like the other shared switches (config/local.env, through online_services) and applies at once here; ALFRED's other
process takes it over at its next question (refresh). With no choice saved, the start-up values in config/local.env or
settings stay in use. The embedding model is fixed: changing it would invalidate every saved memory vector.
"""
from __future__ import annotations

import re
import time

from django.conf import settings
from django.core.cache import cache

from alfred_ai.services import online_services

CHOICES = {
    "ALFRED_MEMORY_OLLAMA_MODEL": "Main model: answers, records, documents and memory",
    "ALFRED_QUICK_OLLAMA_MODEL": "Quick model: short everyday questions",
}
# The nightly promotion may also move these two; the context sizes must match in both processes, or Ollama reloads the model.
SHARED = (*CHOICES, "ALFRED_TRAVEL_READING_MODEL", "ALFRED_VISION_OLLAMA_MODEL", "ALFRED_LOCAL_AI_CONTEXT_BY_MODEL")
NAME = re.compile(r"[\w.:-]{1,100}")
_seen = [None]  # (path, time) of config/local.env when this process last took its models from it


def installed() -> list[str]:
    """Chat-capable model names this PC's Ollama lists; raises EmbeddingUnavailable when it does not answer."""
    from apps.ml_engine.services.local_embeddings import OllamaEmbeddings

    models = OllamaEmbeddings()._request("GET", "/api/tags", deadline=time.monotonic() + 5).get("models", [])
    return sorted({item["name"] for item in models if isinstance(item, dict) and isinstance(item.get("name"), str)
                   and NAME.fullmatch(item["name"]) and not item.get("remote_host") and not item.get("remote_model")
                   and "cloud" not in item["name"].lower() and "embed" not in item["name"].lower()
                   and item["name"] != OllamaEmbeddings.model})


def status(user) -> dict:
    from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable

    try:
        names, error = installed(), ""
    except EmbeddingUnavailable:
        names, error = [], "The local AI on this PC is not answering, so its models cannot be listed. Start Ollama and reload."
    if not error and (replaced := cache.get(REPLACED)) and replaced["now"] == settings.ALFRED_MEMORY_OLLAMA_MODEL:
        error = f"{replaced['missing']} is not on this PC, so ALFRED answers with {replaced['now']}. Models are not part of a backup. Choose another one below, or add it again."
    from apps.ml_engine.services.model_test_set import results

    scores = {name: {key: row.get(key) for key in ("passed", "total", "tested_at")} for name, row in results().items()
              if name in names and isinstance(row, dict)}  # ASSIST2-009: synthetic test-set scores, never owner data
    return {"can_manage": online_services.can_manage(user), "installed": names, "error": error, "scores": scores,
            "choices": [{"name": name, "label": label, "current": getattr(settings, name)} for name, label in CHOICES.items()]}


REPLACED = "native:model-replaced"


def replace_missing() -> str | None:
    """A restored copy names a model this PC may not have: answer with an installed one, and let Settings say so. The new name
    when it was replaced. Only after two looks, so a list read at a bad moment changes nothing."""
    names, missing = installed(), settings.ALFRED_MEMORY_OLLAMA_MODEL
    if not names or missing in names or f"{missing}:latest" in names:
        cache.delete(f"{REPLACED}:seen")
        return None
    if cache.add(f"{REPLACED}:seen", 1, 900):
        return None
    now = next(name for name in (settings.ALFRED_QUICK_OLLAMA_MODEL, "qwen3.5:4b", *names) if name in names)
    changes = {name: now for name in ("ALFRED_MEMORY_OLLAMA_MODEL", "ALFRED_QUICK_OLLAMA_MODEL", "ALFRED_TRAVEL_READING_MODEL")
               if getattr(settings, name) == missing}
    online_services.save(changes)
    for name, model in changes.items():
        setattr(settings, name, model)
    cache.set(REPLACED, {"missing": missing, "now": now}, None)
    return now


def choose(changes: dict) -> None:
    """{setting: model name}; every name must be installed now. Raises ValueError before anything is written."""
    if not isinstance(changes, dict) or not changes or set(changes) - set(CHOICES):
        raise ValueError("Choose a main or quick model.")
    use(changes)


def use(changes: dict) -> None:
    """choose() for ALFRED itself: any model setting in SHARED."""
    names = installed()
    for name, model in changes.items():
        if not isinstance(model, str) or model not in names:
            raise ValueError(f"{model!s:.100} is not installed in the local AI on this PC.")
    online_services.save(changes)
    for name, model in changes.items():
        setattr(settings, name, model)  # the reasoners read settings on each answer


def _saved_at():
    path = online_services.config_path()
    try:
        return path, path.stat().st_mtime_ns
    except OSError:
        return path, None


def refresh() -> None:
    """Take over a model the other ALFRED process saved: the app and the worker each hold their own settings. The first
    call, at start-up, only notes the file that settings were just read from."""
    now, before = _saved_at(), _seen[0]
    if now == before:
        return
    _seen[0] = now
    if before is None or before[0] != now[0] or now[1] is None:
        return
    try:
        lines = now[0].read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        _seen[0] = before  # being replaced: the next question looks again
        return
    for line in lines:
        name, _, value = line.partition("=")
        name, value = name.strip().removeprefix("export ").strip(), value.strip().strip("'\"")
        if name in SHARED and value and getattr(settings, name, None) != value:
            setattr(settings, name, value)
