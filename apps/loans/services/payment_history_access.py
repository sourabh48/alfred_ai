from __future__ import annotations

from apps.loans.models import LoanPaymentHistory


VALUE_FIELDS = (
    "id",
    "loan_id",
    "expense_reference_id",
    "payment_date",
    "amount",
    "principal_component",
    "interest_component",
    "principal_paid",
    "interest_paid",
    "charges_paid",
    "penalties_paid",
    "tax_paid",
    "remaining_balance",
    "match_status",
    "is_auto_detected",
    "detection_confidence",
    "detection_reason",
    "matched_reference",
)
RELATED_VALUE_FIELDS = ("loan__lender", "loan__loan_account_number", "loan__emi")


def fetch_payment_history_rows(
    *,
    user,
    expense_reference_ids=None,
    require_expense_reference: bool = False,
    include_loan_fields: bool = False,
    include_review: bool = False,
    include_rejected: bool = False,
) -> list[dict]:
    value_fields = [*VALUE_FIELDS]
    if include_loan_fields:
        value_fields.extend(RELATED_VALUE_FIELDS)

    queryset = LoanPaymentHistory.objects.filter(loan__user=user)
    allowed_statuses = ["matched"]
    if include_review:
        allowed_statuses.append("review")
    if include_rejected:
        allowed_statuses.append("rejected")
    queryset = queryset.filter(match_status__in=allowed_statuses)
    if require_expense_reference:
        queryset = queryset.filter(expense_reference__isnull=False)
    if expense_reference_ids is not None:
        expense_reference_ids = [value for value in expense_reference_ids if value]
        if not expense_reference_ids:
            return []
        queryset = queryset.filter(expense_reference_id__in=expense_reference_ids)

    return list(queryset.values(*value_fields).order_by("-payment_date", "-id"))
