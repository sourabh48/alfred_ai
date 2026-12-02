"""Google Contacts and Google Drive document import, read-only (ASSIST2-021; owner decision 2026-12-02).

Asked on first use: contacts.readonly and drive.readonly, with lasting access kept encrypted under ALFRED's data folder.
Contacts are shown when the person opens them and are not copied. A Drive file is downloaded to this PC only when the
person imports it, and then goes through the same upload and review as a file picked from the computer. Nothing is
written to Google, and nothing goes to Gemini. Disconnect revokes the token at Google.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.parse import quote

from django.conf import settings

from alfred_ai.services import public_http
from alfred_ai.services.public_http import PublicHTTPError

CONTACTS = "https://www.googleapis.com/auth/contacts.readonly"
DRIVE = "https://www.googleapis.com/auth/drive.readonly"
SCOPES = f"{CONTACTS} {DRIVE}"
PEOPLE, FILES = "https://people.googleapis.com/v1", "https://www.googleapis.com/drive/v3/files"
# What ALFRED's upload forms take; Google Docs are exported as PDF.
TYPES = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png", "text/csv": ".csv",
         "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx"}
GOOGLE_DOC = "application/vnd.google-apps.document"
MAX_BYTES = 20 * 1024 * 1024
FILE_ID = re.compile(r"[A-Za-z0-9_-]{10,200}")


class LibraryError(Exception):
    """A message safe to show the person."""


def _path(user) -> Path:
    return Path(os.environ.get("ALFRED_DATA_DIR") or settings.BASE_DIR) / "artifacts" / "google-library" / f"user-{int(user.pk)}.json"


def _load(user) -> dict:
    try:
        data = json.loads(_path(user).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def status(user) -> dict:
    from alfred_ai.services import social_login
    data = _load(user)
    return {"available": "google" in {p["id"] for p in social_login.configured()}, "connected": bool(data.get("refresh")),
            "account": data.get("email", ""), "contacts": bool(data.get("contacts")), "drive": bool(data.get("drive"))}


def connect(user, identity: dict, refresh_token: str | None, granted: str) -> None:
    from alfred_private_storage import private_directory
    from apps.integrations.models import _encrypt_token
    granted = set((granted or "").split())
    if not refresh_token:
        raise LibraryError("Google did not give ALFRED lasting access. Remove ALFRED at myaccount.google.com/permissions and connect again.")
    if not granted & {CONTACTS, DRIVE}:
        raise LibraryError("Tick Contacts or Drive on Google's screen so ALFRED can read them.")
    path = _path(user)
    private_directory(path.parent)
    temporary = path.with_suffix(".saving")
    temporary.write_text(json.dumps({"email": identity["email"], "refresh": _encrypt_token(refresh_token),
                                     "contacts": CONTACTS in granted, "drive": DRIVE in granted}), encoding="utf-8")
    os.replace(temporary, path)


def disconnect(user) -> dict:
    from apps.integrations.models import _decrypt_token
    data = _load(user)
    if data.get("refresh"):
        try:
            public_http.request("POST", "https://oauth2.googleapis.com/revoke", data={"token": _decrypt_token(data["refresh"])},
                                accepted_statuses=(200, 400))
        except PublicHTTPError:
            pass  # the local token is removed either way
    _path(user).unlink(missing_ok=True)
    return status(user)


def _token(user, need) -> str:
    from alfred_ai.services import social_login
    from apps.integrations.models import _decrypt_token
    data = _load(user)
    if not data.get("refresh") or not data.get(need):
        raise LibraryError(f"Connect Google {'Contacts' if need == 'contacts' else 'Drive'} in Settings first.")
    client_id, secret = social_login._client("google")
    try:
        token = public_http.request("POST", social_login.PROVIDERS["google"][2], headers={"Accept": "application/json"}, data={
            "grant_type": "refresh_token", "refresh_token": _decrypt_token(data["refresh"]), "client_id": client_id, "client_secret": secret}).json()
    except PublicHTTPError as exc:
        raise LibraryError("Google refused ALFRED's access; connect again in Settings." if exc.code in ("authorization_failed", "api_error")
                           else "Could not reach Google. Try again later.") from None
    if not isinstance(token, dict) or not token.get("access_token"):
        raise LibraryError("Google refused ALFRED's access; connect again in Settings.")
    return token["access_token"]


def _get(token, url, params=None, **options):
    return public_http.request("GET", url, params=params, headers={"Authorization": f"Bearer {token}"}, **options)


def contacts(user, search="") -> list:
    token, found, page = _token(user, "contacts"), [], None
    try:
        while len(found) < 1000:
            body = _get(token, f"{PEOPLE}/people/me/connections", {"personFields": "names,emailAddresses,phoneNumbers,organizations",
                                                                   "pageSize": 500, "sortOrder": "FIRST_NAME_ASCENDING",
                                                                   **({"pageToken": page} if page else {})}).json()
            for person in body.get("connections") or []:
                first = lambda key, field: str(((person.get(key) or [{}])[0]).get(field) or "")
                found.append({"name": first("names", "displayName")[:120], "email": first("emailAddresses", "value")[:200],
                              "phone": first("phoneNumbers", "value")[:40], "organization": first("organizations", "name")[:120]})
            page = body.get("nextPageToken")
            if not page:
                break
    except PublicHTTPError:
        raise LibraryError("Could not read your Google Contacts right now. Try again later.") from None
    words = str(search or "").lower().split()
    return [c for c in found if all(w in " ".join(c.values()).lower() for w in words)][:200]


def drive_files(user, search="") -> list:
    token = _token(user, "drive")
    kinds = " or ".join(f"mimeType='{kind}'" for kind in (*TYPES, GOOGLE_DOC))
    name = re.sub(r"['\\]", "", " ".join(str(search or "").split()))[:100]
    query = f"trashed=false and ({kinds})" + (f" and name contains '{name}'" if name else "")
    try:
        body = _get(token, FILES, {"q": query, "pageSize": 50, "orderBy": "modifiedTime desc",
                                   "fields": "files(id,name,mimeType,size,modifiedTime)"}).json()
    except PublicHTTPError:
        raise LibraryError("Could not read your Google Drive right now. Try again later.") from None
    return [{"id": str(f.get("id")), "name": str(f.get("name") or "")[:200], "type": "pdf" if f.get("mimeType") == GOOGLE_DOC else TYPES.get(f.get("mimeType"), "")[1:],
             "size": int(f.get("size") or 0), "modified": str(f.get("modifiedTime") or "")[:10]}
            for f in body.get("files") or [] if FILE_ID.fullmatch(str(f.get("id") or ""))]


def download(user, file_id) -> tuple[str, str, bytes]:
    """(file name, content type, bytes) of one Drive file the person chose to import; Google Docs come as PDF."""
    if not isinstance(file_id, str) or not FILE_ID.fullmatch(file_id):
        raise LibraryError("Choose a file from the list.")
    token, ident = _token(user, "drive"), quote(file_id, safe="")
    try:
        meta = _get(token, f"{FILES}/{ident}", {"fields": "id,name,mimeType,size"}).json()
        kind = meta.get("mimeType")
        if kind == GOOGLE_DOC:
            url, params, kind = f"{FILES}/{ident}/export", {"mimeType": "application/pdf"}, "application/pdf"
        elif kind in TYPES and int(meta.get("size") or 0) <= MAX_BYTES:
            url, params = f"{FILES}/{ident}", {"alt": "media"}
        else:
            raise LibraryError("ALFRED imports PDFs, pictures, Word, Excel, CSV files and Google Docs up to 20 MB.")
        content = _get(token, url, params, content_types=(kind,), max_bytes=MAX_BYTES).content
    except PublicHTTPError:
        raise LibraryError("Could not download that file from Google Drive. Try again later.") from None
    name = re.sub(r"[^\w .()-]", "_", str(meta.get("name") or "drive-file"))[:150]
    return (name if name.lower().endswith(TYPES[kind]) else name + TYPES[kind]), kind, content
