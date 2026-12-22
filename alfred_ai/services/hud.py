"""Command Centre HUD (owner brief 2026-12-18): PC meters and an activity log, read-only.

Meters come from Windows itself (no extra package) and ALFRED's own AI engine; a figure that cannot be read is None,
which the page shows as a dash, never as zero. The activity log lists what already happened: background jobs, imports
and the assistant's reviews. Nothing here starts, stops or changes anything.
"""
import ctypes
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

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
        return False, None
    vram = sum(item.get("size_vram") or 0 for item in models if isinstance(item, dict) and type(item.get("size_vram") or 0) is int)
    return True, round(vram / 2**30, 1)


def meters():
    memory, memory_total = _memory()
    try:
        disk = shutil.disk_usage(Path(str(connection.settings_dict["NAME"])).resolve().parent)
        disk_percent, disk_free = round(100 * disk.used / disk.total), round(disk.free / 2**30)
    except OSError:
        disk_percent = disk_free = None
    online, gpu = _engine()
    return {"cpu": _cpu(), "memory": memory, "memory_total_gb": memory_total, "disk": disk_percent, "disk_free_gb": disk_free,
            "engine": online, "gpu_gb": gpu if online else None}


def activity(user, limit=8):
    """Newest first: background jobs that finished or are running, files read, and the assistant's reviews."""
    from apps.expenses.models import StatementUpload
    from apps.investments.models import InvestmentImportDocument
    from apps.loans.models import LoanImportDocument
    from apps.ml_engine.services import task_bots
    from alfred_ai.views import AUTOMATIONS

    zone, now, rows = timezone.get_current_timezone(), timezone.now(), []
    for key, label, _text, _hours in AUTOMATIONS:
        if cache.get(f"native:daily:{key}:running"):
            rows.append(dict(at=now, icon="spinner", kind="job", text=f"{label} is running now", url="/automations/"))
        elif success := cache.get(f"native:daily:{key}:success"):
            rows.append(dict(at=datetime.fromtimestamp(success, tz=zone), icon="circle-check", kind="job", text=f"{label} finished", url="/automations/"))
    reads = {"parsed": "read", "needs_review": "read, waiting for your check", "failed": "could not be read", "pending": "waiting to be read"}
    for model, field, what, url in ((StatementUpload, "uploaded_at", "Bank statement", "/expenses/#expenseStatements"),
                                    (LoanImportDocument, "created_at", "Loan document", "/loans/"),
                                    (InvestmentImportDocument, "created_at", "Investment statement", "/investments/")):
        for item in model.objects.filter(user=user).order_by(f"-{field}")[:limit]:
            rows.append(dict(at=getattr(item, field), icon="file-import", kind="import", url=url,
                             text=f"{what} {reads.get(item.parser_status, item.parser_status)}"))
    for record in task_bots._records(user).exclude(event_type=task_bots.SCHEDULE_ATTEMPT).order_by("-created_at")[:limit]:
        rows.append(dict(at=record.created_at, icon="bell", kind="alert", text=record.message[:140], url="/automations/#taskBots"))
    rows.sort(key=lambda row: row["at"], reverse=True)
    return [dict(row, at=row["at"].isoformat()) for row in rows[:limit]]
