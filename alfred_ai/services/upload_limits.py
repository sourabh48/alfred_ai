"""Shared streamed upload limits; no filenames or contents in diagnostics."""
from contextvars import ContextVar
from contextlib import ExitStack
from io import BytesIO
from functools import wraps
from pathlib import Path
import os
import shutil
import tempfile
import time
import weakref
import zipfile

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, RequestDataTooBig, TooManyFieldsSent, TooManyFilesSent
from django.core.files.uploadhandler import FileUploadHandler, TemporaryFileUploadHandler
from django.core.files.uploadedfile import UploadedFile, TemporaryUploadedFile
from django.core.files import temp as django_tempfile
from django.http import Http404, JsonResponse
from django.http.multipartparser import MultiPartParser, MultiPartParserError
from django.db import transaction
from rest_framework.exceptions import APIException

from .api_errors import safe_error_details
from alfred_ai.upload_config import UPLOAD_LIMIT_DEFAULTS as DEFAULTS
from alfred_private_storage import protect, private_directory, PrivateStorageUnavailable


upload_deadline = ContextVar("upload_deadline", default=None)
upload_transaction = ContextVar("upload_transaction", default=None)


def begin_upload_writes():
    scope = upload_transaction.get()
    if scope is not None and not scope["active"]:
        scope["stack"].enter_context(transaction.atomic())
        scope["active"] = True


BACKGROUND_PARSER_SECONDS = 900  # a scan takes 10 to 45 seconds a page on a busy PC; nobody waits for a background read


def parser_budget(function=None, *, seconds=None):
    if function is None:
        return lambda wrapped: parser_budget(wrapped, seconds=seconds)

    @wraps(function)
    def bounded(*args, **kwargs):
        token = upload_deadline.set(upload_deadline.get() or time.monotonic() + (seconds or limit("ALFRED_UPLOAD_PARSER_SECONDS")))
        try:
            return function(*args, **kwargs)
        finally:
            upload_deadline.reset(token)
    return bounded


def limit(name):
    value = getattr(settings, name, DEFAULTS[name])
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ImproperlyConfigured("Upload limits must be positive integers.")
    return value


def validate_limits():
    for name in DEFAULTS:
        limit(name)
    if limit("ALFRED_UPLOAD_FILE_BYTES") > limit("ALFRED_UPLOAD_REQUEST_BYTES"):
        raise ImproperlyConfigured("The upload file limit must not exceed the request limit.")
    for name in ("DATA_UPLOAD_MAX_NUMBER_FILES", "DATA_UPLOAD_MAX_NUMBER_FIELDS", "DATA_UPLOAD_MAX_MEMORY_SIZE"):
        value = getattr(settings, name)
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ImproperlyConfigured("Multipart limits must be positive integers.")


class UploadLimitExceeded(APIException):
    status_code = 413
    default_detail = "Upload exceeds the configured size or processing limits. Use a smaller document."
    default_code = "upload_limit"


class UploadTimeout(UploadLimitExceeded):
    """The local reader ran out of time; the file itself is fine and can be read in the background."""
    default_detail = "This file takes longer to read than one upload allows. Use a smaller document."


class UploadReaderStopped(UploadLimitExceeded):
    """The local reader ended without an answer: too little memory, or a file that breaks it. Which one is not known."""


class UploadStorageUnavailable(APIException):
    status_code = 503
    default_detail = "Upload temporary storage is unavailable. Please retry later."


class UploadProtectionUnavailable(APIException):
    status_code = 503
    default_detail = "Document processing protection is unavailable. Please retry later."


class UploadFormatError(APIException):
    status_code = 400
    default_detail = "Document format is invalid or unsupported. Check the file and try again."


class PdfLocked(UploadFormatError):
    default_detail = "This PDF is locked with a password. Upload it in ALFRED on your PC, which asks for the password."
    default_code = "pdf_locked"


