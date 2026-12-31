"""Keep the local model running: when nothing answers on this PC, ALFRED starts its own model engine (owner 2026-11-20).

The engine is the official standalone Ollama engine kept with ALFRED (owner 2026-12-03: no separate Ollama app). It
listens on this PC only and reads the models already downloaded."""
from datetime import datetime
import json
import logging
import os
import socket
import subprocess
import time
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)


def answering(timeout=2):
    try:
        with socket.create_connection((settings.ALFRED_OLLAMA_HOST, settings.ALFRED_OLLAMA_PORT), timeout=timeout):
            return True
    except OSError:
        return False


def _speaks():
    """The open port belongs to a model engine that answers, not to a hung one or to another program."""
    from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable, OllamaEmbeddings
    try:
        return "version" in OllamaEmbeddings()._send("GET", "/api/version", deadline=time.monotonic() + 10)
    except EmbeddingUnavailable:
        return False


def ensure_running():
    """'running', 'not_answering', 'started', 'not_installed' or 'remote'; a LAN Ollama is someone else's to start."""
    if settings.ALFRED_OLLAMA_HOST not in ("127.0.0.1", "localhost", "::1"):
        return "remote"
    if answering():
        return "running" if _speaks() else "not_answering"  # never stopped or started here: it may be busy, or not ours
    engine = Path(settings.ALFRED_OLLAMA_ENGINE)
    if os.name != "nt" or not engine.is_file():
        return "not_installed"
    env = {**os.environ, "OLLAMA_HOST": f"127.0.0.1:{settings.ALFRED_OLLAMA_PORT}", "OLLAMA_MODELS": settings.ALFRED_OLLAMA_MODELS,
           "OLLAMA_NO_CLOUD": "1"}  # the model stays on this PC: no ollama.com cloud models
    from alfred_native import fresh_log
    with open(fresh_log(engine.parent / "engine.log"), "ab") as log:  # the engine's own messages, for diagnosing a failed start
        subprocess.Popen([str(engine), "serve"], env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, close_fds=True,
                         creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    return "started"


TRAINING_STALE = 12 * 3600  # a crash or restart mid-run leaves "training" behind; a nightly run takes far less


def _training_status():
    try:
        return json.loads((Path(settings.ALFRED_MEMORY_DIR).parent / "brain-training" / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _busy(last, states=("training", "scoring")):
    """The status file says a run is in progress, and its process is still alive. A status with no process ID (written by
    an older trainer) is believed for TRAINING_STALE."""
    from alfred_native import parent_is_running
    try:
        at = datetime.fromisoformat(last["at"]).timestamp()
    except (KeyError, TypeError, ValueError):
        return False
    alive = not isinstance(last.get("pid"), int) or parent_is_running(last["pid"])
    return last.get("state") in states and time.time() - at < TRAINING_STALE and alive


def training_outcome():
    """("running" | "ready" | "failed" | None, when a finished run ended) for Home. A run whose process is gone failed."""
    last = _training_status()
    if _busy(last):
        return "running", None
    if last.get("state") != "ready":
        return ("failed" if last.get("state") else None), None
    try:
        return "ready", datetime.fromisoformat(last["at"]).timestamp()
    except (KeyError, TypeError, ValueError):
        return "ready", None


def clear_stopped_examples():
    """A run that was stopped never deletes its plain-text examples; the vault keeps the encrypted copy."""
    if _busy(_training_status()):
        return
    for name in ("chats.jsonl", "held_back.json"):
        path = Path(settings.ALFRED_MEMORY_DIR).parent / "brain-training" / name
        try:
            if time.time() - path.stat().st_mtime > 3600:  # a run that is just starting has not reported yet
                path.unlink()
        except OSError:  # not there, or still open: the next check tries again
            continue


def brain_training_running():
    return _busy(_training_status(), ("training",))


def free_card_for_training():
    """Nightly training owns the card: the always-warm chat model beside it filled the 12 GB card (11.7 GB, 2026-12-10).
    A chat during training still loads the model; the next keeper run unloads it again."""
    from apps.ml_engine.services.local_embeddings import OllamaEmbeddings
    client, deadline = OllamaEmbeddings(), time.monotonic() + 90
    loaded = sorted(_loaded(client, deadline))
    for model in loaded:
        _unload(client, model, deadline)
    return "freed" if loaded else "free"


def _content_mark(chats):
    """What the examples teach. The count alone stays the same once the store is full and old ones make room for new.
    System prompts are left out: they carry today's date."""
    import hashlib
    return hashlib.sha256(json.dumps([[turn for turn in chat["messages"] if turn["role"] != "system"]
                                      for chat in chats]).encode()).hexdigest()


def start_brain_finetune():
    """Export the owner's brain examples and start scripts/brain_finetune.py at low priority in its own Python."""
    import json
    from django.contrib.auth import get_user_model
    from apps.ml_engine.services.brain import held_back, training_chats
    from apps.ml_engine.services.local_ai_limits import ollama_address
    from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
    from apps.mobility.services.travel.understanding import SCHEMA
    from apps.ml_engine.services.memory_key import private_directory
    name, python, base = settings.ALFRED_BRAIN_FINETUNE_USER, settings.ALFRED_BRAIN_FINETUNE_PYTHON, Path(settings.ALFRED_BRAIN_BASE_MODEL_DIR)
    if not name or not python:
        return "off"
    if not Path(python).is_file():
        return "python_missing"
    if not (base / "config.json").is_file():
        return "base_model_missing"
    converter = Path(settings.ALFRED_BRAIN_CONVERTER)
    if not settings.ALFRED_BRAIN_CONVERTER or not converter.is_file():
        return "converter_missing"
    trainer = Path(getattr(settings, "ASSET_DIR", settings.BASE_DIR)) / "scripts" / "brain_finetune.py"
    if not trainer.is_file():
        return "trainer_missing"
    user = get_user_model().objects.filter(username=name).first()
    if user is None:
        return "no_such_user"
    try:
        ollama_address()  # examples and the model go to this address: only this PC or a private LAN one
    except EmbeddingUnavailable:
        return "ollama_address_refused"
    chats = training_chats(user)
    work = Path(settings.ALFRED_MEMORY_DIR).parent / "brain-training"
    private_directory(work.absolute())
    status = work / "status.json"
    try:
        last = json.loads(status.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        last = {}
    if len(chats) < settings.ALFRED_BRAIN_FINETUNE_MIN_EXAMPLES:
        return "too_few_examples"
    trained_on, mark = work / "trained-on.txt", _content_mark(chats)
    try:
        same = trained_on.read_text(encoding="utf-8") == mark
    except OSError:
        same = False
    if _busy(last) or (last.get("state") == "ready" and same):
        return "nothing_new"
    exported = work / "chats.jsonl"  # deleted by the script when it ends; the vault keeps the encrypted copy
    exported.write_text("".join(json.dumps(chat, ensure_ascii=False) + "\n" for chat in chats), encoding="utf-8")
    scoring = work / "held_back.json"  # deleted with the examples; the new model must match the current one on these
    scoring.write_text(json.dumps({"current_model": settings.ALFRED_TRAVEL_READING_MODEL, "format": SCHEMA,
                                   "items": held_back(user)}, ensure_ascii=False), encoding="utf-8")
    ollama = Path(settings.ALFRED_OLLAMA_ENGINE)  # ALFRED's own engine, never the separate Ollama app
    flags = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.BELOW_NORMAL_PRIORITY_CLASS
             if os.name == "nt" else 0)
    subprocess.Popen([python, str(trainer), "--chats", str(exported),
                      "--base", str(base), "--out", str(work.parent / "brain-model"), "--status", str(status),
                      "--ollama", str(ollama) if ollama.is_file() else "ollama", "--converter", str(converter),
                      "--held-back", str(scoring), "--vram-fraction", str(settings.ALFRED_BRAIN_VRAM_FRACTION), "--ollama-url", f"http://{settings.ALFRED_OLLAMA_HOST}:{settings.ALFRED_OLLAMA_PORT}"]
                     + (["--replay", settings.ALFRED_BRAIN_REPLAY, "--replay-count", str(settings.ALFRED_BRAIN_REPLAY_COUNT)]
                        if settings.ALFRED_BRAIN_REPLAY and Path(settings.ALFRED_BRAIN_REPLAY).is_file() else []),
                     cwd=work, creationflags=flags, close_fds=True,
                     env={**os.environ, "OLLAMA_HOST": f"{settings.ALFRED_OLLAMA_HOST}:{settings.ALFRED_OLLAMA_PORT}"})  # `ollama create` talks to this engine
    trained_on.write_text(mark, encoding="utf-8")  # counts only once this run is "ready"
    return "started"


def _capabilities(model):
    from apps.ml_engine.services.local_embeddings import OllamaEmbeddings
    shown = OllamaEmbeddings()._request("POST", "/api/show", {"model": model}, deadline=time.monotonic() + 10)
    return set(shown.get("capabilities") or [])


MAIN_COPY = "alfred-main"  # the promoted copy: the next night's import replaces alfred-brain, never the model in use
CHAT_MARGIN = 3  # more right answers out of the 100: one or two can be luck on questions that are the same every night
TRIP_MARGIN, TRIP_MESSAGES = 0.05, 20  # a better share of the held-back trip messages, and the fewest that can show it


def promote_brain():
    """After a nightly run, the new alfred-brain becomes the model in use only when it does better overall: no fewer of
    ALFRED's 100 synthetic scorecard questions, no worse at the held-back trip messages, clearly better at one of them (the
    margins above), and it keeps everything that model can do (photos, tools, thinking) (owner 2026-12-13: switch only if it
    works better; 2026-12-17: a tie no longer swaps the model; 2026-12-18: one model for chat, trips and photos).
    Each nightly model is judged once: the result is written down even when the switch itself fails.
    It is copied to alfred-main first, so tonight's training never changes the model that answers."""
    from alfred_ai.services import local_models
    from apps.ml_engine.services import model_test_set
    from apps.ml_engine.services.hybrid_intelligence import OllamaReasoner
    last = _training_status()
    if last.get("state") != "ready" or last.get("promotion") or not last.get("model"):
        return "nothing_new"
    new = last["model"] if ":" in last["model"] else last["model"] + ":latest"
    current = settings.ALFRED_MEMORY_OLLAMA_MODEL
    current = current if ":" in current else current + ":latest"  # the name Ollama lists
    names = local_models.installed()
    if new not in names or current not in names:
        return "not_installed"
    scores = {}
    for model in (current, new):
        reasoner = OllamaReasoner()
        reasoner.model = model
        scores[model] = model_test_set.run(reasoner, phone=True)
        model_test_set.save(scores[model])  # shown in Settings beside the model picker
    trips = last.get("scores") or {}  # held-back trip messages, scored against the configured reader
    if _base(trips.get("current_model")) == _base(current):  # one model runs chat and trips: it must not read trips worse
        trips_ok = trips["new"] >= trips["current"] and trips["new_failed"] <= trips["current_failed"]
        trips_better = (trips_ok and trips.get("held_back", 0) >= TRIP_MESSAGES
                        and round(trips["new"] - trips["current"], 4) >= TRIP_MARGIN)
    else:
        trips_ok, trips_better = True, False
    better = (scores[new]["total"] == scores[current]["total"] and scores[new]["passed"] >= scores[current]["passed"]
              and trips_ok and (scores[new]["passed"] >= scores[current]["passed"] + CHAT_MARGIN or trips_better)
              and _capabilities(current) <= _capabilities(new))  # a text-only model never replaces one that reads photos
    failed = None
    if better:
        try:
            _put_in_use(new, current)
        except Exception as exc:  # judged again, the same model would only repeat both tests every half hour
            better, failed = False, type(exc).__name__
            logger.warning("The better nightly model could not be put in use: %s", failed)
    last["promotion"] = {"current": current, "current_passed": scores[current]["passed"], "new_passed": scores[new]["passed"],
                         "total": scores[new]["total"], "promoted": better, **({"failed": failed} if failed else {})}
    (Path(settings.ALFRED_MEMORY_DIR).parent / "brain-training" / "status.json").write_text(json.dumps(last, indent=1), encoding="utf-8")
    return "promoted" if better else "kept"


def _put_in_use(new, current):
    from alfred_ai.services import local_models
    engine = Path(settings.ALFRED_OLLAMA_ENGINE)
    copied = subprocess.run([str(engine) if engine.is_file() else "ollama", "cp", new, MAIN_COPY], capture_output=True, timeout=600,
                            env={**os.environ, "OLLAMA_HOST": f"{settings.ALFRED_OLLAMA_HOST}:{settings.ALFRED_OLLAMA_PORT}"},
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))  # no console flashing up on the desktop
    if copied.returncode:
        raise RuntimeError("The model was not copied.")
    if _base(current) != MAIN_COPY:  # else the copy already is the model in use, under the same name
        # One model for everything (owner 2026-12-18) stays one model.
        local_models.use({job: MAIN_COPY + ":latest" for job in (
            "ALFRED_MEMORY_OLLAMA_MODEL", "ALFRED_QUICK_OLLAMA_MODEL", "ALFRED_TRAVEL_READING_MODEL", "ALFRED_VISION_OLLAMA_MODEL")
            if _base(getattr(settings, job)) == _base(current)})


WARM_FOR = "60m"  # refreshed every two minutes while ALFRED runs, so the model stays loaded


def warm_reading_model():
    """Keep the Travel models loaded: a cold load took about 20 s on the owner PC, a warm reading about 3 s. The configured
    model answers trip questions; a fine-tuned reader that tested better (understanding.reading_model) is kept loaded too.
    Chat comes first: a reader that is not the chat model is unloaded while the chat model is loaded, and is loaded again
    only by a trip question (2026-12-04 owner PC: qwen3.5:9b ran at 17 tokens/s beside alfred-brain, 47 alone)."""
    if not settings.ALFRED_TRAVEL_LOCAL_READING:
        return "off"
    from apps.ml_engine.services.local_embeddings import OllamaEmbeddings
    client, deadline = OllamaEmbeddings(), time.monotonic() + 90
    installed = _installed(client, deadline)
    models = _readers(installed)
    loaded = _loaded(client, deadline) if models else set()
    chat = _base(settings.ALFRED_MEMORY_OLLAMA_MODEL)
    for model in models:
        if _base(model) != chat and chat in loaded:
            if _base(model) in loaded:
                _unload(client, model, deadline)
        elif _base(model) in loaded or (not loaded and _base(model) == chat):  # only the chat model goes on an idle card
            _load(client, model, WARM_FOR, deadline, installed.get(model) or installed.get(f"{model}:latest"))
    return "warm" if models else "not_installed"


def _base(name):
    return (name or "").removesuffix(":latest")


def _readers(installed):
    """The installed Travel readers: the configured model, then a fine-tuned one that tested better."""
    from apps.mobility.services.travel.understanding import reading_model
    return [model for model in dict.fromkeys((settings.ALFRED_TRAVEL_READING_MODEL, reading_model()))
            if model in installed or f"{model}:latest" in installed]


def _loaded(client, deadline) -> set:
    return {_base(item.get("name")) for item in client._request("GET", "/api/ps", deadline=deadline).get("models", [])}


def _unload(client, model, deadline):
    # An empty prompt with keep_alive 0 only unloads; Ollama does not load it first.
    client._request("POST", "/api/generate", {"model": model, "keep_alive": 0, "stream": False}, deadline=deadline)


def _installed(client, deadline) -> dict:
    """{installed model name: digest}."""
    return {item.get("name"): item.get("digest") for item in client._request("GET", "/api/tags", deadline=deadline).get("models", [])}


def _load(client, model, keep_alive, deadline, digest=None):
    """Load with the num_ctx every real call uses. Ollama reloads a running model whose options differ: an option-less
    warm made every chat and every warm reload qwen3.5:9b, 15-25 s each (owner PC, 2026-12-04)."""
    from types import SimpleNamespace
    from apps.ml_engine.services.local_ai_limits import _windows, context_tokens, learn_window
    target = SimpleNamespace(model=model, _request=client._request)
    if digest:
        learn_window(target, digest, deadline=deadline)  # this worker process learns the window the web process uses
        if model not in _windows:
            return  # window unread (a busy engine after a restart): a guessed num_ctx would be reloaded by the next chat
    client._request("POST", "/api/generate", {"model": model, "keep_alive": keep_alive, "stream": False,
                                              "options": {"num_ctx": context_tokens(target)}}, deadline=deadline)


WOKE_GAP = 600  # seconds between keeper runs that mean the PC slept
WINDOW = (-5, 15)  # minutes around the owner's usual start when the chat model is kept loaded


def warm_chat_model():
    """Load the main chat model with Ollama's usual 5-minute idle unload (owner decision 2026-11-05), so the next
    question does not wait for a cold load. A load call carries no prompt."""
    from apps.ml_engine.services.local_embeddings import KEEP_ALIVE, OllamaEmbeddings
    client, deadline, model = OllamaEmbeddings(), time.monotonic() + 90, settings.ALFRED_MEMORY_OLLAMA_MODEL
    installed = _installed(client, deadline)
    readers = [reader for reader in _readers(installed) if _base(reader) != _base(model)]
    loaded = _loaded(client, deadline) if readers else set()
    for reader in readers:  # chat comes first: the two together did not fit the 12 GB card at full speed
        if _base(reader) in loaded:
            _unload(client, reader, deadline)
    _load(client, model, KEEP_ALIVE, deadline, installed.get(model) or installed.get(f"{model}:latest"))


def smart_warm(now=None):
    """AI speed S7: warm the chat model after the PC wakes and around the hour the owner usually starts (learned from
    the speed ledger). Returns why it warmed, or None."""
    from django.core.cache import cache
    from django.utils import timezone
    from apps.ml_engine.services.ai_speed import usual_start_hour
    now = now or timezone.localtime()
    last = cache.get("ollama-keeper:last-run")
    cache.set("ollama-keeper:last-run", now.timestamp(), timeout=7 * 86400)
    reason = None
    if isinstance(last, (int, float)) and now.timestamp() - last > WOKE_GAP:
        reason = "woke"
    hour = usual_start_hour()
    if reason is None and hour is not None:
        minutes = (now.hour - hour) * 60 + now.minute
        minutes = minutes - 1440 if minutes > 720 else minutes + 1440 if minutes < -720 else minutes
        if WINDOW[0] <= minutes <= WINDOW[1]:
            reason = "usual_start"
    if reason:
        warm_chat_model()
    return reason
