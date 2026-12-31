"""Run the existing isolated OCR routines from Python or the frozen launcher."""
import os
from contextlib import contextmanager
from pathlib import Path
import subprocess
import sys
import tempfile

from alfred_private_storage import private_directory


@contextmanager
def private_ocr_input(raw_bytes):
    with tempfile.TemporaryDirectory(prefix='alfred-ocr-') as directory:
        root = private_directory(Path(directory))
        path = root / 'input.pdf'
        path.write_bytes(raw_bytes)
        yield str(path)


def ocr_command(kind, source, path, pages):
    if getattr(sys, "frozen", False):
        return [sys.executable, "--ocr-worker", kind, path, str(max(pages, 1))]
    # Native startup changes cwd to private data; workers still need the trusted source root.
    source = f"import sys; sys.path.insert(0, {str(Path(__file__).resolve().parents[2])!r})\n" + source
    return [sys.executable, "-c", source, path, str(max(pages, 1))]


PASSED_ON = {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PATH", "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
             "COMPUTERNAME", "HOME", "LANG"}


def plain_environment(**more):
    """What a program that opens someone else's file needs from Windows, and none of ALFRED's keys."""
    keep = PASSED_ON | {"PROGRAMFILES", "NUMBER_OF_PROCESSORS", "LD_LIBRARY_PATH", "ALFRED_TASK_BACKEND", "TESSERACT_CMD"}
    return {**{name: value for name, value in os.environ.items() if name.upper() in keep
               or name.upper().startswith(("STATEMENT_", "DOCUMENT_"))}, "PYTHONIOENCODING": "utf-8", **more}


def hidden_process_options(**more):
    return {"env": plain_environment(**more), **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {})}


def run_frozen_worker(arguments):
    kind, path, pages = arguments
    if kind == "document":
        from alfred_ai.services.document_extraction import ISOLATED_PDF_OCR_WORKER as source
    elif kind == "statement":
        from apps.expenses.services.statement_import import ISOLATED_OCR_WORKER as source
    elif kind == "bounded":
        from alfred_ai.services.bounded_parser import WORKER_SOURCE as source
    else:
        raise ValueError("Unknown OCR worker")
    sys.argv = ["-c", path, pages]
    exec(compile(source, "<isolated-ocr>", "exec"), {"__name__": "__main__"})
    return 0