class PdfPasswordWrong(PdfLocked):
    default_detail = "That password did not open the PDF."
    default_code = "pdf_password_wrong"


class CountingStream:
    """Count the actual framed stream, including boundaries and form fields."""
    def __init__(self, stream, maximum):
        self.stream, self.maximum, self.count = stream, maximum, 0

    def _read(self, method, size):
        remaining = self.maximum - self.count + 1
        size = remaining if size is None or size < 0 else min(size, remaining)
        data = method(size)
        self.count += len(data)
        if self.count > self.maximum:
            raise UploadLimitExceeded()
        return data

    def read(self, size=-1):
        return self._read(self.stream.read, size)

    def readline(self, size=-1):
        return self._read(self.stream.readline, size)


class BoundedUploadHandler(FileUploadHandler):
    """Check decoded file chunks before Django writes them to temporary storage."""
    def new_file(self, *args, **kwargs):
        try:
            free = shutil.disk_usage(settings.FILE_UPLOAD_TEMP_DIR or tempfile.gettempdir()).free
        except OSError:
            raise UploadStorageUnavailable() from None
        if free < limit("ALFRED_UPLOAD_MIN_FREE_BYTES") + limit("ALFRED_UPLOAD_REQUEST_BYTES"):
            raise UploadStorageUnavailable()
        super().new_file(*args, **kwargs)
        self.received = 0

    def receive_data_chunk(self, raw_data, start):
        self.received += len(raw_data)
        if self.received > limit("ALFRED_UPLOAD_FILE_BYTES"):
            raise UploadLimitExceeded()
        return raw_data

    def file_complete(self, file_size):
        return None


def _discard(stream, directory):
    """The file first: Windows cannot remove a folder while a file in it is open."""
    try:
        stream.close()
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def clear_abandoned_uploads():
    """Remove copies of uploads that a crash or a power cut left in the temporary folder. A day old: nothing still reads those."""
    for prefix in ('alfred-upload-', 'alfred-parser-', 'alfred-ocr-', 'alfred-pdf-'):
        for directory in Path(settings.FILE_UPLOAD_TEMP_DIR or tempfile.gettempdir()).glob(prefix + '?' * 8):  # the names tempfile gives
            try:
                old = directory.stat().st_mtime < time.time() - 86400
            except OSError:
                continue
            if old:
                shutil.rmtree(directory, ignore_errors=True)


class PrivateTemporaryUploadedFile(TemporaryUploadedFile):
    def __init__(self, name, content_type, size, charset, content_type_extra):
        directory, stream = tempfile.mkdtemp(prefix='alfred-upload-', dir=settings.FILE_UPLOAD_TEMP_DIR), None
        try:
            root = private_directory(Path(directory))
            stream = django_tempfile.NamedTemporaryFile(suffix='.upload' + os.path.splitext(name)[1], dir=root)
            UploadedFile.__init__(self, stream, name, content_type, size, charset, content_type_extra)
        except BaseException:
            if stream is not None:
                stream.close()
            shutil.rmtree(directory, ignore_errors=True)
            raise
        self._discard = weakref.finalize(self, _discard, stream, directory)  # also when nobody closes it, and at exit

    def close(self):
        try:
            super().close()
        finally:
            self._discard()


class PrivateTemporaryUploadHandler(TemporaryFileUploadHandler):
    def new_file(self, *args, **kwargs):
        FileUploadHandler.new_file(self, *args, **kwargs)
        try:
            self.file = PrivateTemporaryUploadedFile(self.file_name, self.content_type, 0,
                                                    self.charset, self.content_type_extra)
            protect(Path(self.file.temporary_file_path()))
        except (OSError, ValueError, PrivateStorageUnavailable) as exc:
            safe_error_details(exc, UploadStorageUnavailable.default_detail, logger_name=__name__)
            if hasattr(self, 'file'):
                self.file.close()
            raise UploadStorageUnavailable() from None


