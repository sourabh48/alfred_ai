"""Time/memory-bound local extraction using the existing frozen-worker entrypoint."""
from dataclasses import asdict
from dataclasses import is_dataclass
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import zipfile

from django.conf import settings
from alfred_private_storage import private_directory

from .ocr_process import hidden_process_options, ocr_command
from .upload_limits import DEFAULTS, PdfLocked, PdfPasswordWrong, UploadFormatError, UploadLimitExceeded, UploadProtectionUnavailable, UploadReaderStopped, UploadTimeout, check_document_resources, check_text_budget, limit, upload_deadline
from .api_errors import safe_error_details
from .upload_limits import begin_upload_writes


WORKER_SOURCE = """import json, sys
from pathlib import Path
from django.conf import settings
job = json.loads((Path(sys.argv[1]) / 'job.json').read_text(encoding='utf-8'))
settings.configure(**job['limits'], ALFRED_BOUNDED_PARSER_WORKER=True)
from alfred_ai.services.bounded_parser import run_worker
run_worker(sys.argv[1])
"""


def unlock_pdf(raw_bytes, password):
    """An open copy of a PDF that is locked with a password, or None when it opens without one."""
    return run_bounded_parser("unlock", raw_bytes, "locked.pdf", password=password)


def run_bounded_parser(kind, raw_bytes, filename, *, seconds=None, password="", **options):
    # An upload's or background read's own deadline decides; the plain limit is for a parse that runs outside both.
    left = upload_deadline.get() - time.monotonic() if upload_deadline.get() else limit("ALFRED_UPLOAD_PARSER_SECONDS")
    timeout = min(seconds or left, left)
    if timeout <= 0:
        raise UploadTimeout()
    with tempfile.TemporaryDirectory(prefix="alfred-parser-", dir=settings.FILE_UPLOAD_TEMP_DIR) as directory:
        root = private_directory(Path(directory))
        source = BytesIO(raw_bytes) if isinstance(raw_bytes, bytes) else raw_bytes
        position = source.tell()
        total = 0
        try:
            source.seek(0)
            with (root / "input").open("wb") as output:
                while chunk := source.read(min(65536, limit("ALFRED_UPLOAD_FILE_BYTES") - total + 1)):
                    total += len(chunk)
                    if total > limit("ALFRED_UPLOAD_FILE_BYTES"):
                        raise UploadLimitExceeded()
                    output.write(chunk)
        finally:
            source.seek(position)
        job = {"kind": kind, "filename": filename, "options": options,
               "limits": {name: limit(name) for name in DEFAULTS}}
        (root / "job.json").write_text(json.dumps(job), encoding="utf-8")
        try:
            completed = subprocess.run(ocr_command("bounded", WORKER_SOURCE, directory, 1),
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       timeout=timeout, **hidden_process_options(ALFRED_PDF_PASSWORD=password))
        except subprocess.TimeoutExpired:
            # The worker's own OCR process lets go of the private copy a moment later; deleting it at once failed on Windows.
            for _ in range(50):
                try:
                    shutil.rmtree(root)
                    break
                except OSError:
                    time.sleep(0.1)
            raise UploadTimeout() from None
        output = root / "output.json"
        if not output.exists():
            # Includes hard memory-limit termination; never ingest partial extraction.
            safe_error_details(RuntimeError(), "Parser exited without a result.", logger_name=__name__)
            raise UploadReaderStopped()
        if output.stat().st_size > limit("ALFRED_UPLOAD_PARSER_OUTPUT_BYTES"):
            raise UploadLimitExceeded()
        result = json.loads(output.read_text(encoding="utf-8"))
        if result.get("error") == "limit":
            raise UploadLimitExceeded()
        if result.get("error") == "locked":
            raise PdfPasswordWrong() if password else PdfLocked()
        if result.get("error") == "format":
            raise UploadFormatError()
        if result.get("error") == "protection":
            safe_error_details(OSError(), UploadProtectionUnavailable.default_detail, logger_name=__name__)
            raise UploadProtectionUnavailable()
        if completed.returncode or result.get("error"):
            raise RuntimeError("Local document extraction failed.")
        if kind == "unlock":
            return (root / "open.pdf").read_bytes() if (root / "open.pdf").exists() else None
        if kind != "credit_metadata":
            begin_upload_writes()
        return result["result"]


def _limit_worker_memory(maximum):
    if os.name != "nt":
        # ponytail: per-process POSIX limit; add tree termination before a POSIX release.
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (maximum, maximum))
        return None
    # Windows Job Objects impose a real commit-memory limit, unlike working-set hints.
    # Child OCR workers inherit the job; closing it on worker death kills children.
    job = windows_job(0x100 | 0x200 | 0x2000, maximum)
    if not job:
        raise OSError("Parser memory protection unavailable.")
    return job  # Retain the handle for the worker lifetime.


