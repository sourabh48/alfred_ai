from django.urls import path
from .views import BudgetListCreateView, BudgetDetailView, SavingsGoalCashView, SavingsGoalDetailView, SavingsGoalInvestmentsView, SavingsGoalListCreateView, SavingsGoalPlanView, get_budget_dashboard, DeclaredItemListCreateView, DeclaredItemDetailView, financial_profile

urlpatterns = [
    path("", BudgetListCreateView.as_view()),
    path("goals/", SavingsGoalListCreateView.as_view(), name="savings_goals"),
    path("profile/", financial_profile, name="financial_profile"),
    path("declared/", DeclaredItemListCreateView.as_view(), name="declared_items"),
    path("declared/<int:pk>/", DeclaredItemDetailView.as_view(), name="declared_item_detail"),
    path("goals/cash/", SavingsGoalCashView.as_view(), name="savings_goal_cash"),
    path("goals/<int:pk>/", SavingsGoalDetailView.as_view(), name="savings_goal_detail"),
    path("goals/<int:pk>/plan/", SavingsGoalPlanView.as_view(), name="savings_goal_plan"),
    path("goals/<int:pk>/investments/", SavingsGoalInvestmentsView.as_view(), name="savings_goal_investments"),
    path("<int:pk>/", BudgetDetailView.as_view()),
    path("dashboard/", get_budget_dashboard),
]