def read_upload_bytes(upload):
    """Installed document libraries need bytes; keep that allocation bounded."""
    position = upload.tell() if hasattr(upload, "tell") else None
    try:
        if hasattr(upload, "seek"):
            upload.seek(0)
        chunks, total = [], 0
        while chunk := upload.read(min(65536, limit("ALFRED_UPLOAD_FILE_BYTES") - total + 1)):
            total += len(chunk)
            if total > limit("ALFRED_UPLOAD_FILE_BYTES"):
                raise UploadLimitExceeded()
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        if position is not None:
            upload.seek(position)


def document_source(upload):
    # HTTP/retry extraction passes a stream to the worker, avoiding a parent RAM copy.
    return upload if upload_deadline.get() is not None else read_upload_bytes(upload)


def check_text_budget(text):
    if len(text.encode("utf-8")) > limit("ALFRED_UPLOAD_TEXT_BYTES") or text.count("\n") + 1 > limit("ALFRED_UPLOAD_TEXT_ROWS"):
        raise UploadLimitExceeded()


def _stream_bytes(stream):
    """What one stream of a PDF costs once opened. DOC-07 (owner 2026-12-04): a scanned page is a JPEG whose decoded size is
    fixed by its pixels, so it is capped per picture and counted as stored; anything else is counted decoded (the bomb risk)."""
    from pypdf.errors import LimitReachedError
    filters = stream.get("/Filter")
    filters = filters.get_object() if filters is not None else []
    filters = [str(name.get_object()) for name in (filters if isinstance(filters, list) else [filters])]
    if {"/DCTDecode", "/JPXDecode", "/JBIG2Decode", "/CCITTFaxDecode"} & set(filters):
        try:
            pixels = int(stream["/Width"]) * int(stream["/Height"])
        except (KeyError, TypeError, ValueError):
            raise UploadLimitExceeded() from None  # a picture without readable dimensions is refused rather than guessed
        if {"/DCTDecode", "/JPXDecode"} & set(filters):
            if pixels > limit("ALFRED_UPLOAD_IMAGE_PIXELS"):
                raise UploadLimitExceeded()
            return len(stream._data)
        return pixels // 8
    try:
        return len(stream.get_data())
    except LimitReachedError:
        raise UploadLimitExceeded() from None
    except Exception:
        return len(stream._data)  # a filter that no reader here opens


def _check_pdf_streams(raw_bytes):
    from pypdf import PdfReader
    from pypdf.generic import IndirectObject, StreamObject
    try:
        reader = PdfReader(BytesIO(raw_bytes))
        if reader.is_encrypted:
            reader.decrypt("")
    except Exception:
        return  # damaged: only the worker's own memory and time limits hold here
    numbers = [(number, generation) for generation, found in reader.xref.items() for number in found if number]
    if len(numbers) + len(reader.xref_objStm) > limit("ALFRED_UPLOAD_PDF_OBJECTS"):
        raise UploadLimitExceeded()
    expanded = 0
    for number, generation in numbers:
        try:
            found = IndirectObject(number, generation, reader).get_object()
        except Exception:
            continue
        if isinstance(found, StreamObject):
            expanded += _stream_bytes(found)
            if expanded > limit("ALFRED_UPLOAD_EXPANDED_BYTES"):
                raise UploadLimitExceeded()


