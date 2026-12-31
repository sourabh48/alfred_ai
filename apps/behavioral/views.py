from django.db.models import Count, Max, Sum
from django.http import HttpResponse
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework import status
from rest_framework.generics import ListCreateAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework.views import APIView

from alfred_ai.services.api_errors import safe_error_response
from alfred_ai.services.materialized_cache import materialize_payload
from alfred_ai.services.native_web import elsewhere
from apps.expenses.models import Expense
from apps.ml_engine.services.chat_reminders import ReminderError

from . import wellbeing
from .models import BehavioralSignal
from .serializers import BehavioralSignalSerializer
from .services import build_behavioral_fingerprint, build_behavioral_stress

@method_decorator(never_cache, name="dispatch")
class WellbeingAPI(APIView):
    """L3-CARE: the wellbeing companion, on this PC only: no phone or other device reads or writes it. A message that needs
    a helpline is answered with one even when nothing can be opened or saved."""
    permission_classes = [IsAuthenticated]
    AWAY = {"detail": "This part opens only on the PC that runs ALFRED."}
    CLOSED = {"detail": "Your private notes cannot be opened on this PC right now. Nothing was changed."}

    def get(self, request):
        if elsewhere(request):
            return Response(self.AWAY, status=403)
        try:
            if "export" in request.query_params:
                return HttpResponse(wellbeing.export(request.user), content_type="text/plain; charset=utf-8",
                                    headers={"Content-Disposition": 'attachment; filename="wellbeing-notes.txt"'})
            return Response(wellbeing.page(request.user))
        except (RuntimeError, OSError):
            return Response(self.CLOSED, status=503)

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        if data.get("action") == "write":
            text = data.get("text")
            if elsewhere(request):
                return Response(wellbeing.helplines()) if isinstance(text, str) and wellbeing.in_crisis(text) else Response(self.AWAY, status=403)
            act = lambda: wellbeing.write(request.user, data.get("kind"), text)
        elif elsewhere(request):
            return Response(self.AWAY, status=403)
        else:
            act = lambda: wellbeing.change(request.user, data.get("action"), data.get("fields"))
        try:
            result = act()
            return Response(result or wellbeing.page(request.user))
        except ReminderError as error:
            return Response({"detail": str(error)}, status=400)
        except (RuntimeError, OSError):
            return Response(self.CLOSED, status=503)


class BehavioralSignalListCreateView(ListCreateAPIView):
    serializer_class = BehavioralSignalSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return BehavioralSignal.objects.filter(user=self.request.user).order_by("-timestamp", "-id")

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def behavioral_fingerprint(request):
    """Get user's behavioral fingerprint."""
    try:
        payload = materialize_payload(
            namespace="behavioral-fingerprint",
            user_id=request.user.id,
            revision=_behavioral_dashboard_revision(request.user),
            ttl_seconds=60,
            builder=lambda: build_behavioral_fingerprint(request.user),
        )
        return Response(payload)
    except Exception as exc:
        return safe_error_response(
            exc, "Behavioral fingerprint is temporarily unavailable. Please try again.",
            logger_name=__name__, field="error", status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def behavioral_stress(request):
    """Get stress analysis."""
    try:
        payload = materialize_payload(
            namespace="behavioral-stress",
            user_id=request.user.id,
            revision=_behavioral_dashboard_revision(request.user),
            ttl_seconds=60,
            builder=lambda: build_behavioral_stress(request.user),
        )
        return Response(payload)
    except Exception as exc:
        return safe_error_response(
            exc, "Stress analysis is temporarily unavailable. Please try again.",
            logger_name=__name__, field="error", status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


def _behavioral_dashboard_revision(user) -> str:
    signal_meta = BehavioralSignal.objects.filter(user=user).aggregate(
        count=Count("id"),
        max_id=Max("id"),
        latest_signal=Max("timestamp"),
    )
    expense_meta = Expense.objects.filter(user=user).aggregate(
        count=Count("id"),
        max_id=Max("id"),
        latest_expense=Max("transaction_date"),
        total_amount=Sum("amount"),
    )
    profile_token = ":".join(
        str(value or "")
        for value in (
            getattr(user, "monthly_income", ""),
            getattr(user, "monthly_income_basis", ""),
            getattr(user, "rent_or_emi", ""),
            getattr(user, "income_currency", ""),
            getattr(user, "rent_currency", ""),
            getattr(user, "city_type", ""),
        )
    )
    return "|".join(
        str(value or "")
        for value in (
            "behavioral-dashboard-v3",
            signal_meta["count"],
            signal_meta["max_id"],
            signal_meta["latest_signal"],
            expense_meta["count"],
            expense_meta["max_id"],
            expense_meta["latest_expense"],
            expense_meta["total_amount"],
            profile_token,
        )
    )
