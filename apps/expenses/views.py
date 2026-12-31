from collections import defaultdict
import csv
from datetime import date
from decimal import Decimal
from io import BytesIO, StringIO
import logging
import sys
import zipfile

from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse, StreamingHttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.generics import ListAPIView, ListCreateAPIView, RetrieveUpdateDestroyAPIView
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from alfred_ai.pagination import OptionalPageNumberPagination
from alfred_ai.services import record_parser_learning
from alfred_ai.services.currency import counts_in_rupees
from alfred_ai.services.exchange_rates import approximate
from .models import BankAccount, Expense, NetWorthDay, StatementUpload, mask_account_number
from .money import money_float
from .serializers import BankAccountSerializer, ExpenseSerializer, StatementUploadSerializer
from .services.cashflow_treatment import (
    add_expense_to_cashflow_bucket,
    cashflow_rows,
    empty_cashflow_bucket,
    rounded_cashflow_bucket,
)
from .services.financial_intelligence import DISCRETIONARY_CATEGORIES, build_financial_intelligence
from .services.statement_import import parse_bank_statement
from .services.statement_lifecycle import apply_parsed_statement_upload, delete_statement_upload, queue_statement_retry, retry_statement_upload
from .services.transaction_intelligence import newer_balance_recorded, sync_account_balance
from apps.loans.services import loan_intelligence_service

logger = logging.getLogger(__name__)

TIMELINE_TOTAL_FIELDS = ("user", "transaction_date", "amount", "currency", "direction", "category", "classification", "is_emotional", "model_confidence",
                         "merchant", "description", "raw_description", "counterparty", "company_name", "external_reference")
FLOW_GRANULARITIES = {"monthly", "quarterly", "yearly"}


def _is_unwanted_expense(expense: Expense) -> bool:
    return expense.direction == "debit" and (
        expense.is_emotional or expense.category in DISCRETIONARY_CATEGORIES
    )


def _month_key(value: date) -> tuple[int, int]:
    return value.year, value.month


def _shift_month_key(month_key: tuple[int, int], delta_months: int) -> tuple[int, int]:
    month_index = (month_key[0] * 12 + month_key[1] - 1) + delta_months
    year, zero_based_month = divmod(month_index, 12)
    return year, zero_based_month + 1


def _month_label(month_key: tuple[int, int]) -> str:
    return date(month_key[0], month_key[1], 1).strftime("%b %Y")


def _month_buckets(treated: list[tuple]) -> dict[tuple[int, int], dict]:
    buckets: dict[tuple[int, int], dict] = defaultdict(empty_cashflow_bucket)

    for expense, treatment, amount in treated:
        bucket = buckets[_month_key(expense.transaction_date)]
        add_expense_to_cashflow_bucket(bucket, expense, treatment, amount)
        if _is_unwanted_expense(expense):
            bucket["unwanted_total"] += amount
    return buckets


def _build_monthly_window(buckets: dict[tuple[int, int], dict]) -> dict:
    reference_key = max(buckets, default=_month_key(timezone.localdate()))
    previous_key = _shift_month_key(reference_key, -1)
    reference_bucket = buckets.get(reference_key, empty_cashflow_bucket())
    previous_bucket = buckets.get(previous_key, empty_cashflow_bucket())
    ordered_keys = sorted(buckets.keys())
    recent_keys = ordered_keys[-6:] if ordered_keys else [reference_key]

    return {
        "reference_month": _month_label(reference_key),
        "previous_month": _month_label(previous_key),
        "current": rounded_cashflow_bucket(reference_bucket),
        "previous": rounded_cashflow_bucket(previous_bucket),
        "window": [
            {
                **rounded_cashflow_bucket(buckets[month_key]),
                "key": f"{month_key[0]}-{month_key[1]:02d}",
                "label": _month_label(month_key),
            }
            for month_key in recent_keys
        ],
    }