def check_document_resources(raw_bytes, filename):
    """Preflight supported containers inside the time-bounded parser process."""
    if len(raw_bytes) > limit("ALFRED_UPLOAD_FILE_BYTES"):
        raise UploadLimitExceeded()
    extension = os.path.splitext(filename.lower())[1]
    if extension in {".docx", ".odt", ".xlsx"}:
        with zipfile.ZipFile(BytesIO(raw_bytes)) as archive:
            members = archive.infolist()
            if len(members) > limit("ALFRED_UPLOAD_ARCHIVE_MEMBERS"):
                raise UploadLimitExceeded()
            total = 0
            for member in members:
                if member.file_size > limit("ALFRED_UPLOAD_EXPANDED_BYTES") - total:
                    raise UploadLimitExceeded()
                # Count actual decompression, including unused members; never extract paths.
                with archive.open(member) as source:
                    while chunk := source.read(min(65536, limit("ALFRED_UPLOAD_EXPANDED_BYTES") - total + 1)):
                        total += len(chunk)
                        if total > limit("ALFRED_UPLOAD_EXPANDED_BYTES"):
                            raise UploadLimitExceeded()
    elif raw_bytes.startswith(b"%PDF"):
        from .pdf_reader import Pdf, PdfNeedsPassword, PdfUnreadable
        try:
            document = Pdf(raw_bytes)
        except PdfNeedsPassword:
            raise PdfLocked() from None
        except PdfUnreadable:
            # Existing damaged-PDF recovery remains available in the bounded worker.
            return
        with document:
            if len(document) > limit("ALFRED_UPLOAD_PDF_PAGES"):
                raise UploadLimitExceeded()
            # Avoid enormous raster allocations before OCR renders pages at 2x.
            for width, height in map(document.size, range(len(document))):
                if width * height * 4 > limit("ALFRED_UPLOAD_IMAGE_PIXELS"):
                    raise UploadLimitExceeded()
        _check_pdf_streams(raw_bytes)
    elif extension in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".tif"} or raw_bytes.startswith((b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"II*\0", b"MM\0*")):
        from PIL import Image
        with Image.open(BytesIO(raw_bytes)) as image:
            if image.width * image.height > limit("ALFRED_UPLOAD_IMAGE_PIXELS"):
                raise UploadLimitExceeded()
    elif extension in {".txt", ".md", ".csv", ".log", ".rtf", ".html", ".htm", ".xml"}:
        if len(raw_bytes) > limit("ALFRED_UPLOAD_TEXT_BYTES") or raw_bytes.count(b"\n") + 1 > limit("ALFRED_UPLOAD_TEXT_ROWS"):
            raise UploadLimitExceeded()


def _unlock_pdfs(request):
    """Every upload page takes a PDF locked with a password: the page asks for it, and the views only ever see the open copy.
    shortcut: one password for all files of a request, ask for each file when a page sends several locked ones together."""
    post = request._post.copy()
    password = "".join(post.pop("pdf_password", []))[:200]  # never reaches a view, a log or the database
    post._mutable = False
    request._post = post
    for name, uploads in list(request._files.lists()):
        for place, upload in enumerate(uploads):
            data = read_upload_bytes(upload)
            if b"%PDF" not in data[:1024] or b"/Encrypt" not in data:
                continue
            from .bounded_parser import unlock_pdf
            opened = unlock_pdf(data, password)
            if opened is None:  # locked against changes only: it opens without a password
                continue
            copy = PrivateTemporaryUploadedFile(upload.name, upload.content_type, len(opened), upload.charset, upload.content_type_extra)
            copy.write(opened)
            copy.seek(0)
            uploads[place] = copy
            upload.close()
        request._files.setlist(name, uploads)


ANONYMOUS_BYTES = 64 * 1024  # no page takes a file from someone who is not signed in


class UploadProtectionMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method not in {"POST", "PUT", "PATCH"} or request.content_type != "multipart/form-data":
            return self.get_response(request)
        if request.path_info == "/m/share/":  # that view only redirects and never reads the file, so nothing is stored
            return self.get_response(request)
        request._bounded_upload = True
        token = None
        write_token = None
        writes = {"stack": ExitStack(), "active": False}
        success = False
        try:
            validate_limits()
            maximum = limit("ALFRED_UPLOAD_REQUEST_BYTES")
            try:
                declared = int(request.META.get("CONTENT_LENGTH") or 0)
            except (TypeError, ValueError):
                declared = 0
            if not request.user.is_authenticated:  # another website could make ALFRED store big files before any check
                if declared > ANONYMOUS_BYTES:
                    return JsonResponse({"detail": "Sign in to ALFRED again, then retry the upload."}, status=401)
                maximum = min(maximum, ANONYMOUS_BYTES)
            if declared > maximum:
                raise UploadLimitExceeded()
            request._stream = CountingStream(request._stream, maximum)
            meta = {**request.META, "CONTENT_LENGTH": str(max(declared, 1))}
            # Parse before CSRF can access POST. CSRF/auth still gate the view.
            request._post, request._files = MultiPartParser(meta, request, request.upload_handlers, request.encoding).parse()
            token = upload_deadline.set(time.monotonic() + limit("ALFRED_UPLOAD_PARSER_SECONDS"))
            if request.user.is_authenticated:
                _unlock_pdfs(request)
            write_token = upload_transaction.set(writes)
            response = self.get_response(request)
            success = response.status_code < 400
            return response
        except (UploadLimitExceeded, RequestDataTooBig, TooManyFieldsSent, TooManyFilesSent):
            return JsonResponse({"detail": UploadLimitExceeded.default_detail}, status=413)
        except (UploadStorageUnavailable, UploadProtectionUnavailable, UploadFormatError) as exc:
            return JsonResponse({"detail": exc.default_detail, "code": exc.default_code}, status=exc.status_code)
        except MultiPartParserError:
            return JsonResponse({"detail": "Upload form is malformed."}, status=400)
        except ImproperlyConfigured as exc:
            return JsonResponse(safe_error_details(exc, "Upload protection is unavailable. Please retry later.", logger_name=__name__), status=503)
        except OSError as exc:
            return JsonResponse(safe_error_details(exc, UploadStorageUnavailable.default_detail, logger_name=__name__), status=503)
        finally:
            # Open the write transaction only after heavy extraction succeeds.
            # SQLite IMMEDIATE must not reserve its writer during up to 90s of OCR.
            commit_error = None
            try:
                if writes["active"] and not success:
                    transaction.set_rollback(True)
                writes["stack"].close()
            except Exception as exc:
                commit_error = safe_error_details(exc, "Document processing failed. Please retry.", logger_name=__name__)
            finally:
                if write_token is not None:
                    upload_transaction.reset(write_token)
                if token is not None:
                    upload_deadline.reset(token)
            # Django closes completed files; include the active incomplete handler too.
            files_to_close = [handler.file for handler in request.upload_handlers if getattr(handler, "file", None) is not None]
            if hasattr(request, "_files"):
                for _, files in request._files.lists():
                    files_to_close.extend(files)
            for file in files_to_close:
                try:
                    file.close()
                except OSError as exc:
                    safe_error_details(exc, "Temporary upload cleanup failed.", logger_name=__name__)
            if commit_error is not None:
                return JsonResponse(commit_error, status=500)

    def process_exception(self, request, exception):
        if getattr(request, "_bounded_upload", False) and not isinstance(exception, Http404):  # "not found" is an answer, not a failure
            if isinstance(exception, PermissionDenied):
                return JsonResponse({"detail": "You do not have permission to perform this action."}, status=403)
            if isinstance(exception, (UploadLimitExceeded, UploadStorageUnavailable, UploadProtectionUnavailable, UploadFormatError)):
                return JsonResponse({"detail": exception.default_detail}, status=exception.status_code)
            if isinstance(exception, OSError):
                return JsonResponse(safe_error_details(exception, UploadStorageUnavailable.default_detail, logger_name=__name__), status=503)
            return JsonResponse(safe_error_details(exception, "Document processing failed. Please retry.", logger_name=__name__), status=500)


def read_upload(upload):
    """The whole upload, leaving it where the caller had read to."""
    current = upload.tell() if hasattr(upload, "tell") else None
    if hasattr(upload, "seek"):
        upload.seek(0)
    content = document_source(upload)
    if current is not None and hasattr(upload, "seek"):
        upload.seek(current)
    return content
