"""Files sent from a paired phone (LINK2-004): chunked, encrypted at rest, checked and scanned before anything reads them.

The phone sends a file in 4 MB chunks and deletes its own copy only after the SHA-256 receipt matches. On the PC every
chunk and the finished file are kept encrypted (the app's token key) in the owner's private folder. A finished file is
checked against the upload limits (size, PDF pages and objects, image pixels, zip bombs, member paths and depth) and
scanned by Microsoft Defender; a statement then becomes a draft through the PC's own statement review, never a posted
record. Anything else waits in the phone inbox under Settings > Remote access.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import time
import zipfile
from io import BytesIO
from pathlib import Path, PurePosixPath

from django.conf import settings
from django.core.cache import cache

from .ocr_process import plain_environment
from .upload_limits import parser_budget

logger = logging.getLogger(__name__)
CHUNK = 4 * 1024 * 1024
OPEN_SECONDS = 3600
MAX_OPEN = 10
MAX_DEPTH = 8
KINDS = ("statement", "keep")
EXTENSIONS = {".pdf", ".csv", ".xlsx", ".jpg", ".jpeg", ".png", ".webp", ".txt", ".zip"}  # .txt/.zip: WhatsApp exports (ASSIST2-023)
STATEMENT_EXTENSIONS = {".pdf", ".csv", ".xlsx"}
LIBRARY_EXTENSIONS = {".pdf", ".txt"}  # what the document library reads
LOG = 50


class UploadError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _cipher():
    from apps.integrations.models import _email_token_cipher
    return _email_token_cipher()


def _root(user) -> Path:
    return Path(os.environ.get("ALFRED_DATA_DIR") or settings.BASE_DIR) / "artifacts" / "mobile-uploads" / f"user-{int(user.pk)}"


def _folder(user, upload_id) -> Path:
    if not isinstance(upload_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{22}", upload_id):
        raise UploadError("This upload is not known.", 404)
    folder = _root(user) / upload_id
    if not (folder / "meta").exists():
        raise UploadError("This upload is not known.", 404)
    return folder


def _meta(folder: Path) -> dict:
    return json.loads(_cipher().decrypt((folder / "meta").read_bytes()))


def _write_meta(folder: Path, meta: dict) -> None:
    (folder / "meta.saving").write_bytes(_cipher().encrypt(json.dumps(meta).encode()))
    os.replace(folder / "meta.saving", folder / "meta")


def _limit() -> int:
    from .upload_limits import limit
    return limit("ALFRED_UPLOAD_FILE_BYTES")


def _clean_name(name) -> str:
    base = re.sub(r"[^\w .()-]", "_", PurePosixPath(str(name or "").replace("\\", "/")).name).strip(" .")[:120]
    if not base or Path(base).suffix.lower() not in EXTENSIONS:
        raise UploadError("Send a PDF, CSV, XLSX, a photo (JPG, PNG or WebP) or a WhatsApp chat export.")
    return base


def _drop_stale(user) -> None:
    for folder in _root(user).glob("*"):
        try:
            meta = _meta(folder)
        except Exception:
            continue
        if meta.get("state") == "receiving" and time.time() - meta.get("started", 0) > OPEN_SECONDS:
            shutil.rmtree(folder, ignore_errors=True)


def begin(user, device: dict, *, name, size, sha256, kind) -> dict:
    """Start (or resume) a file; a file already received answers with its receipt so the phone can clear its queue."""
    from alfred_private_storage import private_directory
    name = _clean_name(name)
    if type(size) is not int or not 0 < size <= _limit():
        raise UploadError("This file is too large to send from the phone.", 413)
    if not isinstance(sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", sha256) or kind not in KINDS:
        raise UploadError("The phone sent an incomplete file description.")
    private_directory(_root(user))
    _drop_stale(user)
    open_now = 0
    for folder in _root(user).glob("*"):
        try:
            meta = _meta(folder)
        except Exception:
            continue
        if meta.get("sha256") == sha256 and meta.get("device") == device["id"]:
            if meta["state"] != "receiving":
                return {"upload": folder.name, "receipt": sha256, "state": meta["state"]}
            return {"upload": folder.name, "chunk": CHUNK, "next": meta["chunks"]}  # resume where it stopped
        open_now += meta.get("state") == "receiving"
    if open_now >= MAX_OPEN:
        raise UploadError("Too many files are on their way. Wait for them to finish.", 429)
    upload_id = secrets.token_urlsafe(16)
    folder = _root(user) / upload_id
    private_directory(folder)
    _write_meta(folder, {"name": name, "size": size, "sha256": sha256, "kind": kind, "device": device["id"],
                         "device_name": device.get("name", ""), "started": time.time(), "chunks": 0, "received": 0,
                         "state": "receiving"})
    return {"upload": upload_id, "chunk": CHUNK, "next": 0}


def chunk(user, upload_id, index, data: bytes) -> dict:
    folder = _folder(user, upload_id)
    meta = _meta(folder)
    if meta["state"] != "receiving":
        raise UploadError("This file was already received.", 409)
    if type(index) is not int or index != meta["chunks"]:
        raise UploadError("Send the chunks in order.", 409)
    if not data or len(data) > CHUNK or meta["received"] + len(data) > meta["size"]:
        raise UploadError("This chunk does not fit the file.", 413)
    (folder / f"{index:05d}.part").write_bytes(_cipher().encrypt(data))
    meta.update(chunks=index + 1, received=meta["received"] + len(data))
    _write_meta(folder, meta)
    return {"next": meta["chunks"], "received": meta["received"]}


def check_archive(raw: bytes) -> None:
    """Zip containers (XLSX): no absolute or parent paths, no deep nesting; sizes are checked by the upload limits."""
    if not raw.startswith(b"PK"):
        return
    try:
        with zipfile.ZipFile(BytesIO(raw)) as archive:
            for member in archive.infolist():
                path = member.filename.replace("\\", "/")
                if path.startswith("/") or re.match(r"^[A-Za-z]:", path) or ".." in path.split("/") or path.count("/") > MAX_DEPTH:
                    raise UploadError("This file holds unsafe paths, so it was not kept.", 422)
    except zipfile.BadZipFile:
        raise UploadError("This file could not be opened.", 422) from None


def scan(path: Path) -> str:
    """Microsoft Defender's command-line scan of one file: clean, threat or unscanned (Defender missing or failed)."""
    exe = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Windows Defender" / "MpCmdRun.exe"
    if os.name != "nt" or not exe.exists():
        return "unscanned"
    env = plain_environment(SystemDrive=os.environ.get("SystemDrive", exe.drive))  # MpCmdRun cannot start without it
    try:
        done = subprocess.run([str(exe), "-Scan", "-ScanType", "3", "-File", str(path), "-DisableRemediation"], env=env,
                              capture_output=True, timeout=180, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return "unscanned"
    if done.returncode == 2 and b"Initialize failed" in done.stdout:  # MpCmdRun also exits 2 when it could not start
        return "unscanned"
    return {0: "clean", 2: "threat"}.get(done.returncode, "unscanned")


def _scan_bytes(user, raw: bytes, name: str) -> str:
    # Defender needs a file on disk; it lives a few seconds in the owner's private folder.
    with tempfile.TemporaryDirectory(dir=_root(user), prefix="scan-") as directory:
        path = Path(directory) / f"incoming{Path(name).suffix.lower()}"
        path.write_bytes(raw)
        return scan(path)


def _stops_the_reader(user, meta) -> bool:
    """True at the third failed check of the same file, so it is not sent for ever. Tries within ten minutes count once: a
    phone sends again at once, and this PC may only be busy."""
    key = f"phone-upload-checks:{user.pk}:{meta['device']}:{meta['sha256']}"
    if not cache.add(f"{key}:pause", 1, 600):
        return False
    tries = cache.get(key, 0) + 1
    if tries < 3:
        cache.set(key, tries, 30 * 24 * 3600)
        return False
    cache.delete_many([key, f"{key}:pause"])  # sent again by hand it gets a new start
    return True


def finish(user, upload_id) -> dict:
    """Join, check, scan and keep the file; answer with the SHA-256 receipt the phone must match before deleting its copy."""
    from rest_framework.exceptions import APIException
    from .bounded_parser import run_bounded_parser
    from .upload_limits import UploadFormatError, UploadLimitExceeded, UploadReaderStopped, UploadTimeout
    folder = _folder(user, upload_id)
    meta = _meta(folder)
    if meta["state"] != "receiving":
        return {"receipt": meta["sha256"], "state": meta["state"]}
    raw = b"".join(_cipher().decrypt(part.read_bytes()) for part in sorted(folder.glob("*.part")))
    if len(raw) != meta["size"] or hashlib.sha256(raw).hexdigest() != meta["sha256"]:
        shutil.rmtree(folder, ignore_errors=True)
        raise UploadError("The file arrived damaged. The phone will send it again.", 409)
    try:
        check_archive(raw)
        run_bounded_parser("check", raw, meta["name"])  # in its own process: the web server never opens a file from a phone
    except (UploadTimeout, UploadReaderStopped, OSError) as exc:  # this PC's trouble, not the file's: the phone keeps its copy
        logger.warning("A file from a phone could not be checked (%s)", type(exc).__name__)
        if not isinstance(exc, OSError) and _stops_the_reader(user, meta):
            shutil.rmtree(folder, ignore_errors=True)
            raise UploadError("ALFRED tried this file three times and its reader stopped each time, so it was not kept. "
                              "It may be damaged or too large to open. Open it on your phone, save it again and send the new copy.", 422) from None
        raise UploadError("ALFRED could not check this file just now. It stays on your phone and is sent again.", 503) from None
    except UploadLimitExceeded:
        shutil.rmtree(folder, ignore_errors=True)
        raise UploadError("This file is beyond the upload limits, so it was not kept.", 413) from None
    except UploadError:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    except APIException as exc:
        if not isinstance(exc, UploadFormatError):
            raise UploadError("ALFRED could not check this file just now. It stays on your phone and is sent again.", 503) from None
        shutil.rmtree(folder, ignore_errors=True)
        raise UploadError(str(exc.detail), 422) from None
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise UploadError("This file could not be opened.", 422) from None
    chat = _whatsapp_chat(meta, raw)
    if not chat and Path(meta["name"]).suffix.lower() == ".zip":
        shutil.rmtree(folder, ignore_errors=True)  # a zip is only taken as a WhatsApp export
        raise UploadError("This zip is not a WhatsApp chat export, so it was not kept.", 422)
    verdict = _scan_bytes(user, raw, meta["name"])
    if verdict == "threat":
        shutil.rmtree(folder, ignore_errors=True)
        from . import mobile_devices
        mobile_devices.alert(user, f"Microsoft Defender found a threat in a file sent from {meta['device_name'] or 'a phone'}. It was deleted.")
        raise UploadError("Microsoft Defender found a threat in this file, so it was deleted.", 422)
    (folder / "file").write_bytes(_cipher().encrypt(raw))
    for part in folder.glob("*.part"):
        part.unlink()
    meta.update(state="received", scan=verdict, finished=time.time())
    if meta["kind"] == "statement" and verdict == "clean" and Path(meta["name"]).suffix.lower() in STATEMENT_EXTENSIONS:
        meta.update(_statement_draft(user, meta["name"], raw))
    elif chat and verdict == "clean":
        from . import whatsapp_import
        whatsapp_import.hold_shared(user, meta["name"], raw)
        meta["note"] = "A WhatsApp chat: it waits on Documents > WhatsApp chats for you to import or discard it."
    elif meta["kind"] == "keep" and verdict == "clean" and Path(meta["name"]).suffix.lower() in LIBRARY_EXTENSIONS:
        meta.update(_file_by_rule(user, upload_id, meta["name"], raw))
    _write_meta(folder, meta)
    return {"receipt": meta["sha256"], "state": meta["state"], "scan": verdict}


def _whatsapp_chat(meta: dict, raw: bytes) -> bool:
    """A kept .txt or .zip that parses as a WhatsApp chat export."""
    if meta["kind"] != "keep" or Path(meta["name"]).suffix.lower() not in (".txt", ".zip"):
        return False
    from . import whatsapp_import
    try:
        whatsapp_import.parse(whatsapp_import.read_upload(meta["name"], raw)[1])
    except whatsapp_import.ChatImportError:
        return False
    return True


@parser_budget
def _statement_draft(user, name: str, raw: bytes) -> dict:
    """The PC's own statement path: parse, then stage for review. Nothing is posted until the owner approves."""
    from django.core.files.uploadedfile import SimpleUploadedFile
    from apps.expenses.services.statement_import import parse_bank_statement
    from apps.expenses.services.statement_lifecycle import apply_parsed_statement_upload, queue_statement_retry
    from apps.expenses.views import _dispatch_statement_retry
    try:
        parsed = parse_bank_statement(SimpleUploadedFile(name, raw), user=user)
        upload = apply_parsed_statement_upload(user=user, parsed=parsed, statement_kind=parsed.statement_kind or "bank_statement",
                                               statement_file=SimpleUploadedFile(name, raw)).upload
        if not parsed.transactions or parsed.preview_only:
            queue_statement_retry(upload, reason="partial_ocr_preview_parse" if parsed.preview_only else "initial_low_confidence_parse")
            _dispatch_statement_retry(upload.id, 8)
    except Exception:
        logger.warning("A statement sent from a phone could not be read", exc_info=True)
        return {"note": "ALFRED could not read this statement. Open it on the PC."}
    return {"state": "draft", "statement": upload.pk}


def _rules_path(user) -> Path:
    return _root(user) / "rules"


def _saved_rules(user) -> dict:
    try:
        saved = json.loads(_cipher().decrypt(_rules_path(user).read_bytes()))
    except Exception:  # none saved yet (or unreadable): every rule stays off
        saved = {}
    return saved if isinstance(saved, dict) else {}


def _save_rules(user, saved: dict) -> None:
    from alfred_private_storage import private_directory
    private_directory(_root(user))
    saved["log"] = saved.get("log", [])[-LOG:]
    (_root(user) / "rules.saving").write_bytes(_cipher().encrypt(json.dumps(saved).encode()))
    os.replace(_root(user) / "rules.saving", _rules_path(user))


def rules(user) -> dict:
    """LINK2-003 standing rules for non-money organising (owner 2026-12-03): off until the owner turns one on; everything a
    rule does is logged with Undo and nothing is ever deleted for good. Money never moves by a rule; it stays a draft."""
    saved = _saved_rules(user)
    return {"library": saved.get("library") is True, "log": list(reversed(saved.get("log", [])))}


def set_rule(user, library) -> dict:
    if type(library) is not bool:
        raise UploadError("Turn the rule on or off.")
    saved = _saved_rules(user)
    saved["library"] = library
    _save_rules(user, saved)
    return rules(user)


def _file_by_rule(user, upload_id: str, name: str, raw: bytes) -> dict:
    """The owner's rule: a PDF or text file sent to keep goes into their encrypted document library on this PC."""
    if not _saved_rules(user).get("library"):
        return {}
    from django.core.files.uploadedfile import SimpleUploadedFile
    from apps.ml_engine.api.memory import memory_store
    from apps.ml_engine.services.document_corpus import MAX_RETENTION_DAYS, DocumentCorpus
    try:
        result = DocumentCorpus(memory_store()).upload(user, SimpleUploadedFile(name, raw), consent=True, days=MAX_RETENTION_DAYS)
    except Exception:
        logger.warning("A standing rule could not add a phone file to the document library", exc_info=True)
        return {"note": "Your rule could not add this file to the document library. Add it on the PC."}
    scan = result.get("status") == "reading"  # DOC-07: a scan is read in the background under the same id
    if not result.get("stored") and not scan:
        return {"note": "No text could be read in this file, so your rule left it here."}
    saved = _saved_rules(user)
    saved.setdefault("log", []).append({"at": time.time(), "file": name, "upload": upload_id, "undone": False,
                                        "did": "Sent to your document library; the scan is being read on this PC" if scan
                                        else "Added to your document library"})
    _save_rules(user, saved)
    return {"state": "filed", "document": result["scan"] if scan else result["document"]["id"]}


def undo(user, upload_id) -> None:
    """Take a file a rule added back out of the document library; the phone's file stays here, as before the rule."""
    from django.http import Http404
    from apps.ml_engine.api.memory import memory_store
    from apps.ml_engine.services.document_corpus import DocumentCorpus
    folder = _folder(user, upload_id)
    meta = _meta(folder)
    if meta.get("state") != "filed":
        raise UploadError("Nothing to undo for this file.", 409)
    try:
        DocumentCorpus(memory_store()).delete(user, meta["document"])
    except Http404:
        pass  # already removed from the library on the PC
    meta.pop("document", None)
    meta["state"] = "received"
    _write_meta(folder, meta)
    saved = _saved_rules(user)
    for entry in saved.get("log", []):
        if entry.get("upload") == upload_id and not entry.get("undone"):
            entry["undone"] = True
    _save_rules(user, saved)


def inbox(user) -> list[dict]:
    found = []
    for folder in _root(user).glob("*"):
        try:
            meta = _meta(folder)
        except Exception:
            continue
        if meta.get("state") in ("received", "draft", "filed"):
            found.append({"id": folder.name, "name": meta["name"], "kind": meta["kind"], "state": meta["state"],
                          "scan": meta.get("scan"), "device": meta.get("device_name", ""), "at": meta.get("finished"),
                          "note": meta.get("note", "")})
    return sorted(found, key=lambda item: item["at"] or 0, reverse=True)


def read(user, upload_id) -> tuple[str, bytes]:
    folder = _folder(user, upload_id)
    meta = _meta(folder)
    if meta["state"] not in ("received", "draft", "filed"):
        raise UploadError("This file is still arriving.", 409)
    return meta["name"], _cipher().decrypt((folder / "file").read_bytes())


def remove(user, upload_id) -> None:
    """The PC's copy of a phone file (a statement draft made from it stays in the review queue)."""
    shutil.rmtree(_folder(user, upload_id))
