"""ASSIST2-012: the manager's local MCP servers. GET lists them (and, with ?server=<id>, their read-only tools);
POST adds, removes or asks with one tool. Only the person who manages ALFRED can use them, and only on this PC, because
a server is a program on this PC that may read its files."""
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from alfred_ai.services.native_web import PC_ONLY, elsewhere
from alfred_ai.services.online_services import can_manage
from ..services import mcp_client
from ..services.local_embeddings import EmbeddingUnavailable


def _public(identity, server):
    return {"id": identity, "name": server["name"], "command": server["command"], "args": server["args"]}


@method_decorator(never_cache, name="dispatch")
class MCPServersAPI(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if elsewhere(request) or not can_manage(request.user):
            return Response({"can_manage": False, "servers": []})
        listed = mcp_client.servers()
        payload = {"can_manage": True, "servers": [_public(key, value) for key, value in listed.items()]}
        identity = request.query_params.get("server")
        if identity:
            if identity not in listed:
                return Response({"detail": "Choose one of the added servers."}, status=400)
            try:
                payload["tools"] = mcp_client.read_only_tools(listed[identity])
            except mcp_client.MCPError as error:
                return Response({"detail": str(error)}, status=502)
        return Response(payload)

    def post(self, request):
        if elsewhere(request):
            return Response({"detail": PC_ONLY}, status=403)
        if not can_manage(request.user):
            return Response({"detail": "Only the person who manages ALFRED on this PC can use local MCP servers."}, status=403)
        data = request.data if isinstance(request.data, dict) else {}
        shapes = {"add": {"action", "name", "command", "args"}, "remove": {"action", "id"},
                  "ask": {"action", "id", "tool", "arguments", "question", "consent"}}
        if data.get("action") not in shapes or set(data) != shapes[data["action"]]:
            return Response({"detail": "Choose add, remove or ask with only its fields."}, status=400)
        try:
            if data["action"] == "add":
                mcp_client.add(data["name"], data["command"], data["args"])
            elif data["action"] == "remove":
                mcp_client.remove(data["id"])
            else:
                if data["consent"] is not True:
                    return Response({"detail": "Pick the tool for this question first."}, status=400)
                return Response(mcp_client.answer(request.user, data["id"], data["tool"], data["arguments"], data["question"]))
        except mcp_client.MCPError as error:
            return Response({"detail": str(error)}, status=400)
        except EmbeddingUnavailable:
            return Response({"detail": "The local AI on this PC is not answering."}, status=503)
        return self.get(request)