def windows_job(flags, memory=0, process=None):
    """Put this process, or the one with the given handle, in a Windows job; None when Windows refuses."""
    import ctypes
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [("ProcessTime", ctypes.c_longlong), ("JobTime", ctypes.c_longlong),
                    ("Flags", wintypes.DWORD), ("MinWorkingSet", ctypes.c_size_t),
                    ("MaxWorkingSet", ctypes.c_size_t), ("ActiveProcesses", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("Priority", wintypes.DWORD), ("Scheduling", wintypes.DWORD)]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [("Basic", BasicLimits), ("IOCounters", ctypes.c_ulonglong * 6),
                    ("ProcessMemory", ctypes.c_size_t), ("JobMemory", ctypes.c_size_t),
                    ("PeakProcessMemory", ctypes.c_size_t), ("PeakJobMemory", ctypes.c_size_t)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    job = kernel.CreateJobObjectW(None, None)
    limits = ExtendedLimits()
    limits.Basic.Flags = flags
    limits.ProcessMemory = limits.JobMemory = memory
    if not job or not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)) or not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess() if process is None else process):
        return None
    return job


def _unlock(raw_bytes, target):
    from .pdf_reader import Pdf, PdfNeedsPassword, PdfUnreadable, unlocked
    try:
        Pdf(raw_bytes).close()
    except PdfNeedsPassword:
        try:
            target.write_bytes(unlocked(raw_bytes, os.environ.get("ALFRED_PDF_PASSWORD", "")))
        except PdfNeedsPassword:
            raise PdfLocked() from None
    except PdfUnreadable:
        pass  # the reader that comes next says so


def run_worker(directory):
    root = Path(directory)
    job = json.loads((root / "job.json").read_text(encoding="utf-8"))
    # No local.env, application initialization, credentials or database access.
    if not settings.configured:
        settings.configure(**job["limits"], ALFRED_BOUNDED_PARSER_WORKER=True)
    tempfile.tempdir = str(root)
    from PIL import UnidentifiedImageError
    try:
        memory_job = _limit_worker_memory(job["limits"]["ALFRED_UPLOAD_PARSER_MEMORY_BYTES"])
        raw_bytes = (root / "input").read_bytes()
        if job["kind"] == "unlock":
            _unlock(raw_bytes, root / "open.pdf")
            raw_bytes = b""
        check_document_resources(raw_bytes, job["filename"])
        if job["kind"] in ("check", "unlock"):  # the limits above, or the open copy, are the whole answer
            result = {}
        elif job["kind"] == "statement":
            from apps.expenses.services.statement_import import _extract_statement_text
            result = _extract_statement_text(raw_bytes, **job["options"], enable_isolated_ocr=True)
        elif job["kind"] == "document":
            from .document_extraction import extract_document_text
            result = extract_document_text(raw_bytes, job["filename"], **job["options"])
        elif job["kind"] == "document_text_layer":
            from .document_extraction import _extract_pdf_plain
            if not raw_bytes.startswith(b"%PDF"):
                raise UploadFormatError()
            text = _extract_pdf_plain(raw_bytes, **job["options"])
            check_text_budget(text)
            result = {"text": text, "method": "pdf_text_only"}
        elif job["kind"] == "credit_metadata":
            from io import BytesIO
            from pypdf import PdfReader
            try:
                metadata = PdfReader(BytesIO(raw_bytes)).metadata or {}
            except Exception:
                metadata = {}
            result = {"title": str(metadata.get("/Title") or "").strip(),
                      "author": str(metadata.get("/Author") or "").strip()}
        else:
            raise ValueError("Unsupported local parser.")
        if is_dataclass(result):
            check_text_budget(result.text)
        payload = json.dumps({"result": asdict(result) if is_dataclass(result) else result}, ensure_ascii=True)
        if len(payload.encode("utf-8")) > job["limits"]["ALFRED_UPLOAD_PARSER_OUTPUT_BYTES"]:
            raise UploadLimitExceeded()
    except (UploadLimitExceeded, MemoryError):
        payload = '{"error":"limit"}'
    except PdfLocked:
        payload = '{"error":"locked"}'
    except (zipfile.BadZipFile, zipfile.LargeZipFile, UnidentifiedImageError):
        payload = '{"error":"format"}'
    except OSError:
        payload = '{"error":"protection"}'
    except Exception:
        payload = '{"error":"parser"}'
    (root / "output.json").write_text(payload, encoding="utf-8")
