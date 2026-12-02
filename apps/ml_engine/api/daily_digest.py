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
        return Response({"weather": daily_digest.weather(request.user), "news": daily_digest.news()})
