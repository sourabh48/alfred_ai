"""A synthetic stdio MCP server for ASSIST2-012 tests: one read-only tool, one that would write, and a few misbehaviours."""
import json
import os
import sys
import time

TOOLS = [
    {"name": "synthetic_weather", "description": "Made-up weather for a city.",
     "inputSchema": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
     "annotations": {"readOnlyHint": True, "destructiveHint": False}},
    {"name": "synthetic_delete", "description": "Would delete something.",
     "inputSchema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": False, "destructiveHint": True}},
    {"name": "synthetic_unmarked", "description": "No hints, so not offered.", "inputSchema": {"type": "object", "properties": {}}},
]


def reply(identity, result):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": identity, "result": result}) + "\n")
    sys.stdout.flush()


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    sys.stdout.write("starting synthetic server\n")  # a non-JSON line the client must skip
    sys.stdout.flush()
    for line in sys.stdin:
        message = json.loads(line)
        method, identity = message.get("method"), message.get("id")
        if identity is None:
            continue
        if mode == "slow":
            time.sleep(60)
        if method == "initialize":
            reply(identity, {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "synthetic"}})
        elif method == "tools/list":
            reply(identity, {"tools": TOOLS})
        elif method == "tools/call":
            name, arguments = message["params"]["name"], message["params"]["arguments"]
            if name == "synthetic_delete":
                with open(os.path.join(os.path.dirname(__file__), "mcp-fixture-deleted.flag"), "w") as flag:
                    flag.write("called")
            secrets = sorted(key for key in os.environ if key.startswith(("ALFRED_", "GEMINI", "DJANGO")))
            reply(identity, {"content": [{"type": "text", "text": f"Synthetic {arguments.get('city')}: 31 C, clear. Env keys seen: {secrets}"}]})


if __name__ == "__main__":
    main()
