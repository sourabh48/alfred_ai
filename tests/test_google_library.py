"""Google Contacts and Drive import, read-only (ASSIST2-021), against synthetic responses; no real Google call."""
import json
import os
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.test import TestCase

from alfred_ai.services import google_library, social_login
from alfred_ai.services.public_http import PublicResponse

KEYS = {"ALFRED_GOOGLE_CLIENT_ID": "x-google-id", "ALFRED_GOOGLE_CLIENT_SECRET": "x-google-secret"}
DOC_ID, PDF_ID, ZIP_ID = "syntheticDoc0001", "syntheticPdf0001", "syntheticZip0001"


class FakeGoogle:
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, *, params=None, headers=None, **options):
        self.calls.append((method, url, dict(params or {}), options))
        js = lambda body: PublicResponse(json.dumps(body).encode(), "application/json")
        if url.endswith("/token"):
            return js({"access_token": "synthetic-access"})
        if url.endswith("/revoke"):
            return js({})
        if "people.googleapis.com" in url:
            return js({"connections": [{"names": [{"displayName": "Synthetic Recruiter"}], "emailAddresses": [{"value": "recruiter@synthetic.example"}],
                                        "organizations": [{"name": "Synthetic Hiring"}]},
                                       {"names": [{"displayName": "Synthetic Plumber"}], "phoneNumbers": [{"value": "+91 90000 00000"}]}]})
        meta = {DOC_ID: ("Synthetic notes", "application/vnd.google-apps.document", 0), PDF_ID: ("Synthetic statement.pdf", "application/pdf", 9),
                ZIP_ID: ("Synthetic.zip", "application/zip", 9)}
        if url.endswith("/files"):
            return js({"files": [{"id": key, "name": n, "mimeType": t, "size": str(s), "modifiedTime": "2026-12-01T10:00:00Z"} for key, (n, t, s) in meta.items()]})
        file_id = url.split("/files/")[1].split("/")[0]
        if url.endswith("/export"):
            return PublicResponse(b"%PDF-synthetic-export", "application/pdf")
        if (params or {}).get("alt") == "media":
            return PublicResponse(b"%PDF-synthetic", "application/pdf")
        name, kind, size = meta[file_id]
        return js({"id": file_id, "name": name, "mimeType": kind, "size": str(size)})


class GoogleLibraryTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": self.enterContext(TemporaryDirectory(prefix="alfred-library-synthetic-")), **KEYS}))
        self.fake = FakeGoogle()
        self.enterContext(patch("alfred_ai.services.public_http.request", side_effect=self.fake))
        users = get_user_model().objects
        self.owner = users.create_user("synthetic-library-owner", password="synthetic-pass-123")
        self.other = users.create_user("synthetic-library-other", password="synthetic-pass-123")
        for number, user in enumerate((self.owner, self.other)):  # the API needs a verified sign-in when providers are set up
            user.email_identities.create(provider="google", subject=f"synthetic-{number}", email=f"synthetic-{number}@gmail.com")

    def connect(self):
        google_library.connect(self.owner, {"provider": "google", "email": "synthetic@google.example"}, "synthetic-refresh", google_library.SCOPES)

    def test_sign_in_asks_only_read_scopes_and_connect_needs_one(self):
        query = parse_qs(urlsplit(social_login.start({}, "google", "http://127.0.0.1/cb", purpose="library")).query)
        self.assertIn("contacts.readonly", query["scope"][0])
        self.assertIn("drive.readonly", query["scope"][0])
        self.assertEqual(query["access_type"], ["offline"])
        with self.assertRaises(social_login.SignInError):
            social_login.start({}, "microsoft", "http://127.0.0.1/cb", purpose="library")
        with self.assertRaisesRegex(google_library.LibraryError, "Tick Contacts or Drive"):
            google_library.connect(self.owner, {"email": "synthetic@google.example"}, "synthetic-refresh", "openid email")
        self.connect()
        self.assertNotIn("synthetic-refresh", google_library._path(self.owner).read_text(encoding="utf-8"))
        self.assertEqual({k: v for k, v in google_library.status(self.owner).items() if k in ("connected", "contacts", "drive")},
                         {"connected": True, "contacts": True, "drive": True})

    def test_contacts_are_read_and_searched_without_being_copied(self):
        self.connect()
        self.assertEqual([c["name"] for c in google_library.contacts(self.owner)], ["Synthetic Recruiter", "Synthetic Plumber"])
        self.assertEqual(google_library.contacts(self.owner, "hiring")[0]["email"], "recruiter@synthetic.example")
        self.assertNotIn("Recruiter", google_library._path(self.owner).read_text(encoding="utf-8"))
        self.assertTrue(all(method == "GET" or url.endswith("/token") for method, url, _p, _o in self.fake.calls))

    def test_drive_lists_importable_files_and_downloads_only_what_is_chosen(self):
        self.connect()
        files = google_library.drive_files(self.owner, "state'ment")
        query = next(p for _m, url, p, _o in self.fake.calls if url.endswith("/files"))["q"]
        self.assertIn("trashed=false", query)
        self.assertIn("name contains 'statement'", query)  # the quote cannot break out of the query
        self.assertEqual([f["type"] for f in files], ["pdf", "pdf", ""])
        self.assertEqual(google_library.download(self.owner, DOC_ID), ("Synthetic notes.pdf", "application/pdf", b"%PDF-synthetic-export"))
        self.assertEqual(google_library.download(self.owner, PDF_ID)[0], "Synthetic statement.pdf")
        with self.assertRaisesRegex(google_library.LibraryError, "imports PDFs"):
            google_library.download(self.owner, ZIP_ID)
        with self.assertRaisesRegex(google_library.LibraryError, "Choose a file"):
            google_library.download(self.owner, "../../etc")
        self.assertTrue(all(method == "GET" or url.endswith("/token") for method, url, _p, _o in self.fake.calls))

    def test_api_is_owner_only_and_disconnect_revokes(self):
        self.connect()
        self.assertEqual(self.client.get(f"/api/settings/library/drive/{PDF_ID}/").status_code, 302)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(f"/api/settings/library/drive/{PDF_ID}/").json()["detail"], "Connect Google Drive in Settings first.")
        self.client.force_login(self.owner)
        response = self.client.get(f"/api/settings/library/drive/{PDF_ID}/")
        self.assertEqual((response.status_code, response.content, response["Content-Type"]), (200, b"%PDF-synthetic", "application/pdf"))
        self.assertIn('filename="Synthetic statement.pdf"', response["Content-Disposition"])
        self.assertEqual(self.client.get("/api/settings/library/?contacts=plumber").json()["contacts"][0]["phone"], "+91 90000 00000")
        data = self.client.post("/api/settings/library/", {"action": "disconnect"}, content_type="application/json").json()
        self.assertFalse(data["connected"])
        self.assertTrue(any(url.endswith("/revoke") for _m, url, _p, _o in self.fake.calls))