def _build_unwanted_expenses(treated: list[tuple], monthly_window: dict) -> dict:
    counted = {expense: amount for expense, _, amount in treated if amount > 0 and _is_unwanted_expense(expense)}
    flagged = list(counted)
    category_labels = dict(Expense.CATEGORY_CHOICES)
    category_totals = defaultdict(lambda: Decimal("0"))
    emotional_total = Decimal("0")
    discretionary_total = Decimal("0")

    for expense in flagged:
        category_totals[expense.category] += counted[expense]
        if expense.is_emotional:
            emotional_total += counted[expense]
        if expense.category in DISCRETIONARY_CATEGORIES:
            discretionary_total += counted[expense]

    total_flagged = sum(counted.values())
    current_outflow = monthly_window["current"]["outflow_total"] or 0.0
    current_unwanted = monthly_window["current"]["unwanted_total"] or 0.0
    ratio = round((current_unwanted / current_outflow) * 100, 1) if current_outflow else 0.0

    top_categories = [
        {
            "label": category_labels.get(key, key.replace("_", " ").title()),
            "amount": money_float(amount),
        }
        for key, amount in sorted(category_totals.items(), key=lambda item: item[1], reverse=True)[:4]
    ]

    return {
        "current_month_total": round(current_unwanted, 2),
        "current_month_ratio": ratio,
        "overall_total": money_float(total_flagged),
        "emotional_total": money_float(emotional_total),
        "discretionary_total": money_float(discretionary_total),
        "count": len(flagged),
        "top_categories": top_categories,
        "items": [
            {
                "id": expense.id,
                "transaction_date": expense.transaction_date.isoformat(),
                "merchant": expense.merchant or "Unspecified",
                "description": expense.description or expense.raw_description or "",
                "amount": money_float(expense.amount),
                "category": expense.category,
                "category_label": category_labels.get(expense.category, expense.category.replace("_", " ").title()),
                "model_confidence": round(float(expense.model_confidence or 0), 3),
                "signal": (
                    "Impulse buy on an extra"
                    if expense.is_emotional and expense.category in DISCRETIONARY_CATEGORIES
                    else "Impulse buy"
                    if expense.is_emotional
                    else "An extra, not an essential"
                ),
            }
            for expense in sorted(flagged, key=lambda item: (item.transaction_date, item.id), reverse=True)[:8]
        ],
    }


def _dispatch_statement_retry(upload_id: int, ocr_page_limit: int) -> None:
    if any(arg in {"test", "makemigrations", "migrate"} for arg in sys.argv[1:]):
        return
    try:
        from .tasks import retry_statement_upload_task

        retry_statement_upload_task.delay(upload_id, ocr_page_limit)
    except Exception:
        logger.warning(
            "Statement background retry dispatch failed for upload %s.",
            upload_id,
            exc_info=True,
        )


