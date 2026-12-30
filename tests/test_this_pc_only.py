"""SEC-01 and SEC-03 (audit 2026-12-30): a signed-in session on another home device cannot start programs on this PC,
let a phone, agent or chat in, or touch the backup key and start-up. On this PC the same requests still work."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

PHONE = "192.168.77.12"
GRANTS = [
    ("/api/ai/mcp-servers/", {"action": "add", "name": "Synthetic", "command": "synthetic-program.exe", "args": []}),
    ("/api/ai/mcp-servers/", {"action": "ask", "id": "x", "tool": "x", "arguments": {}, "question": "x", "consent": True}),
    ("/api/settings/mobile-devices/", {"action": "pair"}),
    ("/api/settings/mobile-devices/", {"action": "approve", "ticket": "x"}),
    ("/api/settings/agent-links/", {"action": "create"}),
    ("/api/settings/telegram/", {"action": "code"}),
    ("/api/settings/backup-key/", {"action": "make", "passphrase": "four synthetic words", "repeat": "four synthetic words"}),
    ("/api/settings/backup-key/", {"action": "turn_off"}),
    ("/api/settings/windows-startup/", {"on": True, "open_browser": False}),
    ("/api/settings/remote-access/", {"on": True}),
]


class ThisPCOnlyTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-this-pc-synthetic-")))
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": str(self.root)}))
        self.manager = get_user_model().objects.create_superuser("synthetic-pc-manager", password="unused-synthetic-pass-1")
        self.client.force_login(self.manager)

    def post(self, url, body, address):
        return self.client.post(url, json.dumps(body), content_type="application/json", REMOTE_ADDR=address)

    def test_another_home_device_cannot_grant_access_or_start_programs(self):
        with patch("apps.ml_engine.services.mcp_client.subprocess.Popen", side_effect=AssertionError("a program was started")):
            for url, body in GRANTS:
                with self.subTest(url=url, action=body.get("action")):
                    response = self.post(url, body, PHONE)
                    self.assertEqual(response.status_code, 403, response.content)
                    self.assertIn("on the PC that runs ALFRED", response.json()["detail"])
        self.assertFalse(list(self.root.rglob("*.key")) + list(self.root.rglob("*mcp*")), "nothing was saved")

    def test_listing_a_server_s_tools_from_another_device_starts_nothing(self):
        with patch("apps.ml_engine.services.mcp_client.read_only_tools", side_effect=AssertionError("a program was started")):
            listed = self.client.get("/api/ai/mcp-servers/", {"server": "x"}, REMOTE_ADDR=PHONE)
        self.assertEqual((listed.status_code, listed.json()), (200, {"can_manage": False, "servers": []}))

    def test_the_google_backup_key_step_starts_only_on_this_pc(self):
        self.client.get("/auth/google/start/?purpose=backupkey&mode=save", REMOTE_ADDR=PHONE)
        self.assertIn("on the PC that runs ALFRED", self.client.session["alfred_backup_key_error"])

    def test_this_pc_and_taking_access_away_still_work(self):
        self.assertEqual(self.post("/api/settings/agent-links/", {"action": "create"}, "127.0.0.1").status_code, 200)
        self.assertEqual(self.post("/api/settings/mobile-devices/", {"action": "pair"}, "127.0.0.1").status_code == 403, False)
        for url, body in (("/api/settings/agent-links/", {"action": "revoke"}), ("/api/settings/telegram/", {"action": "unlink"})):
            self.assertEqual(self.post(url, body, PHONE).status_code, 200, url)
        with patch("alfred_ai.services.native_web.lan_addresses", return_value=[PHONE]):  # this PC, opened by its home address
            self.assertEqual(self.post("/api/settings/agent-links/", {"action": "create"}, PHONE).status_code, 200)
