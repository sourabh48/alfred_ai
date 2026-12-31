"""ALFRED AI speed plan (owner 2026-12-03, colibri used as a reference only; no colibri code).

S1 speed ledger: every local chat call records its model, num_ctx and Ollama's own timings (load, prompt, answer) plus the
share of the model on the GPU, so each later step can prove its gain. Prompts and answers are never recorded.
S2 model fit advisor: a one-time benchmark on a made-up prompt measures each installed chat model and the largest context
that keeps it fully on the GPU, then proposes a model per role. Nothing changes until the owner approves it in Settings.
"""
from __future__ import annotations

import json
import logging
import os
import re
import statistics
import threading
import time
from datetime import datetime, timezone as tz
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)
KEEP = 5000  # calls kept in the ledger
SLOWER = 0.7  # alert when the recent median speed falls below 70% of the model's own baseline
ROLES = {"quick": (40.0, True), "main": (20.0, True), "deep": (8.0, False)}  # minimum answer tokens/s, must fit the GPU
CONTEXTS = (32768, 16384, 8192, 4096)
CONTEXT_SETTING = "ALFRED_LOCAL_AI_CONTEXT_BY_MODEL"
PROMPT = ("Write three short plain sentences about keeping a household budget. "
          "This is a speed test with made-up content.")  # synthetic: never owner data
_lock = threading.Lock()
_gpu: dict[str, tuple[float, float | None]] = {}  # model -> (read at, share of the model in GPU memory)
_advisor = {"running": False}


def folder() -> Path:
    return Path(os.environ.get("ALFRED_DATA_DIR") or settings.BASE_DIR) / "artifacts" / "ai-speed"


def _ms(value) -> float | None:
    return round(value / 1e6, 1) if type(value) is int and value >= 0 else None


def _count(value) -> int | None:
    return value if type(value) is int and value >= 0 else None


def gpu_share(client, model: str, *, fresh=False) -> float | None:
    """size_vram / size from Ollama's /api/ps; read at most once a minute per model unless fresh."""
    known = _gpu.get(model)
    if known and not fresh and time.monotonic() - known[0] < 60:
        return known[1]
    share = None
    try:
        for item in client._request("GET", "/api/ps", deadline=time.monotonic() + 3, record=False).get("models", []):
            if isinstance(item, dict) and item.get("name") == model and _count(item.get("size")):
                vram = _count(item.get("size_vram"))
                share = round(min(1.0, vram / item["size"]), 3) if vram is not None else None
    except Exception:
        return known[1] if known else None
    _gpu[model] = (time.monotonic(), share)
    return share


def record(client, body: dict, result: dict, *, task: str | None = None, first_token_ms: float | None = None) -> None:
    """Append one call's timings to the ledger. Never raises: the answer matters more than its measurement."""
    try:
        eval_count = _count(result.get("eval_count"))
        model = body.get("model")
        if not eval_count or not isinstance(model, str):
            return  # warm-ups and refusals carry no answer tokens
        load, prompt_ms = _ms(result.get("load_duration")), _ms(result.get("prompt_eval_duration"))
        entry = {"at": datetime.now(tz.utc).isoformat(timespec="seconds"), "model": model,
                 "task": task or type(client).__name__, "num_ctx": (body.get("options") or {}).get("num_ctx"),
                 "load_ms": load, "prompt_tokens": _count(result.get("prompt_eval_count")), "prompt_ms": prompt_ms,
                 "eval_tokens": eval_count, "eval_ms": _ms(result.get("eval_duration")),
                 "total_ms": _ms(result.get("total_duration")),
                 # Without streaming the first answer token follows loading and reading the prompt.
                 "first_token_ms": first_token_ms if first_token_ms is not None else
                 (round((load or 0) + (prompt_ms or 0), 1) if prompt_ms is not None else None),
                 "gpu": gpu_share(client, model)}
        from .ai_lane import level
        entry["lane"] = ("chat", "alerts", "background")[level()]  # S6: chat speed beside background jobs
        _append(entry)
    except Exception:
        logger.debug("AI speed ledger entry skipped", exc_info=True)


def _append(entry: dict) -> None:
    from alfred_private_storage import private_directory
    with _lock:
        private_directory(folder())
        path = folder() / "calls.jsonl"
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")
        if path.stat().st_size > KEEP * 600:  # about twice the kept calls: trim to the newest
            lines = path.read_text(encoding="utf-8").splitlines()[-KEEP:]
            temporary = path.with_suffix(".tmp")
            temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
            temporary.replace(path)


