from django.db import models
from django.conf import settings
from alfred_ai.services.currency import currency_field

from .money import BudgetMoneyField

class Budget(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    month = models.CharField(max_length=20)
    base_budget = BudgetMoneyField(max_digits=14, decimal_places=2)
    inflation_adjusted = BudgetMoneyField(max_digits=14, decimal_places=2)
    spent = BudgetMoneyField(max_digits=14, decimal_places=2, default=0)
    currency = currency_field()  # FIN-15: one denomination per plan; null is not recorded and counts as legacy INR

    def __str__(self):
        return f"{self.user.username} - {self.month}"


class SavingsGoal(models.Model):
    """An owner-entered savings target in its recorded currency (null counts as legacy INR); progress is what the owner reports."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="savings_goals")
    name = models.CharField(max_length=120)
    target_amount = BudgetMoneyField(max_digits=14, decimal_places=2)
    saved_amount = BudgetMoneyField(max_digits=14, decimal_places=2, default=0)
    target_date = models.DateField(null=True, blank=True)
    currency = currency_field()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.user.username} - {self.name}"


class DeclaredItem(models.Model):
    """FIN2-001: income, an asset or a debt the owner states that no statement or record shows. Always shown as declared."""
    KINDS = [
        ("rental", "Rental income"), ("freelance", "Freelance income"), ("business", "Business income"), ("other_income", "Other income"),
        ("property", "Property"), ("vehicle", "Vehicle"), ("cash", "Cash at home"), ("other_asset", "Other asset"),
        ("bnpl", "Buy now, pay later"), ("other_debt", "Other debt"),
    ]
    SIDES = {"rental": "income", "freelance": "income", "business": "income", "other_income": "income",
             "property": "asset", "vehicle": "asset", "cash": "asset", "other_asset": "asset", "bnpl": "debt", "other_debt": "debt"}
    BASIS = [("actual", "Actual"), ("estimated", "Estimated")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="declared_items")
    kind = models.CharField(max_length=20, choices=KINDS)
    name = models.CharField(max_length=120)
    amount = BudgetMoneyField(max_digits=14, decimal_places=2)  # income: per month; asset: value; debt: amount owed
    monthly_payment = BudgetMoneyField(max_digits=14, decimal_places=2, default=0)  # debts only
    basis = models.CharField(max_length=10, choices=BASIS, default="estimated")
    currency = currency_field()
    as_of = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["kind", "id"]

    @property
    def side(self):
        return self.SIDES[self.kind]

    def __str__(self):
        return f"{self.user.username} - {self.name}"


class BudgetMoneySnapshot(models.Model):
    original_budget_id = models.PositiveBigIntegerField(unique=True)
    budget = models.ForeignKey(Budget, null=True, on_delete=models.SET_NULL, related_name="money_snapshots")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="budget_money_snapshots")
    source_values = models.JSONField()
    normalized_values = models.JSONField()
    policy = models.CharField(max_length=30, default="budget-money-v1")
    applied_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
