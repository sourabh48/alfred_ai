from decimal import Decimal

from django.db import transaction
from django.db.models import Count, Max, Sum
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes as perm_classes
from rest_framework.exceptions import ValidationError
from rest_framework.generics import ListCreateAPIView, RetrieveUpdateDestroyAPIView
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView
from rest_framework.response import Response

from alfred_ai.services.currency import currency_fingerprint
from alfred_ai.services.materialized_cache import materialize_payload
from apps.expenses.models import Expense
from apps.expenses.money import money_float

from .models import Budget, DeclaredItem, SavingsGoal
from .money import allocate_budget, budget_money, goal_progress, required_annual_return
from .serializers import BudgetSerializer, DeclaredItemSerializer, SavingsGoalSerializer


class SavingsGoalListCreateView(ListCreateAPIView):
    serializer_class = SavingsGoalSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        return SavingsGoal.objects.filter(user=self.request.user)

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class SavingsGoalDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = SavingsGoalSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return SavingsGoal.objects.filter(user=self.request.user)


class SavingsGoalCashView(APIView):
    """Read-only: cash in the owner's bank accounts in one currency, offered as a new goal's Saved so far (owner 2026-11-20:
    "it must fill automatically ... user can edit"). No account with a known cash balance gives null, never a guessed zero."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from alfred_ai.services.currency import CURRENCIES
        from apps.expenses.models import NON_CASH_ACCOUNT_TYPES, BankAccount
        currency = request.query_params.get("currency") or "INR"
        if currency not in CURRENCIES:
            return Response({"detail": "Choose a supported currency."}, status=status.HTTP_400_BAD_REQUEST)
        accounts = [account for account in BankAccount.objects.filter(user=request.user, is_active=True, current_balance__isnull=False)
                    .exclude(account_type__in=NON_CASH_ACCOUNT_TYPES) if (account.currency or "INR") == currency]
        amount = sum((max(account.current_balance, Decimal("0")) for account in accounts), Decimal("0")) if accounts else None
        return Response({"currency": currency, "amount": None if amount is None else format(amount.quantize(Decimal("0.01")), "f"),
                         "accounts": len(accounts),
                         "skipped_non_cash": BankAccount.objects.filter(user=request.user, is_active=True, account_type__in=NON_CASH_ACCOUNT_TYPES).count()})


class SavingsGoalPlanView(APIView):
    """Read-only: the yearly return a goal needs if the owner saves a given amount each month. Nothing is saved."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        goal = get_object_or_404(SavingsGoal, pk=pk, user=request.user)
        try:
            monthly = budget_money(request.query_params.get("monthly_contribution"))
        except ValueError as exc:
            return Response({"detail": f"Monthly amount: {exc}"}, status=status.HTTP_400_BAD_REQUEST)
        progress = goal_progress(goal.target_amount, goal.saved_amount, goal.target_date, timezone.localdate())
        if progress["status"] == "reached":
            return Response({"detail": "This goal is already reached."}, status=status.HTTP_400_BAD_REQUEST)
        if not progress["months_left"]:
            return Response({"detail": "Give the goal a target date that is still ahead."}, status=status.HTTP_400_BAD_REQUEST)
        percent, band = required_annual_return(goal.saved_amount, monthly, goal.target_amount, progress["months_left"])
        return Response({
            "goal_id": goal.pk, "currency": goal.currency or "INR", "monthly_contribution": money_float(monthly),
            "months_left": progress["months_left"], "no_growth_monthly_needed": money_float(progress["monthly_needed"]),
            "required_annual_return_percent": float(percent) if percent is not None else None, "band": band,
            "assumptions": ["The monthly amount is in the goal's currency and is saved at the end of each month.",
                            "Growth is compounded monthly at one steady rate; real returns vary and can be negative.",
                            "Bands are a rough guide (up to 4% conservative, 8% moderate, 12% aggressive), not advice."],
        })


