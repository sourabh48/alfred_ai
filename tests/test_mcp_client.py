"""ASSIST2-012: owner-added local MCP servers give only read-only tools, run on explicit consent and see none of ALFRED's keys."""
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.ml_engine.services import mcp_client

FIXTURE = str(Path(__file__).with_name("mcp_server_fixture.py"))
URL = "/api/ai/mcp-servers/"


class MCPClientTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-mcp-synthetic-")))
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": str(self.root), "ALFRED_SYNTHETIC_SECRET": "x"}))
        users = get_user_model().objects
        self.manager = users.create_superuser("synthetic-mcp-manager", password="unused-synthetic-pass-1")
        self.other = users.create_user("synthetic-mcp-other", password="unused-synthetic-pass-1")
        self.client.force_login(self.manager)
        self.flag = Path(FIXTURE).with_name("mcp-fixture-deleted.flag")
        self.addCleanup(lambda: self.flag.unlink(missing_ok=True))

    def post(self, **data):
        return self.client.post(URL, data, content_type="application/json")

    def add(self, *args):
        response = self.post(action="add", name="Synthetic weather", command=sys.executable, args=[FIXTURE, *args])
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["servers"][-1]["id"]

    def test_only_read_only_tools_are_offered(self):
        identity = self.add()
        tools = self.client.get(URL, {"server": identity}).json()["tools"]
        self.assertEqual([tool["name"] for tool in tools], ["synthetic_weather"])
        self.assertEqual(tools[0]["fields"], [{"name": "city", "type": "string", "required": True}])

    def test_a_question_runs_the_picked_tool_once_with_no_alfred_keys_and_the_local_model_answers(self):
        identity = self.add()
        local = Mock(model="synthetic-model")
        local.reason.return_value = "It is clear in Pune [mcp-synthetic_weather]."
        with patch("apps.ml_engine.services.hybrid_intelligence.OllamaReasoner", return_value=local):
            refused = self.post(action="ask", id=identity, tool="synthetic_weather", arguments={"city": "Pune"}, question="Weather?", consent=False)
            response = self.post(action="ask", id=identity, tool="synthetic_weather", arguments={"city": "Pune"}, question="Weather?", consent=True)
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(response.status_code, 200, response.content)
        source = response.json()["sources"][0]
        self.assertEqual(source["classification"], "mcp_tool_result")
        self.assertIn("Synthetic Pune: 31 C", source["data"]["result"])
        self.assertIn("Env keys seen: []", source["data"]["result"])  # ALFRED's settings and keys never reach the server
        self.assertEqual(local.reason.call_count, 1)

    def test_write_tools_never_run_even_when_named(self):
        identity = self.add()
        response = self.post(action="ask", id=identity, tool="synthetic_delete", arguments={}, question="Do it", consent=True)
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.flag.exists())

    def test_slow_servers_are_stopped_and_bad_entries_refused(self):
        slow = mcp_client.add("Slow", sys.executable, [FIXTURE, "slow"])
        with patch.object(mcp_client, "TIMEOUT", 2), self.assertRaises(mcp_client.MCPError):
            mcp_client.read_only_tools(slow)
        for name, command, args in (("Bad", "python", []), ("Bad", sys.executable, ["https://example.invalid/mcp"]),
                                    ("", sys.executable, []), ("Bad", sys.executable, ["x"] * 21)):
            with self.subTest(command=command, args=args[:1]):
                self.assertEqual(self.post(action="add", name=name, command=command, args=args).status_code, 400)

    def test_only_the_manager_can_see_add_or_use_servers(self):
        identity = self.add()
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(URL).json(), {"can_manage": False, "servers": []})
        self.assertEqual(self.post(action="add", name="X", command=sys.executable, args=[]).status_code, 403)
        self.assertEqual(self.post(action="ask", id=identity, tool="synthetic_weather", arguments={"city": "Pune"},
                                   question="Weather?", consent=True).status_code, 403)
        self.client.force_login(self.manager)
        self.assertEqual(self.post(action="remove", id=identity).json()["servers"], [])