def calls() -> list[dict]:
    try:
        lines = (folder() / "calls.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    found = []
    for line in lines[-KEEP:]:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and isinstance(item.get("model"), str):
            found.append(item)
    return found


def speed(item: dict) -> float | None:
    tokens, ms = item.get("eval_tokens"), item.get("eval_ms")
    return round(tokens * 1000 / ms, 1) if isinstance(tokens, int) and isinstance(ms, (int, float)) and ms > 0 else None


def _median(values) -> float | None:
    values = [value for value in values if isinstance(value, (int, float))]
    return round(statistics.median(values), 1) if values else None


def summary() -> dict:
    """Per-model speed, the slowest tasks, a weekly trend and models running over 30% slower than their own baseline."""
    entries = calls()
    models, alerts = {}, []
    for model in sorted({item["model"] for item in entries}):
        own = [item for item in entries if item["model"] == model]
        models[model] = {"calls": len(own), "tokens_per_second": _median(speed(item) for item in own),
                         "first_token_ms": _median(item.get("first_token_ms") for item in own),
                         "prompt_tokens": _median(item.get("prompt_tokens") for item in own),
                         "num_ctx": own[-1].get("num_ctx"), "gpu": own[-1].get("gpu")}
        recent, earlier = own[-20:], own[:-20]
        now, then = _median(speed(item) for item in recent), _median(speed(item) for item in earlier)
        if len(recent) >= 5 and len(earlier) >= 5 and now and then and now < SLOWER * then:
            alerts.append({"model": model, "tokens_per_second": now, "baseline": then})
    tasks = {}
    for item in entries:
        tasks.setdefault(item.get("task") or "?", []).append(item.get("total_ms"))
    slowest = sorted(({"task": task, "calls": len(values), "total_ms": _median(values)} for task, values in tasks.items()
                      if _median(values) is not None), key=lambda row: -row["total_ms"])[:5]
    weeks = {}
    for item in entries:
        try:
            year, week, _ = datetime.fromisoformat(item["at"]).isocalendar()
        except (KeyError, TypeError, ValueError):
            continue
        weeks.setdefault((f"{year}-W{week:02d}", item["model"]), []).append(speed(item))
    trend = [{"week": week, "model": model, "tokens_per_second": _median(values)}
             for (week, model), values in sorted(weeks.items())][-24:]
    return {"models": models, "slowest_tasks": slowest, "trend": trend, "alerts": alerts, "advisor": advice()}


def usual_start_hour() -> int | None:
    """The local hour the owner most often first asks something each day (S7), from at least 5 days of the ledger."""
    from django.utils import timezone
    firsts = {}
    for item in calls():
        try:
            moment = timezone.localtime(datetime.fromisoformat(item["at"]))
        except (KeyError, TypeError, ValueError):
            continue
        if item.get("lane") == "chat" and not str(item.get("task", "")).startswith("benchmark"):  # the owner's asks, not jobs
            firsts.setdefault(moment.date(), moment.hour)
    if len(firsts) < 5:
        return None
    hours = list(firsts.values())
    return max(sorted(set(hours)), key=hours.count)


# S2 model fit advisor -------------------------------------------------------------------------------------------------

def _size(text) -> float:
    """'9.7B' -> 9.7 (billions of parameters), a rough quality proxy; unknown sizes rank last."""
    found = re.fullmatch(r"\s*([\d.]+)\s*([BM])\s*", str(text or ""), re.I)
    if not found:
        return 0.0
    return float(found[1]) / (1000 if found[2].upper() == "M" else 1)


def benchmark(client, model: str, num_ctx: int, deadline: float) -> dict:
    """One synthetic answer at this context size; Ollama reloads the model when num_ctx changes."""
    body = {"model": model, "stream": False, "think": False, "keep_alive": "5m",
            "options": {"num_predict": 96, "num_ctx": num_ctx, "temperature": 0},
            "messages": [{"role": "user", "content": PROMPT}]}
    result = client._request("POST", "/api/chat", body, deadline=deadline, record=False)
    record(client, body, result, task="benchmark")
    return {"num_ctx": num_ctx, "tokens_per_second": speed({"eval_tokens": _count(result.get("eval_count")),
                                                            "eval_ms": _ms(result.get("eval_duration"))}),
            "load_ms": _ms(result.get("load_duration")), "gpu": gpu_share(client, model, fresh=True)}


def fit(client, model: str, window: int | None, deadline: float) -> dict:
    """The largest context that keeps the whole model on the GPU, trying from the largest down."""
    tried = []
    for num_ctx in [size for size in CONTEXTS if not window or size <= window] or [min(CONTEXTS)]:
        result = benchmark(client, model, num_ctx, deadline)
        tried.append(result)
        if result["gpu"] is not None and result["gpu"] >= 0.999:
            return {**result, "fits_gpu": True, "tried": len(tried)}
    return {**tried[-1], "fits_gpu": False, "tried": len(tried)}


def _choose(rows: list[dict]) -> dict:
    proposals = {}
    for role, (minimum, gpu) in ROLES.items():
        able = [row for row in rows if (row.get("tokens_per_second") or 0) >= minimum and (row["fits_gpu"] or not gpu)]
        if able:  # quick: the fastest; main and deep: the largest (a quality proxy) that is fast enough
            best = max(able, key=(lambda row: row["tokens_per_second"]) if role == "quick" else (lambda row: (row["size_b"], row["tokens_per_second"])))
            proposals[role] = {"model": best["model"], "num_ctx": best["num_ctx"], "tokens_per_second": best["tokens_per_second"]}
    return proposals


def _flags(rows: list[dict]) -> list[str]:
    by_model = {row["model"]: row for row in rows}
    main, quick = by_model.get(settings.ALFRED_MEMORY_OLLAMA_MODEL), by_model.get(settings.ALFRED_QUICK_OLLAMA_MODEL)
    flags = []
    if main and quick and quick is not main and (quick.get("tokens_per_second") or 0) < (main.get("tokens_per_second") or 0):
        flags.append(f"The quick model {quick['model']} answers slower than the main model {main['model']} "
                     f"({quick['tokens_per_second']} against {main['tokens_per_second']} tokens a second).")
    for row in (main, quick):
        if row and not row["fits_gpu"]:
            flags.append(f"{row['model']} does not fit fully on the graphics card even at {row['num_ctx']} tokens of context, "
                         "so part of it runs on the processor and answers slowly.")
    cap = int(settings.ALFRED_LOCAL_AI_MAX_CONTEXT_TOKENS)
    for row in (main, quick):
        if row and row["fits_gpu"] and row["num_ctx"] < cap and row["model"] not in approved_contexts():
            flags.append(f"{row['model']} fits the graphics card at {row['num_ctx']} tokens of context; "
                         f"ALFRED now asks for up to {cap}.")
    return list(dict.fromkeys(flags))


def advise() -> dict:
    """Benchmark every installed chat model (minutes: each context size reloads the model) and save the proposals."""
    from alfred_ai.services.local_models import installed
    from .local_ai_limits import learn_window, _windows
    from .local_embeddings import OllamaEmbeddings
    client, rows = OllamaEmbeddings(), []
    tags = {item.get("name"): item for item in client._request("GET", "/api/tags", deadline=time.monotonic() + 10, record=False).get("models", [])
            if isinstance(item, dict)}
    for model in installed():
        client.model = model
        deadline = time.monotonic() + 600
        try:
            learn_window(client, (tags.get(model) or {}).get("digest"), deadline=deadline)
            result = fit(client, model, _windows.get(model, (None, None))[1], deadline)
        except Exception as exc:
            logger.info("Speed test skipped %s: %s", model, type(exc).__name__)
            continue
        rows.append({"model": model, "size_b": _size(((tags.get(model) or {}).get("details") or {}).get("parameter_size")), **result})
    report = {"at": datetime.now(tz.utc).isoformat(timespec="seconds"), "models": rows,
              "proposals": _choose(rows), "flags": _flags(rows)}
    from alfred_private_storage import private_directory
    private_directory(folder())
    temporary = folder() / "advisor.json.tmp"
    temporary.write_text(json.dumps(report), encoding="utf-8")
    temporary.replace(folder() / "advisor.json")
    return report


def advice() -> dict:
    try:
        report = json.loads((folder() / "advisor.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        report = {}
    report = report if isinstance(report, dict) else {}
    return {**report, "running": _advisor["running"]}


def start_advisor() -> bool:
    """Run the advisor in the background; False when one is already running."""
    with _lock:
        if _advisor["running"]:
            return False
        _advisor["running"] = True

    def run():
        from .ai_lane import BACKGROUND, marked
        try:
            with marked(BACKGROUND):  # a chat goes first
                advise()
        except Exception:
            logger.warning("AI speed test failed", exc_info=True)
        finally:
            _advisor["running"] = False
    threading.Thread(target=run, name="alfred-ai-speed-test", daemon=True).start()
    return True


def approved_contexts() -> dict[str, int]:
    """{model: num_ctx} the owner approved (S3), saved as 'model=tokens,...' in config/local.env."""
    found = {}
    for part in str(getattr(settings, CONTEXT_SETTING, "") or "").split(","):
        model, _, tokens = part.strip().rpartition("=")
        if re.fullmatch(r"[\w.:-]{1,100}", model) and tokens.isdigit() and 2048 <= int(tokens) <= 1_048_576:
            found[model] = int(tokens)
    return found


def approve(role: str) -> None:
    """Apply one proposal the owner approved: the role's model (quick or main) and that model's context size."""
    from alfred_ai.services import online_services
    from alfred_ai.services.local_models import choose
    proposal = (advice().get("proposals") or {}).get(role)
    if role not in ("quick", "main") or not isinstance(proposal, dict):
        raise ValueError("There is no suggestion to apply for that role.")
    model, num_ctx = proposal.get("model"), proposal.get("num_ctx")
    if not isinstance(num_ctx, int) or num_ctx not in CONTEXTS:
        raise ValueError("That suggestion is not valid. Run the speed test again.")
    choose({"ALFRED_MEMORY_OLLAMA_MODEL" if role == "main" else "ALFRED_QUICK_OLLAMA_MODEL": model})
    contexts = approved_contexts() | {model: num_ctx}
    value = ",".join(f"{name}={tokens}" for name, tokens in sorted(contexts.items()))
    online_services.save({CONTEXT_SETTING: value})
    setattr(settings, CONTEXT_SETTING, value)


def status(user) -> dict:
    from alfred_ai.services import online_services
    return {"can_manage": online_services.can_manage(user), **summary(), "contexts": approved_contexts(),
            "context_cap": int(settings.ALFRED_LOCAL_AI_MAX_CONTEXT_TOKENS), "usual_start_hour": usual_start_hour()}
