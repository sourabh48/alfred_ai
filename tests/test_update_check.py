"""ASSIST2-016: the update check only reads GitHub's public release data and compares it with this build's commit."""
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from alfred_ai.services import update_check
from alfred_ai.services.public_http import PublicHTTPError, PublicResponse

URL = "/api/ai/update-check/"
READ_COMMIT = update_check.current_commit  # the real reader, before setUp replaces it
BUILD = "a" * 40
RELEASE = {"tag_name": "v2.0.0", "html_url": "https://github.com/sourabh48/alfred_ai/releases/tag/v2.0.0", "published_at": "2026-12-01T10:00:00Z"}


def github(status="ahead", release=RELEASE):
    def respond(method, url, **kwargs):
        assert method == "GET" and url.startswith("https://api.github.com/repos/sourabh48/alfred_ai/"), url
        body = release if url.endswith("/releases/latest") else {"status": status}
        return PublicResponse(json.dumps(body).encode(), "application/json")
    return respond


class UpdateCheckTests(TestCase):
    def setUp(self):
        cache.delete("alfred:update-check")
        self.client.force_login(get_user_model().objects.create_user("synthetic-update"))
        self.enterContext(patch.object(update_check, "current_commit", return_value=BUILD))

    def ask(self, respond):
        cache.delete("alfred:update-check")
        with patch("alfred_ai.services.public_http.request", side_effect=respond) as request:
            body = self.client.get(URL).json()
        return body, request

    def test_states_from_githubs_comparison_and_nothing_is_downloaded(self):
        body, request = self.ask(github("ahead"))
        self.assertEqual((body["state"], body["release"], body["current"], body["installs_nothing"]), ("newer", "v2.0.0", "aaaaaaa", True))
        self.assertIn("does not download or install", body["text"])
        self.assertEqual([call.args[1].rsplit("/repos/sourabh48/alfred_ai", 1)[1] for call in request.call_args_list],
                         ["/releases/latest", f"/compare/{BUILD}...v2.0.0"])  # only release metadata, never an asset
        for status, state in (("identical", "current"), ("behind", "current"), ("diverged", "diverged"), ("odd", "unknown")):
            with self.subTest(status=status):
                self.assertEqual(self.ask(github(status))[0]["state"], state)
        with patch("alfred_ai.services.public_http.request") as again:
            self.client.get(URL)
        again.assert_not_called()  # cached for six hours

    def test_failures_and_odd_replies_change_nothing(self):
        def down(*args, **kwargs):
            raise PublicHTTPError("synthetic outage")
        self.assertEqual(self.ask(down)[0]["state"], "failed")
        for release in ({"tag_name": "<script>", "html_url": RELEASE["html_url"]}, {"tag_name": "v2.0.0", "html_url": "https://evil.example/x"}):
            with self.subTest(release=release):
                self.assertEqual(self.ask(github(release=release))[0]["state"], "failed")
        with patch.object(update_check, "current_commit", return_value=None):
            body, request = self.ask(github())
        self.assertEqual((body["state"], request.call_count), ("unknown", 1))
        self.client.logout()
        self.assertIn(self.client.get(URL).status_code, (401, 403))

    def test_this_builds_commit_comes_from_the_installed_provenance_file(self):
        with TemporaryDirectory() as folder:
            (Path(folder) / "build-provenance.json").write_text(json.dumps({"source_commit": BUILD}), encoding="utf-8")
            with patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", str(Path(folder) / "ALFRED.exe")):
                self.assertEqual(READ_COMMIT(), BUILD)
                (Path(folder) / "build-provenance.json").write_text(json.dumps({"source_commit": "not-a-commit"}), encoding="utf-8")
                self.assertIsNone(READ_COMMIT())