class SavingsGoalInvestmentsView(APIView):
    """INV-06, read-only: the owner's holdings in the goal's currency, grown to its date by the investments projection engine."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        from apps.investments.models import Investment
        from apps.investments.views import _months_growing, _project_position_money
        goal = get_object_or_404(SavingsGoal, pk=pk, user=request.user)
        progress = goal_progress(goal.target_amount, goal.saved_amount, goal.target_date, timezone.localdate())
        if not progress["months_left"]:
            return Response({"detail": "Give the goal a target date that is still ahead."}, status=status.HTTP_400_BAD_REQUEST)
        currency, cent, holdings, other = goal.currency or "INR", Decimal("0.01"), [], 0
        for row in Investment.objects.filter(user=request.user).order_by("-current_value", "id"):
            if (row.currency or "INR") != currency:  # never converted: FX stays out of the maths
                other += 1
                continue
            projected = _project_position_money(current_value=row.current_value, monthly_sip=row.monthly_sip,
                                                annual_return_rate=row.annual_return_rate,
                                                months=_months_growing(row, progress["months_left"], timezone.localdate())).quantize(cent)
            holdings.append({"id": row.pk, "name": row.asset_name, "current_value": str(row.current_value), "monthly_sip": str(row.monthly_sip),
                             "annual_return_rate": row.annual_return_rate, "projected": str(projected)})
        total = sum((Decimal(item["projected"]) for item in holdings), Decimal("0"))
        return Response({
            "goal_id": goal.pk, "currency": currency, "months_left": progress["months_left"], "target_amount": str(goal.target_amount),
            "projected_total": str(total), "covers_percent": float(min(Decimal("100"), total * 100 / goal.target_amount).quantize(Decimal("0.1")))
            if goal.target_amount > 0 else None, "holdings": holdings, "other_currency_holdings": other,
            "assumptions": ["Each holding grows at the yearly return you entered for it (0% if none), compounded monthly, with its monthly SIP added each month. A deposit stops growing on the day it matures.",
                            "Real returns vary and can be negative; this is not a forecast or advice.",
                            "If Saved so far already counts these holdings, do not add the two together."],
        })


class BudgetListCreateView(ListCreateAPIView):
    serializer_class = BudgetSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Budget.objects.filter(user=self.request.user).select_related("user")

    @transaction.atomic
    def perform_create(self, serializer):
        serializer.instance = _plan_of_month(self.request.user, serializer.validated_data["month"])  # saving a month again changes its plan
        serializer.save(user=self.request.user)


class BudgetDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = BudgetSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Budget.objects.filter(user=self.request.user)

    @transaction.atomic
    def perform_update(self, serializer):
        month = serializer.validated_data.get("month")
        if month and month != serializer.instance.month and _plan_of_month(self.request.user, month, other_than=serializer.instance.pk):
            raise ValidationError({"month": ["You already have a plan for this month. Change that one instead."]})
        serializer.save()


def _plan_of_month(user, month, *, other_than=None):
    """The person's plan for that month, however the month was written; the newest when an older version saved two."""
    from .services.budget_intelligence import plan_month
    wanted = plan_month(Budget(month=month))
    return next((plan for plan in Budget.objects.filter(user=user).exclude(pk=other_than).order_by("-id") if plan_month(plan) == wanted), None)


@api_view(['GET'])
@perm_classes([IsAuthenticated])
def get_budget_dashboard(request):
    """Return the active monthly budget plan plus AI-backed spending guidance."""
    payload = materialize_payload(
        namespace="budget-dashboard",
        user_id=request.user.id,
        revision=_budget_dashboard_revision(request.user),
        ttl_seconds=60,
        builder=lambda: _build_budget_dashboard_payload(request),
    )
    return Response(payload)


def _budget_dashboard_revision(user) -> str:
    today = timezone.localdate()
    budget_meta = Budget.objects.filter(user=user).aggregate(
        count=Count("id"),
        max_id=Max("id"),
        total_budget=Sum("inflation_adjusted"),
        total_base=Sum("base_budget"),
    )
    expense_meta = Expense.objects.filter(user=user).aggregate(
        count=Count("id"),
        max_id=Max("id"),
        latest_date=Max("transaction_date"),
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
            "budget-dashboard-v6",
            today.strftime("%Y-%m-%d"),
            budget_meta["count"],
            budget_meta["max_id"],
            budget_meta["total_budget"],
            budget_meta["total_base"],
            currency_fingerprint(Budget.objects.filter(user=user), Expense.objects.filter(user=user)),
            expense_meta["count"],
            expense_meta["max_id"],
            expense_meta["latest_date"],
            expense_meta["total_amount"],
            profile_token,
        )
    )


def _spent_float(value):
    return money_float(value) if value is not None else None