def _flow_period_key(value: date, granularity: str):
    if granularity == "yearly":
        return value.year
    if granularity == "quarterly":
        return value.year, ((value.month - 1) // 3) + 1
    return value.year, value.month


def _flow_period_label(key, granularity: str) -> str:
    if granularity == "yearly":
        return str(key)
    if granularity == "quarterly":
        year, quarter = key
        return f"Q{quarter} {year}"
    year, month = key
    return date(year, month, 1).strftime("%b %Y")


def _parse_timeline_limit(raw_value) -> int:
    try:
        limit = int(raw_value or 60)
    except (TypeError, ValueError):
        return 60
    return max(10, min(limit, 200))


def _parse_timeline_offset(raw_value) -> int:
    """Rows already shown, for "Show more"; a malformed or negative value is refused, not read as zero."""
    raw = str(raw_value or "0").strip()
    if not raw.isdecimal():
        raise ValidationError({"offset": "Use a whole number of rows, such as 60."})
    return int(raw)


def _parse_date_range(request):
    """Optional inclusive From/To transaction dates (YYYY-MM-DD); a malformed or reversed range is refused, not ignored."""
    parsed = {}
    for key in ("date_from", "date_to"):
        raw = str(request.query_params.get(key) or "").strip()
        if not raw:
            parsed[key] = None
            continue
        try:
            parsed[key] = date.fromisoformat(raw)
        except ValueError:
            raise ValidationError({key: "Use a date like 2026-12-31."})
    if parsed["date_from"] and parsed["date_to"] and parsed["date_from"] > parsed["date_to"]:
        raise ValidationError({"date_to": "The To date is before the From date."})
    return parsed["date_from"], parsed["date_to"]


def _apply_date_range(queryset, request):
    date_from, date_to = _parse_date_range(request)
    if date_from:
        queryset = queryset.filter(transaction_date__gte=date_from)
    if date_to:
        queryset = queryset.filter(transaction_date__lte=date_to)
    return queryset, date_from, date_to


def _apply_timeline_filters(queryset, request):
    queryset, date_from, date_to = _apply_date_range(queryset, request)
    search = str(request.query_params.get("q") or "").strip()
    transaction_id = str(request.query_params.get("transaction_id") or "").strip()
    classification = str(request.query_params.get("classification") or "").strip()
    source = str(request.query_params.get("source") or "").strip()

    if transaction_id:
        if transaction_id.isdecimal():
            queryset = queryset.filter(id=int(transaction_id))
        else:
            queryset = queryset.none()

    if classification:
        queryset = queryset.filter(classification=classification)

    if source:
        queryset = queryset.filter(source=source)

    if search:
        queryset = queryset.filter(
            Q(merchant__icontains=search)
            | Q(description__icontains=search)
            | Q(raw_description__icontains=search)
            | Q(external_reference__icontains=search)
            | Q(transaction_fingerprint__icontains=search)
            | Q(counterparty__icontains=search)
            | Q(company_name__icontains=search)
        )

    return queryset, {
        "query": search,
        "transaction_id": transaction_id,
        "classification": classification,
        "source": source,
        "date_from": date_from.isoformat() if date_from else "",
        "date_to": date_to.isoformat() if date_to else "",
    }


class BankAccountListCreateView(ListCreateAPIView):
    serializer_class = BankAccountSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = OptionalPageNumberPagination

    def get_queryset(self):
        return BankAccount.objects.filter(user=self.request.user).order_by("-is_primary", "bank_name", "account_number")

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class BankAccountDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = BankAccountSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return BankAccount.objects.filter(user=self.request.user)

    @transaction.atomic
    def destroy(self, request, *args, **kwargs):
        # Its transactions would stay without an account, and importing the statement again would add every one a second time.
        if self.get_object().expenses.exists():
            return Response({"detail": "This account still has transactions. Delete its statements and transactions first, or switch the account off to keep them."},
                            status=status.HTTP_409_CONFLICT)
        return super().destroy(request, *args, **kwargs)


class StatementUploadListView(ListAPIView):
    serializer_class = StatementUploadSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = OptionalPageNumberPagination

    def get_queryset(self):
        return StatementUpload.objects.filter(user=self.request.user).select_related("bank_account").order_by("-uploaded_at", "-id")


class StatementUploadDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = StatementUploadSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return StatementUpload.objects.filter(user=self.request.user)

    def perform_destroy(self, instance):
        delete_statement_upload(instance)


class ExpenseListCreateView(ListCreateAPIView):
    serializer_class = ExpenseSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = OptionalPageNumberPagination

    def get_queryset(self):
        queryset = Expense.objects.filter(user=self.request.user).select_related("bank_account", "statement_upload").order_by("-transaction_date", "-id")

        classification = self.request.query_params.get("classification")
        if classification:
            queryset = queryset.filter(classification=classification)

        source = self.request.query_params.get("source")
        if source:
            queryset = queryset.filter(source=source)

        bank_account = self.request.query_params.get("bank_account")
        if bank_account:
            queryset = queryset.filter(bank_account_id=bank_account)

        return queryset

    @transaction.atomic
    def perform_create(self, serializer):
        validated = serializer.validated_data
        expense = serializer.save(
            user=self.request.user,
            source=validated.get("source", "manual"),
            direction=validated.get("direction", "debit"),
        )
        if not newer_balance_recorded(expense.bank_account, expense.transaction_date):
            sync_account_balance(expense.bank_account, expense.closing_balance)


EXPENSE_EXPORT_COLUMNS = ("id", "transaction_date", "direction", "classification", "category", "amount", "currency",
                          "closing_balance", "merchant", "description", "external_reference", "source",
                          "bank_account_id", "statement_upload_id")
MASKED_EXPORT_COLUMNS = {"account_number", "loan_account_number"}


def spreadsheet_safe(value):
    # CSV quoting alone does not stop spreadsheet formula execution.
    if isinstance(value, str) and (value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n"))):
        return "'" + value
    return value


class ExpenseExportView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        columns = EXPENSE_EXPORT_COLUMNS
        queryset, date_from, date_to = _apply_date_range(Expense.objects.filter(user=request.user), request)
        queryset = queryset.order_by("-transaction_date", "-id").values_list(*columns)
        span = "-".join(value.isoformat() for value in (date_from, date_to) if value)
        filename = f"alfred-expenses-{span}.csv" if span else "alfred-expenses.csv"

        def rows():
            with StringIO(newline="") as buffer:
                writer = csv.writer(buffer)
                writer.writerow(columns)
                yield buffer.getvalue()
                for values in queryset.iterator(chunk_size=2000):
                    buffer.seek(0)
                    buffer.truncate(0)
                    writer.writerow([spreadsheet_safe(value) for value in values])
                    yield buffer.getvalue()

        response = StreamingHttpResponse(rows(), content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        response["Cache-Control"] = "private, no-store"
        return response


class FinancialExportView(APIView):
    """The owner's financial registers as one ZIP of CSVs: recorded values, masked account numbers, and a currency only where one was recorded."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from apps.budgets.models import Budget
        from apps.investments.models import Investment, InvestmentInstalment
        from apps.loans.models import Loan

        user = request.user
        tables = (
            ("bank-accounts.csv", BankAccount, ("id", "bank_name", "nickname", "account_number", "account_type",
                                                "current_balance", "currency", "is_primary", "is_active", "last_synced_at", "created_at"), ("id",)),
            ("expenses.csv", Expense, EXPENSE_EXPORT_COLUMNS, ("-transaction_date", "-id")),
            ("loans.csv", Loan, ("id", "loan_type", "lender", "loan_account_number", "principal", "interest_rate", "emi",
                                 "tenure_months", "remaining_balance", "home_purchase_price", "home_down_payment",
                                 "home_other_upfront_payments", "currency", "start_date", "closed_on", "is_active", "status",
                                 "consolidated_into_id", "consolidation_group", "closure_reason", "home_check", "transferred_balance", "top_up_amount", "auto_detected",
                                 "verification_status", "verification_source", "verified_at", "last_payment_date",
                                 "total_paid", "missed_payments", "notes", "created_at", "updated_at"), ("id",)),
            ("investments.csv", Investment, ("id", "asset_type", "asset_name", "institution", "account_number",
                                             "invested_amount", "monthly_sip", "current_value", "nav_date", "value_date", "matures_on", "currency", "annual_return_rate",
                                             "risk_level", "notes", "created_at", "updated_at"), ("id",)),
            ("investment-instalments.csv", InvestmentInstalment, ("id", "investment_id", "paid_on", "amount", "cost", "investment__currency"), ("investment_id", "paid_on", "id")),
            ("net-worth.csv", NetWorthDay, ("id", "day", "owned", "owed", "missing"), ("day",)),
            ("budgets.csv", Budget, ("id", "month", "base_budget", "inflation_adjusted", "spent", "currency"), ("month", "id")),
        )
        archive = BytesIO()
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
            for name, model, columns, order in tables:
                masked = [index for index, column in enumerate(columns) if column in MASKED_EXPORT_COLUMNS]
                with StringIO(newline="") as buffer:
                    writer = csv.writer(buffer)
                    writer.writerow([column.removeprefix("investment__") for column in columns])
                    for values in model.objects.filter(user=user).order_by(*order).values_list(*columns).iterator(chunk_size=2000):
                        values = list(values)
                        for index in masked:
                            values[index] = mask_account_number(values[index] or "")
                        writer.writerow([spreadsheet_safe("; ".join(value) if isinstance(value, list) else value) for value in values])
                    bundle.writestr(name, buffer.getvalue())
        response = HttpResponse(archive.getvalue(), content_type="application/zip")
        response["Content-Disposition"] = 'attachment; filename="alfred-financial-data.zip"'
        response["Cache-Control"] = "private, no-store"
        return response


class ExpenseDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = ExpenseSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Expense.objects.filter(user=self.request.user)

    @transaction.atomic
    def perform_update(self, serializer):
        balance_changed = (
            "closing_balance" in serializer.validated_data
            and serializer.validated_data["closing_balance"] != serializer.instance.closing_balance
        )
        expense = serializer.save()
        merchant = expense.merchant.strip()
        if str(self.request.data.get("apply_to_merchant")).lower() == "true" and merchant:
            # The owner ticked it: the merchant's other spends take this category (one correction alone does not teach it).
            # A refund from the same merchant is not a spend, and the classification decides which total a row is in.
            (Expense.objects.filter(user=self.request.user, merchant__iexact=merchant, direction=expense.direction).exclude(pk=expense.pk)
             .update(category=expense.category, classification=expense.classification))
        if balance_changed and expense.bank_account_id:
            latest_id = (
                Expense.objects.filter(user=self.request.user, bank_account_id=expense.bank_account_id, closing_balance__isnull=False)
                .order_by("-transaction_date", "-id").values_list("pk", flat=True).first()
            )
            if latest_id == expense.pk:
                sync_account_balance(expense.bank_account, expense.closing_balance)


class NetWorthView(APIView):
    """The person's own saved days. Reading saves nothing."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from .services.net_worth_history import history
        return Response(history(request.user))


class ExpenseTimelineView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        base_queryset = Expense.objects.filter(user=request.user).order_by("-transaction_date", "-id")
        filtered_queryset, applied_filters = _apply_timeline_filters(base_queryset, request)
        # The totals need every row but few of its fields; only the page shown is read in full.
        expenses = list(base_queryset.only(*TIMELINE_TOTAL_FIELDS))
        filtered_expenses = list(filtered_queryset.only(*TIMELINE_TOTAL_FIELDS)) if any(applied_filters.values()) else expenses
        limit = _parse_timeline_limit(request.query_params.get("limit"))
        offset = _parse_timeline_offset(request.query_params.get("offset"))
        rows_wanted = filtered_queryset.select_related("bank_account", "statement_upload")[offset:offset + limit]
        visible_expenses = list(rows_wanted) if offset < len(filtered_expenses) else []

        serializer = ExpenseSerializer(visible_expenses, many=True)
        # Every transaction is listed; only rupee ones are added together (FIN-15, no conversion).
        rupee_expenses = [expense for expense in expenses if counts_in_rupees(expense.currency)]
        today = timezone.localdate()
        every_day = cashflow_rows(rupee_expenses)
        treated = [row for row in every_day if row[0].transaction_date <= today]  # an entry dated ahead is listed, and counts from its day
        buckets = _month_buckets(treated)
        # Every rupee entry is in exactly one month, so the months add up to the overall totals.
        cashflow = {key: sum((bucket[key] for bucket in buckets.values()), zero) for key, zero in empty_cashflow_bucket().items()}
        monthly_window = _build_monthly_window(buckets)
        unwanted_expenses = _build_unwanted_expenses(treated, monthly_window)

        grouped: dict[str, list[dict]] = defaultdict(list)
        summary = {
            **cashflow,
            "emotional_total": unwanted_expenses["emotional_total"],
            "unwanted_count": unwanted_expenses["count"],
            "accounts_tracked": BankAccount.objects.filter(user=request.user, is_active=True).count(),
            "transaction_count": len(expenses),
            "other_currency_transaction_count": len(expenses) - len(rupee_expenses),
        }

        # Display only: each transaction in another currency gets its approximate value at its own day's rate.
        rows, display_currency_block = approximate(request, serializer.data, ("amount",), date_key="transaction_date")
        for payload in rows:
            grouped[payload["transaction_date"]].append(payload)

        # A day's outflow counts every matching row of that day, so a day split across "Show more" pages keeps its full total.
        shown_days = {expense.transaction_date for expense in visible_expenses}
        day_totals: dict[str, Decimal] = defaultdict(Decimal)
        wanted = {expense.pk for expense in filtered_expenses}
        matching = every_day if filtered_expenses is expenses else [row for row in every_day if row[0].pk in wanted]
        for expense, treatment, amount in matching:
            if expense.transaction_date in shown_days and treatment.counts_cashflow_outflow:
                day_totals[expense.transaction_date.isoformat()] += amount
        timeline = [
            {"date": date_value, "items": items, "day_total": money_float(day_totals.get(date_value, Decimal("0")))}
            for date_value, items in grouped.items()
        ]

        latest_upload = StatementUpload.objects.filter(user=request.user).first()
        filtered_cashflow = empty_cashflow_bucket()
        for expense, treatment, amount in matching:
            if expense.transaction_date <= today:
                add_expense_to_cashflow_bucket(filtered_cashflow, expense, treatment, amount)
        filtered_cashflow = rounded_cashflow_bucket(filtered_cashflow)

        return Response(
            {
                "summary": {
                    key: money_float(value) if isinstance(value, (float, Decimal)) else value
                    for key, value in summary.items()
                },
                "timeline": timeline,
                "display_currency": display_currency_block,
                "timeline_meta": {
                    **applied_filters,
                    "limit": limit,
                    "offset": offset,
                    "next_offset": offset + len(visible_expenses),
                    "total_matching_count": len(filtered_expenses),
                    "visible_count": len(visible_expenses),
                    "has_more": len(filtered_expenses) > offset + len(visible_expenses),
                    "filtered_expense_total": filtered_cashflow["expense_total"],
                    "filtered_loan_total": filtered_cashflow["loan_total"],
                    "filtered_other_total": filtered_cashflow["other_total"],
                    # audit V1: the parts of the outflow total add up only with these two
                    "filtered_investment_total": filtered_cashflow["investment_total"],
                    "filtered_card_payment_total": filtered_cashflow["credit_card_payment_total"],
                    "filtered_outflow_total": filtered_cashflow["outflow_total"],
                    "filtered_credit_total": filtered_cashflow["bank_credit_total"],
                    "filtered_income_total": filtered_cashflow["income_total"],
                    "filtered_bank_debit_total": filtered_cashflow["bank_debit_total"],
                    "filtered_transfer_in_total": filtered_cashflow["transfer_in_total"],
                    "filtered_transfer_out_total": filtered_cashflow["transfer_out_total"],
                    "filtered_credit_card_payment_total": filtered_cashflow["credit_card_payment_total"],
                    "filtered_investment_total": filtered_cashflow["investment_total"],
                    "filtered_review_required_total": filtered_cashflow["review_required_total"],
                },
                "latest_upload": StatementUploadSerializer(latest_upload).data if latest_upload else None,
                "monthly_window": monthly_window,
                "unwanted_expenses": unwanted_expenses,
            }
        )


class ExpenseChartView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        granularity = (request.query_params.get("granularity") or "monthly").strip().lower()
        if granularity not in FLOW_GRANULARITIES:
            granularity = "monthly"

        buckets: dict = defaultdict(empty_cashflow_bucket)
        for expense, treatment, amount in cashflow_rows(Expense.objects.in_rupee_totals().filter(
                user=request.user, transaction_date__lte=timezone.localdate()).only(*TIMELINE_TOTAL_FIELDS)):
            add_expense_to_cashflow_bucket(buckets[_flow_period_key(expense.transaction_date, granularity)], expense, treatment, amount)

        ordered_keys = sorted(buckets.keys())

        return Response(
            {
                "granularity": granularity,
                "labels": [_flow_period_label(key, granularity) for key in ordered_keys],
                "expense_values": [round(buckets[key]["expense_total"], 2) for key in ordered_keys],
                "loan_values": [round(buckets[key]["loan_total"], 2) for key in ordered_keys],
                "other_values": [round(buckets[key]["other_total"], 2) for key in ordered_keys],
                "income_values": [round(buckets[key]["income_total"], 2) for key in ordered_keys],
                "outflow_values": [round(buckets[key]["outflow_total"], 2) for key in ordered_keys],
                "bank_debit_values": [round(buckets[key]["bank_debit_total"], 2) for key in ordered_keys],
                "bank_credit_values": [round(buckets[key]["bank_credit_total"], 2) for key in ordered_keys],
                "transfer_in_values": [round(buckets[key]["transfer_in_total"], 2) for key in ordered_keys],
                "transfer_out_values": [round(buckets[key]["transfer_out_total"], 2) for key in ordered_keys],
                "credit_card_payment_values": [round(buckets[key]["credit_card_payment_total"], 2) for key in ordered_keys],
                "investment_values": [round(buckets[key]["investment_total"], 2) for key in ordered_keys],
                "review_required_values": [round(buckets[key]["review_required_total"], 2) for key in ordered_keys],
            }
        )


class ExpenseDashboardView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(build_financial_intelligence(request.user))


class ExpenseStatementImportView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        statement_file = request.FILES.get("statement")
        if statement_file is None:
            return Response({"detail": "Upload a statement file first."}, status=status.HTTP_400_BAD_REQUEST)
        if not statement_file.name.lower().endswith((".pdf", ".csv", ".xlsx")):
            return Response({"detail": "Upload a PDF, CSV or XLSX statement."}, status=status.HTTP_400_BAD_REQUEST)
        requested_kind = (request.data.get("statement_kind") or "").strip()
        if requested_kind and requested_kind not in dict(StatementUpload.SOURCE_CHOICES):
            return Response({"detail": "Choose a supported statement type."}, status=status.HTTP_400_BAD_REQUEST)

        statement_file.seek(0)
        parsed = parse_bank_statement(statement_file, user=request.user)
        statement_kind = (request.data.get("statement_kind") or parsed.statement_kind or "bank_statement").strip() or "bank_statement"
        statement_file.seek(0)
        try:
            result = apply_parsed_statement_upload(
                user=request.user,
                parsed=parsed,
                statement_kind=statement_kind,
                statement_file=statement_file,
            )
        except ValueError:
            return Response({"detail": "Extracted amounts are invalid or the statement exceeds supported review limits."}, status=status.HTTP_400_BAD_REQUEST)
        upload = result.upload
        bank_account = result.bank_account
        record_parser_learning(
            user=request.user,
            scope="statement_document",
            filename=statement_file.name,
            detected_type=statement_kind,
            text=parsed.source_text,
            field_names=[
                key
                for key, value in {
                    "bank_name": parsed.bank_name,
                    "account_holder": parsed.account_holder,
                    "account_number": parsed.account_number,
                    "statement_start": parsed.statement_start,
                    "statement_end": parsed.statement_end,
                    "preview_only": parsed.preview_only,
                    "preview_transaction_count": parsed.preview_transaction_count,
                }.items()
                if value
            ] + [item.category for item in parsed.transactions[:8]],
            parser_status=parsed.parser_status,
            confidence=parsed.confidence,
        )
        if not parsed.transactions or parsed.preview_only:
            queue_statement_retry(upload, reason="partial_ocr_preview_parse" if parsed.preview_only else "initial_low_confidence_parse")
            _dispatch_statement_retry(upload.id, 8)
        # A review must retain its original source; extraction alone is not consent to post or delete it.
        raw_file_retention = {"deleted": False, "reason": "retained_for_owner_review"}

        return Response({
            "detail": ("Statement extracted for review. No account, transaction, balance or loan was changed." if parsed.transactions else
                       "No entries could be read from this file yet. Nothing was added; ALFRED will try again by itself."),
            "entries_found": len(parsed.transactions), "imported_count": 0, "skipped_count": 0, "account": None,
            "upload": StatementUploadSerializer(upload).data, "raw_file_retention": raw_file_retention,
            "parser_notes": parsed.parser_notes,
            "review_url": f"/api/expenses/uploads/{upload.pk}/preview/",
            "loan_detection": result.loan_detection,
        }, status=status.HTTP_201_CREATED)

class StatementUploadRetryView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        upload = StatementUpload.objects.filter(user=request.user, pk=pk).first()
        if upload is None:
            return Response({"detail": "Statement upload not found."}, status=status.HTTP_404_NOT_FOUND)

        from .services.statement_review import StatementReviewConflict
        pages = str(request.data.get("ocr_page_limit") or 8)
        if not (pages.isascii() and pages.isdigit() and len(pages) <= 3 and 1 <= int(pages) <= 500):
            return Response({"detail": "ocr_page_limit must be a whole number from 1 to 500."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            result = retry_statement_upload(upload, ocr_page_limit=int(pages))
        except StatementReviewConflict:
            return Response({"detail": "The preview changed. Your edited preview is preserved; review it before retrying."}, status=409)
        if result is None:
            return Response({"detail": "This upload no longer has a source file to retry."}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                "detail": "Statement upload retried." if result.new_import_count else "Statement upload retried, but it still needs review.",
                "imported_count": result.new_import_count,
                "skipped_count": result.skipped_count,
                "upload": StatementUploadSerializer(result.upload).data,
                "summary": {
                    key: money_float(value) if isinstance(value, (float, Decimal)) else value
                    for key, value in result.summary.items()
                },
            }
        )
