"""Command Centre HUD (owner brief 2026-12-18): PC meters and an activity log, read-only.

Meters come from Windows itself (no extra package) and ALFRED's own AI engine; a figure that cannot be read is None,
which the page shows as Unknown, never as zero. The activity log lists what already happened: background jobs, imports
and the assistant's reviews. Nothing here starts, stops or changes anything.
"""
import ctypes
import logging
import shutil
import statistics
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.utils import timezone

_cpu_last = None  # (idle, kernel, user) ticks from the previous reading; CPU use is the change between two readings


class _Memory(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
        (name, ctypes.c_ulonglong) for name in ("total", "free", "page_total", "page_free", "virtual_total", "virtual_free", "extended")]


def _cpu_times():
    idle, kernel, user = ctypes.c_ulonglong(), ctypes.c_ulonglong(), ctypes.c_ulonglong()
    if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        return None
    return idle.value, kernel.value, user.value


def cpu_percent(before, after):
    """Share of CPU time that was busy between two GetSystemTimes readings (kernel time includes idle time)."""
    total = (after[1] - before[1]) + (after[2] - before[2])
    return round(100 * (total - (after[0] - before[0])) / total) if total > 0 else None


def _cpu():
    global _cpu_last
    if sys.platform != "win32":
        return None
    before = _cpu_last or _cpu_times()
    if before and not _cpu_last:
        time.sleep(0.25)  # first reading in this process: a short second sample instead of a dash until the next poll
    after = _cpu_times()
    _cpu_last = after
    return cpu_percent(before, after) if before and after else None


def _memory():
    if sys.platform != "win32":
        return None, None
    status = _Memory()
    status.length = ctypes.sizeof(_Memory)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None, None
    return int(status.load), round(status.total / 2**30, 1)


def _engine():
    """Is the local AI engine answering, and how much of the GPU its loaded models hold (Ollama /api/ps)."""
    from apps.ml_engine.services.hybrid_intelligence import OllamaReasoner
    try:
        models = OllamaReasoner()._request("GET", "/api/ps", deadline=time.monotonic() + 2, record=False).get("models", [])
    except Exception:
        return False, None, []
    models = [item for item in models if isinstance(item, dict)]
    vram = sum(item.get("size_vram") or 0 for item in models if type(item.get("size_vram") or 0) is int)
    return True, round(vram / 2**30, 1), [str(item["name"]).removesuffix(":latest") for item in models if item.get("name")]


def meters():
    from . import gpu_meter
    memory, memory_total = _memory()
    try:
        disk = shutil.disk_usage(Path(str(connection.settings_dict["NAME"])).resolve().parent)
        disk_percent, disk_free = round(100 * disk.used / disk.total), round(disk.free / 2**30)
    except OSError:
        disk_percent = disk_free = None
    online, model_gb, loaded = _engine()
    gpu = gpu_meter.read()
    return {"cpu": _cpu(), "memory": memory, "memory_total_gb": memory_total, "disk": disk_percent, "disk_free_gb": disk_free,
            "engine": online, "gpu_gb": model_gb if online else None, "loaded": loaded,
            "model": settings.ALFRED_MEMORY_OLLAMA_MODEL.removesuffix(":latest"),
            "gpu": gpu["use"], "vram_used_gb": gpu["used_gb"], "vram_total_gb": gpu["total_gb"]}


def ai_health():
    """How fast the main model has answered lately, and how many background jobs ran on time. None means not measured."""
    from apps.ml_engine.services import ai_speed
    from alfred_ai.views import automation_rows
    model = settings.ALFRED_MEMORY_OLLAMA_MODEL
    recent = [item for item in ai_speed.calls() if item["model"].removesuffix(":latest") == model.removesuffix(":latest")][-20:]
    middle = lambda values: statistics.median(found) if (found := [value for value in values if isinstance(value, (int, float))]) else None
    first, speed = middle(item.get("first_token_ms") for item in recent), middle(ai_speed.speed(item) for item in recent)
    states = [row["state"] for row in automation_rows()]
    return {"first_answer_s": round(first / 1000, 1) if first is not None else None, "words_speed": round(speed, 1) if speed is not None else None,
            "answers": len(recent), "jobs_ok": sum(state in ("active", "running") for state in states), "jobs": len(states),
            "jobs_missed": states.count("missed"), "jobs_never": states.count("never")}