def _build_budget_dashboard_payload(request) -> dict:
    """Build the active monthly budget plan plus AI-backed spending guidance."""
    from .services.budget_intelligence import budget_intelligence_service, budgets_spent, current_budget_plan, plan_spend_by_category, rupee_rows_to_date

    today = timezone.localdate()
    start_of_month = today.replace(day=1)
    budgets = list(Budget.objects.filter(user=request.user).order_by("-id"))
    active_plan = current_budget_plan(request.user, today=today, budgets=budgets)
    # FIN-15: a plan compares only spend in its own currency; nothing is converted.
    plan_currency = getattr(active_plan, "currency", None)
    treated = rupee_rows_to_date(request.user)
    spent_by_category = plan_spend_by_category(request.user, plan_currency, start_of_month, today, treated=treated)

    unavailable_sections = []
    def guidance(name, method, **kwargs):
        try:
            return method(request.user, treated=treated, **kwargs) or {}
        except Exception:
            unavailable_sections.append(name)
            return {}
    suggestions = guidance("suggestions", budget_intelligence_service.suggest_budget)
    daily_affordability = guidance("daily guide", budget_intelligence_service.calculate_daily_affordability)
    forecast = guidance("forecast", budget_intelligence_service.forecast_finances, months_ahead=3)
    baseline = suggestions.get("financial_baseline") or daily_affordability.get("financial_baseline") or forecast.get("financial_baseline") or {}

    plan_limit = max(Decimal("0"), Decimal(str(active_plan.inflation_adjusted if active_plan else suggestions.get("disposable_income", 0) or 0)))
    total_spent = sum(spent_by_category.values(), Decimal("0"))
    total_remaining = plan_limit - total_spent

    category_labels = dict(Expense.CATEGORY_CHOICES)
    category_suggestions = suggestions.get("category_budgets", {})
    categories = set(category_suggestions.keys()) | set(spent_by_category.keys())
    hidden_categories = {"income", "transfer", "loan", "credit_card", "investment"}
    weights = {key: item.get("suggested", 0) or 0 for key, item in category_suggestions.items() if key not in hidden_categories}
    usual = {key: Decimal(str(category_suggestions[key].get("historical_avg", 0) or 0)) for key in weights}
    floor = sum(usual.values(), Decimal("0"))
    if 0 < floor <= plan_limit:
        # A category's usual spend is its floor, so a plan the owner keeps never shows groceries "over" while unused travel holds a share.
        extra = allocate_budget(plan_limit - floor, weights)
        limits = {key: usual[key] + extra[key] for key in weights}
    else:
        limits = allocate_budget(plan_limit, weights)
    budget_data = []
    for category in categories:
        if category in hidden_categories:
            continue
        suggested_limit = limits.get(category, Decimal("0"))
        historical_avg = category_suggestions.get(category, {}).get("historical_avg", 0) or 0
        spent = spent_by_category.get(category, Decimal("0"))
        percent_used = round(spent / suggested_limit * 100, 1) if suggested_limit > 0 else None
        status = "good"
        if suggested_limit and spent > suggested_limit:
            status = "over"
        elif suggested_limit and spent > suggested_limit * Decimal("0.8"):
            status = "warning"

        budget_data.append(
            {
                "category": category,
                "label": category_labels.get(category, category.replace("_", " ").title()),
                "limit": money_float(suggested_limit),
                "spent": money_float(spent),
                "remaining": money_float(suggested_limit - spent),
                "percent_used": float(percent_used) if percent_used is not None else None,
                "historical_avg": money_float(historical_avg),
                "status": status,
            }
        )

    budget_data.sort(key=lambda item: (max(item["limit"], item["spent"]), item["label"]), reverse=True)
    budget_history = [
        {
            "id": budget.id,
            "month": budget.month,
            "base_budget": money_float(budget.base_budget),
            "inflation_adjusted": money_float(budget.inflation_adjusted),
            "spent": _spent_float(spent),
            "currency": budget.currency,
        }
        for budget, spent in zip(budgets[:6], budgets_spent(budgets[:6], today=today, treated=treated))
    ]

    return {
        "summary": {
            "month": today.strftime("%B %Y"),
            "currency": plan_currency or "INR",
            "total_budget": money_float(plan_limit),
            "total_spent": money_float(total_spent),
            "total_remaining": money_float(total_remaining),
            "percent_used": float(round(total_spent / plan_limit * 100, 1)) if plan_limit > 0 else None,
            "fixed_obligations": money_float(baseline.get("fixed_obligations", 0)),
            "disposable_income": money_float(baseline.get("disposable_cash_flow", 0)),
            "tracked_categories": len(budget_data),
        },
        "plan": {
            "id": active_plan.id,
            "month": active_plan.month,
            "base_budget": money_float(active_plan.base_budget),
            "inflation_adjusted": money_float(active_plan.inflation_adjusted),
            "spent": money_float(total_spent),
            "currency": active_plan.currency,
        } if active_plan else None,
        "budget_history": budget_history,
        "budgets": budget_data,
        "daily_affordability": daily_affordability,
        "ai_suggestions": suggestions.get("recommendations", []),
        "forecast": forecast.get("forecasts", []),
        "forecast_evidence": {key: forecast[key] for key in ("as_of", "status", "method", "observations", "uncertainty", "backtest", "calibration_status", "assumptions") if key in forecast},
        "financial_baseline": baseline,
        "unavailable_sections": unavailable_sections,
    }


class DeclaredItemListCreateView(ListCreateAPIView):
    """FIN2-001: income, assets and debts the owner declares; only ever written when the owner submits one."""
    serializer_class = DeclaredItemSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        return DeclaredItem.objects.filter(user=self.request.user)

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class DeclaredItemDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = DeclaredItemSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return DeclaredItem.objects.filter(user=self.request.user)


@api_view(["GET"])
@perm_classes([IsAuthenticated])
def financial_profile(request):
    """FIN2-001: the complete financial profile, every figure labelled; read only."""
    from apps.budgets.services.financial_profile import profile_for

    def text(value):  # exact money as text (DRF would turn Decimal into a float)
        if isinstance(value, dict):
            return {key: text(item) for key, item in value.items()}
        if isinstance(value, list):
            return [text(item) for item in value]
        return str(value) if isinstance(value, Decimal) else value
    return Response({**text(profile_for(request.user)), "currency": "INR"})
