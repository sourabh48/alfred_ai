"""Smart home: each person connects their own Home Assistant on the home network. GET says whether it is connected and
lists its devices; POST connects (address + long-lived token) or disconnects. Switching happens only through approved
action cards (assistant_actions), never here."""
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from ..services import home_control


@method_decorator(never_cache, name="dispatch")
class HomeAssistantAPI(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        saved = home_control.connection(request.user)
        if not saved:
            return Response({"connected": False, "devices": []})
        try:
            return Response({"connected": True, "url": saved["url"], "devices": home_control.devices(request.user)})
        except home_control.HomeError as error:
            return Response({"connected": True, "url": saved["url"], "devices": [], "detail": str(error)})

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        shapes = {"connect": {"action", "url", "token"}, "disconnect": {"action"}}
        if str(data.get("action")) not in shapes or set(data) != shapes[data["action"]]:
            return Response({"detail": "Choose connect (with address and token) or disconnect."}, status=400)
        if data["action"] == "disconnect":
            home_control.disconnect(request.user)
            return self.get(request)
        try:
            home_control.connect(request.user, data["url"], data["token"])
        except home_control.HomeError as error:
            return Response({"detail": str(error)}, status=400)
        return self.get(request)
