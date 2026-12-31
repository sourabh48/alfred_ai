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
RELEASE = {"tag_name": "v2.0.0", "html_url": "https://github.com/sourabh48/alfred_ai/releases/tag/v2.0.0", "published_at": "2026-12-01T10:00:00Z", "draft": False, "prerelease": False}


def github(status="ahead", release=RELEASE, releases=None):
    def respond(method, url, **kwargs):
        assert method == "GET" and url.startswith("https://api.github.com/repos/sourabh48/alfred_ai/"), url
        body = ([release] if releases is None else releases) if url.endswith("/releases?per_page=10") else {"status": status}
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
                         ["/releases?per_page=10", f"/compare/{BUILD}...v2.0.0"])  # only release metadata, never an asset
        for status, state in (("identical", "current"), ("behind", "current"), ("diverged", "diverged"), ("odd", "unknown")):
            with self.subTest(status=status):
                self.assertEqual(self.ask(github(status))[0]["state"], state)
        with patch("alfred_ai.services.public_http.request") as again:
            self.client.get(URL)
        again.assert_not_called()  # cached for six hours

    def test_a_build_github_does_not_know_is_not_called_an_unreadable_list(self):
        def respond(method, url, **kwargs):
            if "/compare/" in url:
                raise PublicHTTPError("api_error", status=404)
            return github()(method, url, **kwargs)
        body, _ = self.ask(respond)
        self.assertEqual((body["state"], body["release"]), ("unknown", "v2.0.0"))
        self.assertIn("could not compare it with this build", body["text"])

    def test_the_newest_release_is_taken_even_when_it_is_a_preview_and_drafts_are_left_out(self):
        page = "https://github.com/sourabh48/alfred_ai/releases/tag/"
        preview = {"tag_name": "v2.1.0-preview.1", "html_url": page + "v2.1.0-preview.1", "published_at": "2026-12-20T10:00:00Z", "draft": False, "prerelease": True}
        draft = {**preview, "tag_name": "v9.0.0", "html_url": page + "v9.0.0", "published_at": None, "draft": True}
        body, _ = self.ask(github(releases=[draft, RELEASE, preview]))
        self.assertEqual((body["state"], body["release"], body["preview"]), ("newer", "v2.1.0-preview.1", True))
        self.assertIn("A newer preview release, v2.1.0-preview.1", body["text"])
        self.assertIn("latest release (v2.0.0)", self.ask(github("behind"))[0]["text"])  # a full release is not called a preview
        self.assertEqual(self.ask(github(releases=[draft]))[0]["state"], "none")

    def test_failures_and_odd_replies_change_nothing(self):
        def down(*args, **kwargs):
            raise PublicHTTPError("network_error")
        self.assertIn("could not be reached", self.ask(down)[0]["text"])
        for release in ({"tag_name": "<script>", "html_url": RELEASE["html_url"]}, {"tag_name": "v2.0.0", "html_url": "https://evil.example/x"}):
            with self.subTest(release=release):
                body = self.ask(github(release={**RELEASE, **release}))[0]
                self.assertEqual(body["state"], "failed")
                self.assertIn("GitHub answered", body["text"])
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