def recent_chats(user, limit=3):
    """The newest saved conversations' titles, or None when history is off or cannot be read."""
    from apps.ml_engine.api.memory import memory_store
    from apps.ml_engine.services.conversation_history import ConversationHistory
    try:
        history = ConversationHistory(memory_store())
        policy = history.policy(user)
        if not policy["available"] or not policy["enabled"]:
            return None
        return [{"id": row["id"], "title": row["title"], "at": row["updated_at"]} for row in history.list(user)[:limit]]
    except Exception:  # the private vault is unavailable: Home still works and says so
        logging.getLogger(__name__).warning("Recent conversations could not be read for Home")
        return None


REVIEW_WORDS = {"bot_proposal_pending": "is ready for you", "bot_proposal_confirmed": "confirmed by you", "bot_proposal_dismissed": "dismissed by you",
                "bot_proposal_superseded": "replaced by a newer one"}


def activity(user, limit=10):
    """Newest first: jobs, imports, new transactions, loan and trip changes, reviews and failures. It names what happened
    and when, never an amount, a shop, a lender, a place or a file name, because Home is often open in front of others."""
    from django.db.models import Count, Max
    from django.db.models.functions import TruncDate
    from apps.expenses.models import Expense, StatementUpload
    from apps.investments.models import InvestmentImportDocument
    from apps.loans.models import Loan, LoanImportDocument
    from apps.ml_engine.services import task_bots
    from apps.mobility.models import TravelPlan
    from apps.reports.models import OperationalLog
    from alfred_ai.views import AUTOMATIONS

    zone, now, rows = timezone.get_current_timezone(), timezone.now(), []
    add = lambda at, kind, text, url: rows.append(dict(at=at, kind=kind, text=text, url=url))
    for key, label, _text, _hours in AUTOMATIONS:
        if cache.get(f"native:daily:{key}:running"):
            add(now, "job", f"{label} is running now", "/automations/")
        elif success := cache.get(f"native:daily:{key}:success"):
            add(datetime.fromtimestamp(success, tz=zone), "job", f"{label} finished", "/automations/")
    reads = {"parsed": "read", "needs_review": "read, waiting for your check", "failed": "could not be read", "pending": "waiting to be read"}
    for model, field, what, url in ((StatementUpload, "uploaded_at", "Bank statement", "/expenses/#expenseStatements"),
                                    (LoanImportDocument, "created_at", "Loan document", "/loans/"),
                                    (InvestmentImportDocument, "created_at", "Investment statement", "/investments/")):
        for item in model.objects.filter(user=user).order_by(f"-{field}")[:limit]:
            add(getattr(item, field), "import", f"{what} {reads.get(item.parser_status, item.parser_status)}", url)
    days = (Expense.objects.filter(user=user).annotate(day=TruncDate("timestamp")).values("day")
            .annotate(count=Count("id"), last=Max("timestamp")).order_by("-day")[:limit])
    for day in days:
        add(day["last"], "money", f"{day['count']} transaction{'' if day['count'] == 1 else 's'} added", "/expenses/")
    for model, what, url in ((Loan, "Loan", "/loans/"), (TravelPlan, "Trip plan", "/mobility/")):
        for item in model.objects.filter(user=user).order_by("-updated_at")[:3]:
            new = item.updated_at - item.created_at < timedelta(seconds=2)
            add(item.updated_at, "money" if model is Loan else "travel", f"{what} {'added' if new else 'updated'}", url)
    for record in task_bots._records(user).exclude(event_type=task_bots.SCHEDULE_ATTEMPT).order_by("-created_at")[:limit]:
        bot = task_bots.BOTS.get((record.payload or {}).get("bot"), ("Review",))[0]
        add(record.created_at, "review", f"{bot} {REVIEW_WORDS.get(record.event_type, 'updated')}", "/automations/#taskBots")
    for record in OperationalLog.objects.filter(user=user, severity="error").exclude(module="assistant").order_by("-created_at")[:3]:
        add(record.created_at, "problem", f"Something failed in {record.module.replace('_', ' ')}", "/settings/diagnostics/")
    rows.sort(key=lambda row: row["at"], reverse=True)
    return [dict(row, at=row["at"].isoformat()) for row in rows[:limit]]
