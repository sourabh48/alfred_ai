"""Research runs (Research Intelligence R3): start, list, read and cancel the signed-in person's own runs only."""
from django.db import DatabaseError
from django.http import HttpResponse
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.ml_engine.models import ResearchRun
from ..services.research import runner
from ..services.web_lookup import PrivateQuestion



def _busy():
    return Response({"detail": "Research is unavailable right now. Try again shortly."}, status=503)


@method_decorator(never_cache, name="dispatch")
class ResearchRunsAPI(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        runs = ResearchRun.objects.filter(user=request.user)[:20]
        return Response({"runs": [runner.payload(run, full=False) for run in runs]})

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else None
        if data is None or set(data) - {"question", "limits"} or "question" not in data:
            return Response({"detail": "Send a question and, if you want, research limits."}, status=400)
        try:
            run = runner.start(request.user, data["question"], data.get("limits"))
        except PrivateQuestion as error:
            return Response({"detail": str(error)}, status=400)
        except runner.TooManyRuns as error:
            return Response({"detail": str(error)}, status=429)
        except ValueError as error:
            return Response({"detail": str(error)}, status=400)
        except DatabaseError:
            return _busy()
        return Response({"run": runner.payload(run)}, status=202)


@method_decorator(never_cache, name="dispatch")
class ResearchRunAPI(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, run_id):
        run = ResearchRun.objects.filter(pk=run_id, user=request.user).first()
        if run is None:
            return Response({"detail": "Research run not found."}, status=404)
        return Response({"run": runner.payload(run)})

    def post(self, request, run_id):
        if not isinstance(request.data, dict) or set(request.data) != {"operation"} or request.data["operation"] != "cancel":
            return Response({"detail": "The only operation is cancel. To check again, start the question again."}, status=400)
        try:
            stopped = runner.cancel(request.user, run_id)
        except DatabaseError:
            return _busy()
        if not stopped and not ResearchRun.objects.filter(pk=run_id, user=request.user).exists():
            return Response({"detail": "Research run not found."}, status=404)
        return Response({"run": runner.payload(ResearchRun.objects.get(pk=run_id)), "cancel_requested": stopped})


@method_decorator(never_cache, name="dispatch")
class ResearchExportAPI(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, run_id):
        run = ResearchRun.objects.filter(pk=run_id, user=request.user).first()
        if run is None:
            return Response({"detail": "Research run not found."}, status=404)
        response = HttpResponse(runner.markdown(run), content_type="text/markdown; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="alfred-research-{run.pk}.md"'
        return response
