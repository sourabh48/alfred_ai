"""ALFRED Link L1 (LINK2-001, owner 2026-12-03): the edge boundary in Django, the helper's lifecycle with a stand-in
helper (no Tailscale, no internet), Settings, and the built helper's own refusals. Synthetic data only."""
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.http import HttpResponse
from django.test import RequestFactory, TestCase

from alfred_ai.middleware import EdgeBoundaryMiddleware
from alfred_ai.services import alfred_link

ROOT = Path(__file__).resolve().parents[1]
BUILT = ROOT / "build" / "alfred-link" / "alfred-link.exe"

STAND_IN = textwrap.dedent('''
    import http.server, json, os, sys, threading
    folder, token = os.environ["ALFRED_LINK_DIR"], os.environ["ALFRED_LINK_TOKEN"]
    assert os.environ["TS_NO_LOGS_NO_SUPPORT"] == "true" and os.environ["ALFRED_LINK_UPSTREAM"].startswith("http://127.0.0.1:")
    assert "SECRET_KEY" not in os.environ  # audit 2026-12-22 (S6): the helper received every key ALFRED has
    stubborn = os.environ.get("ALFRED_LINK_TEST_IGNORES_STOP") == "1"
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def reply(self, code, body=b""):
            self.send_response(code); self.end_headers(); self.wfile.write(body)
        def do_GET(self):
            if self.headers.get("Authorization") != "Bearer " + token: return self.reply(403)
            self.reply(200, json.dumps({"state": "Running", "auth_url": "", "address": "https://" + os.environ["ALFRED_LINK_HOSTNAME"] + ".synthetic.ts.net/",
                                        "funnel": True, "funnel_error": "", "log_upload": False}).encode())
        def do_POST(self):
            if self.headers.get("Authorization") != "Bearer " + token: return self.reply(403)
            self.reply(202)
            if not stubborn: threading.Thread(target=server.shutdown).start()
    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    with open(os.path.join(folder, "control.json"), "w") as f: json.dump({"port": server.server_address[1]}, f)
    server.serve_forever()
''')


class EdgeBoundaryTests(TestCase):
    def setUp(self):
        self.seen = {}

        def view(request):
            self.seen = {"remote": request.META["REMOTE_ADDR"], "cookies": dict(request.COOKIES), "edge": request.alfred_edge}
            return HttpResponse("ok")
        self.middleware = EdgeBoundaryMiddleware(view)
        self.factory = RequestFactory()
        secret = patch.dict(os.environ, {alfred_link.SECRET_ENV: "synthetic-boot-secret"})
        secret.start()
        self.addCleanup(secret.stop)

    def call(self, path, **headers):
        request = self.factory.get(path, REMOTE_ADDR="127.0.0.1", HTTP_COOKIE="sessionid=pc-session", **headers)
        return self.middleware(request)

    def test_requests_without_edge_headers_are_untouched(self):
        self.assertEqual(self.call("/settings/", HTTP_X_ALFRED_QUESTION="what%20is%20this").status_code, 200)
        self.assertEqual(self.seen, {"remote": "127.0.0.1", "cookies": {"sessionid": "pc-session"}, "edge": False})

    def test_edge_requests_need_the_boot_secret_and_never_pass_for_this_pc(self):
        self.assertEqual(self.call("/m/", HTTP_X_ALFRED_EDGE="funnel").status_code, 403)
        self.assertEqual(self.call("/settings/", HTTP_X_ALFRED_CLIENT_IP="8.8.4.4").status_code, 403)
        self.assertEqual(self.call("/m/", HTTP_X_ALFRED_EDGE_SECRET="guess").status_code, 403)
        edge = {"HTTP_X_ALFRED_EDGE": "funnel", "HTTP_X_ALFRED_EDGE_SECRET": "synthetic-boot-secret"}
        self.assertEqual(self.call("/m/", HTTP_X_ALFRED_CLIENT_IP="8.8.4.4", **edge).status_code, 200)
        self.assertEqual(self.seen, {"remote": "8.8.4.4", "cookies": {}, "edge": True})
        for spoofed in ("127.0.0.1", "192.168.1.20", "::1", "203.0.113.9", "not-an-ip", ""):
            self.call("/m/", HTTP_X_ALFRED_CLIENT_IP=spoofed, **edge)
            self.assertEqual(self.seen["remote"], EdgeBoundaryMiddleware.NOT_LOCAL, spoofed)
        for path in ("/", "/settings/", "/admin/", "/api/settings/remote-access/", "/static/js/app.js", "/m/../settings/", "/webhooks/whatsapp/"):
            self.seen = {}
            self.assertEqual(self.call(path, **edge).status_code, 404, path)
            self.assertEqual(self.seen, {}, path)
        with patch.dict(os.environ, {alfred_link.SECRET_ENV: ""}):
            self.assertEqual(self.call("/m/", **edge).status_code, 403)  # ALFRED Link off: nothing passes as the edge

    def test_full_stack_phone_page_is_public_and_settings_are_not_reachable_through_the_edge(self):
        edge = {"HTTP_X_ALFRED_EDGE": "funnel", "HTTP_X_ALFRED_EDGE_SECRET": "synthetic-boot-secret", "HTTP_X_ALFRED_CLIENT_IP": "203.0.113.9"}
        page = self.client.get("/m/", **edge)
        self.assertEqual(page.status_code, 200)
        self.assertIn("This phone reaches ALFRED on your PC through ALFRED Link", page.content.decode())
        self.assertEqual(self.client.get("/api/settings/remote-access/", **edge).status_code, 404)
        self.assertEqual(self.client.post("/api/settings/remote-access/", "{}", content_type="application/json", **edge).status_code, 404)


class LifecycleTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory(prefix="alfred-link-synthetic-")
        self.addCleanup(folder.cleanup)
        script = Path(folder.name) / "stand_in.py"
        script.write_text(STAND_IN, encoding="utf-8")
        environment = patch.dict(os.environ, {"ALFRED_DATA_DIR": folder.name, "SECRET_KEY": "synthetic", "ALFRED_LINK_COMMAND": json.dumps([getattr(sys, "_base_executable", sys.executable), "-I", str(script)])})
        # the real interpreter: a Windows venv python.exe is a launcher whose child survives a kill and keeps the log open
        environment.start()
        self.addCleanup(environment.stop)
        self.addCleanup(alfred_link.stop)
        users = get_user_model().objects
        self.owner = users.create_superuser("synthetic-link-owner", "owner@example.invalid", "unused-synthetic-pass-1")

    def test_on_starts_the_helper_and_off_stops_it_and_the_edge_secret(self):
        started = alfred_link.set_on(True, 8000)
        self.assertTrue(started["running"] and started["answering"] and started["funnel"])
        self.assertRegex(started["address"], r"^https://alfred-[a-z0-9]{4}\.synthetic\.ts\.net/$")
        self.assertIs(started["log_upload"], False)
        self.assertTrue(os.environ.get(alfred_link.SECRET_ENV))
        process = alfred_link._run["process"]
        stopped = alfred_link.set_on(False)
        self.assertIsNotNone(process.poll())
        self.assertFalse(stopped["running"] or stopped["on"] or stopped["address"])
        self.assertNotIn(alfred_link.SECRET_ENV, os.environ)
        self.assertEqual(alfred_link.hostname(), alfred_link.hostname())  # kept across restarts

    def test_a_helper_that_ignores_stop_is_killed(self):
        with patch.dict(os.environ, {"ALFRED_LINK_TEST_IGNORES_STOP": "1"}), patch.object(alfred_link, "STOP_SECONDS", 1):
            alfred_link.set_on(True, 8000)
            process = alfred_link._run["process"]
            alfred_link.set_on(False)
        self.assertIsNotNone(process.poll())

    def test_boot_starts_only_when_turned_on(self):
        alfred_link.boot(8000)
        self.assertFalse(alfred_link.running())
        alfred_link.set_on(True, 8000)
        alfred_link.stop()
        alfred_link.boot(8000)
        self.assertTrue(alfred_link.running())

    def test_settings_api_is_for_the_pc_manager_and_says_when_the_build_lacks_it(self):
        self.client.force_login(self.owner)
        with patch("alfred_ai.services.online_services.can_manage", return_value=False):
            self.assertEqual(self.client.post("/api/settings/remote-access/", {"on": True}, content_type="application/json").status_code, 403)
        with patch.dict(os.environ, {"ALFRED_LINK_COMMAND": json.dumps([str(Path(os.environ["ALFRED_DATA_DIR"]) / "missing.exe")])}):
            response = self.client.post("/api/settings/remote-access/", {"on": True}, content_type="application/json")
            self.assertEqual((response.status_code, response.json()["detail"]), (400, "This ALFRED build does not include ALFRED Link."))
            self.assertFalse(self.client.get("/api/settings/remote-access/").json()["included"])

    def test_tailscale_state_is_not_in_backups(self):
        from scripts import release_recovery
        self.assertFalse([group for group in release_recovery.GROUPS if "alfred-link" in group or group == "artifacts"])


@skipUnless(BUILT.is_file(), "build/alfred-link/alfred-link.exe not built (scripts/build_alfred_link.py needs Go)")
class BuiltHelperTests(TestCase):
    def run_helper(self, **extra):
        environment = {key: value for key, value in os.environ.items() if not key.startswith(("ALFRED_LINK_", "TS_"))}
        return subprocess.run([str(BUILT)], env={**environment, **extra}, capture_output=True, text=True, timeout=30)

    def test_refuses_to_run_with_log_upload_possible_or_a_non_local_upstream(self):
        base = {"ALFRED_LINK_DIR": "unused", "ALFRED_LINK_TOKEN": "t", "ALFRED_LINK_EDGE_SECRET": "s", "ALFRED_LINK_HOSTNAME": "alfred-test"}
        result = self.run_helper(**base, ALFRED_LINK_UPSTREAM="http://127.0.0.1:1")
        self.assertEqual((result.returncode, result.stderr.strip()), (1, "TS_NO_LOGS_NO_SUPPORT=true is required"))
        result = self.run_helper(**base, ALFRED_LINK_UPSTREAM="http://example.com:1", TS_NO_LOGS_NO_SUPPORT="true")
        self.assertEqual((result.returncode, result.stderr.strip()), (1, "ALFRED_LINK_UPSTREAM must be http://127.0.0.1:<port>"))
