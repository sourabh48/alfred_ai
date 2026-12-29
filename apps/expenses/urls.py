from django.urls import path
from .statement_review_views import StatementPreviewView, StatementConfirmView

from .views import (
    BankAccountDetailView,
    BankAccountListCreateView,
    ExpenseChartView,
    ExpenseDashboardView,
    ExpenseDetailView,
    ExpenseExportView,
    FinancialExportView,
    ExpenseListCreateView,
    ExpenseStatementImportView,
    StatementUploadDetailView,
    StatementUploadListView,
    StatementUploadRetryView,
    ExpenseTimelineView,
    NetWorthView,
)

urlpatterns = [
    path("", ExpenseListCreateView.as_view()),
    path("export/", ExpenseExportView.as_view()),
    path("export/financial/", FinancialExportView.as_view()),
    path("accounts/", BankAccountListCreateView.as_view()),
    path("accounts/<int:pk>/", BankAccountDetailView.as_view()),
    path("dashboard/", ExpenseDashboardView.as_view()),
    path("net-worth/", NetWorthView.as_view()),
    path("timeline/", ExpenseTimelineView.as_view()),
    path("chart/", ExpenseChartView.as_view()),
    path("uploads/", StatementUploadListView.as_view()),
    path("uploads/<int:pk>/", StatementUploadDetailView.as_view()),
    path("uploads/<int:pk>/retry/", StatementUploadRetryView.as_view()),
    path("uploads/<int:pk>/preview/", StatementPreviewView.as_view()),
    path("uploads/<int:pk>/confirm/", StatementConfirmView.as_view()),
    path("import-statement/", ExpenseStatementImportView.as_view()),
    path("<int:pk>/", ExpenseDetailView.as_view()),
]
