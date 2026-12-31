"""ASSIST2-015: weather and news for Home, read when the person opens that section; each part fails on its own."""
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from alfred_ai.services import daily_digest


@method_decorator(never_cache, name="dispatch")
class DailyDigestAPI(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        # ?part=weather: the Command Centre's hero shows only the weather, so it asks Google News for nothing.
        if request.query_params.get("part") == "weather":
            return Response({"weather": daily_digest.weather(request.user)})
        return Response({"weather": daily_digest.weather(request.user), "warnings": daily_digest.warnings(request.user), "news": daily_digest.news()})


@method_decorator(never_cache, name="dispatch")
class UpdateCheckAPI(APIView):
    """ASSIST2-016: read only; the answer is cached for six hours and nothing is downloaded or installed."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from alfred_ai.services import update_check
        return Response(update_check.check())


@method_decorator(never_cache, name="dispatch")
class BriefingAPI(APIView):
    """ASSIST2-014: the words Home's "Read my briefing" speaks, for hands-free "Good morning". Read only."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from alfred_ai.views import briefing_text
        return Response({"text": briefing_text(request.user)})
