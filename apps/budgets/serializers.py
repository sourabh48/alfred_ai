from rest_framework import serializers
from datetime import datetime
from django.utils import timezone

from alfred_ai.services.currency import CURRENCY_CHOICES
from apps.expenses.money import money_float

from .models import Budget, DeclaredItem, SavingsGoal
from .money import BudgetMoneySerializerField, goal_progress


class SavingsGoalSerializer(serializers.ModelSerializer):
    target_amount = BudgetMoneySerializerField()
    saved_amount = BudgetMoneySerializerField(required=False)
    currency = serializers.ChoiceField(choices=CURRENCY_CHOICES, required=False, allow_null=True, allow_blank=True)
    progress = serializers.SerializerMethodField()

    class Meta:
        model = SavingsGoal
        fields = ("id", "name", "target_amount", "saved_amount", "target_date", "currency", "created_at", "updated_at", "progress")
        read_only_fields = ("created_at", "updated_at")

    def validate_name(self, value):
        value = " ".join(value.split())
        if not value:
            raise serializers.ValidationError("Name the goal.")
        return value

    def validate_currency(self, value):
        return value or None  # FIN-15: blank means not recorded, never a guessed INR

    def validate_target_amount(self, value):
        if value <= 0:
            raise serializers.ValidationError("Enter a target above zero.")
        return value

    def get_progress(self, goal):
        result = goal_progress(goal.target_amount, goal.saved_amount, goal.target_date, timezone.localdate())
        return {**result, "remaining": money_float(result["remaining"]), "percent": float(result["percent"]),
                "monthly_needed": money_float(result["monthly_needed"]) if result["monthly_needed"] is not None else None}


class BudgetSerializer(serializers.ModelSerializer):
    base_budget = BudgetMoneySerializerField()
    inflation_adjusted = BudgetMoneySerializerField()
    # Bug 6: spent comes from transactions when read; the stored column is legacy and no longer written.
    spent = serializers.SerializerMethodField()
    currency = serializers.ChoiceField(choices=CURRENCY_CHOICES, required=False, allow_null=True, allow_blank=True)

    class Meta:
        model = Budget
        fields = "__all__"
        read_only_fields = ["user"]

    def validate_currency(self, value):
        return value or None  # FIN-15: blank means not recorded, never a guessed INR

    def get_spent(self, budget):
        from .services.budget_intelligence import budgets_spent
        if not hasattr(self, "_spent"):  # a list adds its months up together
            budgets = list(self.parent.instance) if self.parent else [budget]
            self._spent = dict(zip((row.pk for row in budgets), budgets_spent(budgets)))
        value = self._spent[budget.pk]
        return money_float(value) if value is not None else None

    def validate_month(self, value):
        for pattern in ("%b %Y", "%B %Y", "%Y-%m"):
            try:
                return datetime.strptime(value.strip(), pattern).strftime("%b %Y")
            except ValueError:
                continue
        raise serializers.ValidationError("Enter a month and year, for example Sep 2026 or 2026-09.")


class DeclaredItemSerializer(serializers.ModelSerializer):
    """FIN2-001: what the owner declares; amounts stay exact text and in the currency they were entered in."""
    amount = BudgetMoneySerializerField()
    monthly_payment = BudgetMoneySerializerField(required=False)
    currency = serializers.ChoiceField(choices=CURRENCY_CHOICES, required=False, allow_null=True, allow_blank=True)
    side = serializers.CharField(read_only=True)

    class Meta:
        model = DeclaredItem
        fields = ("id", "kind", "side", "name", "amount", "monthly_payment", "basis", "currency", "as_of", "created_at", "updated_at")
        read_only_fields = ("created_at", "updated_at")

    def validate_name(self, value):
        value = " ".join(value.split())
        if not value:
            raise serializers.ValidationError("Name it.")
        return value

    def validate_currency(self, value):
        return value or None  # blank means not recorded, never a guessed INR

    def validate(self, attrs):
        kind = attrs.get("kind", getattr(self.instance, "kind", None))
        if attrs.get("amount", getattr(self.instance, "amount", 0)) <= 0:
            raise serializers.ValidationError({"amount": "Enter an amount above zero."})
        if DeclaredItem.SIDES.get(kind) != "debt" and attrs.get("monthly_payment"):
            raise serializers.ValidationError({"monthly_payment": "Only a debt has a monthly payment."})
        return attrs
