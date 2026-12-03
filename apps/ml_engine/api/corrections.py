"""APP2-015: thumbs up/down and "that's wrong, it's X" on answers; the person's own list with undo, on this PC."""
from rest_framework.response import Response

from .memory import MemoryAPI, memory_store
from ..services import brain


class CorrectionsAPI(MemoryAPI):
    def get(self, request):
        items = [{key: item.get(key) for key in ("id", "created", "question", "answer", "verdict", "correction")}
                 for item in brain.corrections(request.user, store=memory_store())]
        return Response({"items": items})

    def post(self, request):
        return Response(brain.give_feedback(request.user, request.data if isinstance(request.data, dict) else None,
                                            store=memory_store()))


class CorrectionDetailAPI(MemoryAPI):
    def delete(self, request, identity):
        removed = brain.undo_correction(request.user, identity, store=memory_store())
        return Response({"removed": removed}, status=200 if removed else 404)
