from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta
from math import floor
import re

from apps.loans.models import LoanForeclosureSnapshot
from apps.loans.services.payment_history_access import fetch_payment_history_rows


TRANSFER_KEYWORDS = (
    "TRANSFER",
    "SELF",
    "OWN ACCOUNT",
    "IMPS",
    "NEFT",
    "RTGS",
    "UPI",
)
DISBURSEMENT_KEYWORDS = (
    "DISBURSE",
    "DISBURSEMENT",
    "SANCTION",
    "LOAN CREDIT",
)
PART_PAYMENT_KEYWORDS = (
    "PART PAYMENT",
    "PARTPAY",
    "PREPAY",
    "PRE-PAY",
    "TOP UP",
)


def build_financial_relationships(*, user, expenses, loans) -> tuple[dict, dict[int, list[dict]]]:
    payment_rows = fetch_payment_history_rows(
        user=user,
        require_expense_reference=True,
        include_loan_fields=True,
        include_review=True,
    )
    snapshots = list(
        LoanForeclosureSnapshot.objects.select_related("loan")
        .filter(loan__user=user)
        .order_by("-updated_at", "-id")
    )
    foreclosure_by_expense_id = {}
    for snapshot in snapshots:
        for transaction_id in snapshot.matched_closure_transaction_ids or []:
            foreclosure_by_expense_id[int(transaction_id)] = snapshot

    events: list[dict] = []
    transaction_index: dict[int, list[dict]] = defaultdict(list)
    transfer_transaction_ids: set[int] = set()
    expenses_by_id = {item.id: item for item in expenses}

    for event in _detect_self_transfers(expenses):
        events.append(event)
        for transaction_id in event["transaction_ids"]:
            transfer_transaction_ids.add(transaction_id)
        _index_event(transaction_index, event)

    for event in _build_loan_payment_events(
        payment_rows=payment_rows,
        expenses_by_id=expenses_by_id,
        foreclosure_by_expense_id=foreclosure_by_expense_id,
    ):
        events.append(event)
        _index_event(transaction_index, event)

    for event in _detect_loan_disbursements(
        expenses=expenses,
        loans=loans,
        excluded_transaction_ids=transfer_transaction_ids,
    ):
        events.append(event)
        _index_event(transaction_index, event)

    events.sort(key=lambda item: (item.get("date", ""), item.get("confidence", 0), item.get("amount", 0)), reverse=True)
    relation_counts = Counter(item["relation_type"] for item in events)
    payload = {
        "summary": {
            "tracked_events": len(events),
            "self_transfers": relation_counts.get("self_transfer", 0),
            "loan_disbursements": relation_counts.get("loan_disbursement", 0),
            "loan_repayments": relation_counts.get("loan_repayment", 0),
            "loan_part_payments": relation_counts.get("loan_part_payment", 0),
            "loan_closure_payments": relation_counts.get("loan_closure_payment", 0),
        },
        "events": events[:16],
    }
    return payload, transaction_index


def _detect_self_transfers(expenses) -> list[dict]:
    debits = [item for item in expenses if item.direction == "debit" and _looks_like_transfer(item)]
    # Credits by day and whole rupee, so each debit meets only those near its own day and amount.
    credits = defaultdict(list)
    for position, item in enumerate(expenses):
        if item.direction == "credit" and _looks_like_transfer(item):
            credits[item.transaction_date, floor(float(item.amount or 0))].append((position, item))
    used_credit_ids: set[int] = set()
    events = []

    for debit in sorted(debits, key=lambda item: (item.transaction_date, item.id), reverse=True):
        best_credit = None
        best_score = 0.0
        best_evidence = []
        rupees = floor(float(debit.amount or 0))
        near = [pair for days in range(-2, 3) for near_rupees in range(rupees - 1, rupees + 2)
                for pair in credits.get((debit.transaction_date + timedelta(days=days), near_rupees), ())]
        for _, credit in sorted(near, key=lambda pair: pair[0]):  # equal scores go to the first recorded
            if credit.id in used_credit_ids:
                continue
            if abs(float(debit.amount or 0) - float(credit.amount or 0)) > 1:
                continue
            score = 0.56
            evidence = ["Opposite-direction transactions share the same amount within a two-day window."]
            debit_reference = _normalize_reference(debit.external_reference)
            credit_reference = _normalize_reference(credit.external_reference)
            if debit_reference and debit_reference == credit_reference:
                score += 0.22
                evidence.append("External reference matches on both sides of the transfer.")
            if debit.bank_account_id and credit.bank_account_id and debit.bank_account_id != credit.bank_account_id:
                score += 0.12
                evidence.append("Transactions hit different tracked bank accounts.")
            if _normalize_text(debit.counterparty or debit.merchant) and _normalize_text(debit.counterparty or debit.merchant) == _normalize_text(credit.counterparty or credit.merchant):
                score += 0.08
                evidence.append("Counterparty labeling is consistent across the transfer pair.")
            if score > best_score:
                best_credit = credit
                best_score = score
                best_evidence = evidence
        if best_credit is None or best_score < 0.72:
            continue
        used_credit_ids.add(best_credit.id)
        events.append(
            {
                "relationship_id": f"self-transfer-{debit.id}-{best_credit.id}",
                "relation_type": "self_transfer",
                "title": "Self transfer across tracked accounts",
                "status": "linked",
                "confidence": round(min(best_score, 0.97), 2),
                "review_required": False,
                "amount": round(float(debit.amount or 0), 2),
                "date": max(debit.transaction_date, best_credit.transaction_date).isoformat(),
                "loan_id": None,
                "loan_account_number": "",
                "lender": "",
                "transaction_ids": [debit.id, best_credit.id],
                "transaction_fingerprints": [debit.transaction_fingerprint, best_credit.transaction_fingerprint],
                "external_references": [value for value in [debit.external_reference, best_credit.external_reference] if value],
                "components": {},
                "source_records": ["transactions"],
                "evidence": best_evidence,
            }
        )
    return events


def _build_loan_payment_events(
    *,
    payment_rows,
    expenses_by_id: dict[int, object],
    foreclosure_by_expense_id: dict[int, object],
) -> list[dict]:
    events = []
    for payment in payment_rows:
        expense = expenses_by_id.get(payment.get("expense_reference_id"))
        if expense is None:
            continue
        snapshot = foreclosure_by_expense_id.get(expense.id)
        relation_type = "loan_repayment"
        title = "Loan repayment"
        evidence = ["Transaction is already linked to loan payment history."]
        if snapshot is not None:
            relation_type = "loan_closure_payment"
            title = "Loan closure payment"
            evidence.append("The transaction is linked to a reconciled foreclosure snapshot.")
        elif _is_part_payment(payment=payment, expense=expense):
            relation_type = "loan_part_payment"
            title = "Loan part payment"
            evidence.append("Payment exceeds the normal EMI band or contains part-payment keywords.")
        events.append(
            {
                "relationship_id": f"{relation_type}-{payment.get('id')}",
                "relation_type": relation_type,
                "title": title,
                "status": "linked",
                "confidence": round(max(float(payment.get("detection_confidence") or 0) / 100, 0.7), 2),
                "review_required": payment.get("match_status") == "review",
                "amount": round(float(payment.get("amount") or 0), 2),
                "date": payment.get("payment_date").isoformat(),
                "loan_id": payment.get("loan_id"),
                "loan_account_number": payment.get("loan__loan_account_number", ""),
                "lender": payment.get("loan__lender", ""),
                "transaction_ids": [expense.id],
                "transaction_fingerprints": [expense.transaction_fingerprint],
                "external_references": [value for value in [expense.external_reference, payment.get("matched_reference")] if value],
                "components": {
                    "principal_paid": round(float(payment.get("principal_paid") or payment.get("principal_component") or 0), 2),
                    "interest_paid": round(float(payment.get("interest_paid") or payment.get("interest_component") or 0), 2),
                    "charges_paid": round(float(payment.get("charges_paid") or 0), 2),
                    "penalties_paid": round(float(payment.get("penalties_paid") or 0), 2),
                    "tax_paid": round(float(payment.get("tax_paid") or 0), 2),
                    "total_paid": round(float(payment.get("amount") or 0), 2),
                },
                "source_records": [item for item in ["loan_payment_history", "foreclosure_snapshot" if snapshot else ""] if item],
                "evidence": evidence,
            }
        )
    return events


def _detect_loan_disbursements(*, expenses, loans, excluded_transaction_ids: set[int]) -> list[dict]:
    credit_transactions = [item for item in expenses if item.direction == "credit" and item.id not in excluded_transaction_ids]
    events = []
    used_ids: set[int] = set()
    for expense in sorted(credit_transactions, key=lambda item: (item.transaction_date, item.id), reverse=True):
        if expense.id in used_ids:
            continue
        best_loan = None
        best_score = 0.0
        best_evidence = []
        for loan in loans:
            score = 0.0
            evidence = []
            day_gap = abs((expense.transaction_date - loan.start_date).days)
            if day_gap <= 15:
                score += 0.24
                evidence.append("Transaction date lines up with the tracked loan start window.")
            if loan.principal and float(expense.amount or 0) >= float(loan.principal) * 0.4 and float(expense.amount or 0) <= float(loan.principal) * 1.05:
                score += 0.26
                evidence.append("Credit amount fits the recorded loan principal band.")
            elif loan.top_up_amount and loan.top_up_amount * 9 / 10 <= expense.amount <= loan.top_up_amount:
                score += 0.26
                evidence.append("Credit amount fits the top-up recorded when the loan was moved.")
            if _expense_mentions_loan(expense, loan):
                score += 0.24
                evidence.append("Transaction text references the lender or loan account.")
            if _looks_like_disbursement(expense):
                score += 0.12
                evidence.append("Transaction text contains loan disbursement keywords.")
            if score > best_score:
                best_loan = loan
                best_score = score
                best_evidence = evidence
        if best_loan is None or best_score < 0.65:
            continue
        used_ids.add(expense.id)
        events.append(
            {
                "relationship_id": f"loan-disbursement-{expense.id}",
                "relation_type": "loan_disbursement",
                "title": "Loan disbursement",
                "status": "linked",
                "confidence": round(min(best_score, 0.95), 2),
                "review_required": best_score < 0.78,
                "amount": round(float(expense.amount or 0), 2),
                "date": expense.transaction_date.isoformat(),
                "loan_id": best_loan.id,
                "loan_account_number": best_loan.loan_account_number,
                "lender": best_loan.lender,
                "transaction_ids": [expense.id],
                "transaction_fingerprints": [expense.transaction_fingerprint],
                "external_references": [value for value in [expense.external_reference] if value],
                "components": {"disbursed_amount": round(float(expense.amount or 0), 2)},
                "source_records": ["transactions"],
                "evidence": best_evidence,
            }
        )
    return events


def _index_event(transaction_index: dict[int, list[dict]], event: dict) -> None:
    for transaction_id in event.get("transaction_ids", []):
        transaction_index[transaction_id].append(
            {
                "relationship_id": event.get("relationship_id", ""),
                "relation_type": event.get("relation_type", ""),
                "title": event.get("title", ""),
                "confidence": event.get("confidence", 0),
                "loan_id": event.get("loan_id"),
                "lender": event.get("lender", ""),
                "related_transaction_ids": [item for item in event.get("transaction_ids", []) if item != transaction_id],
            }
        )


def _is_part_payment(*, payment, expense) -> bool:
    text = _expense_text(expense)
    if any(keyword in text for keyword in PART_PAYMENT_KEYWORDS):
        return True
    emi = float(payment.get("loan__emi") or 0)
    return bool(emi and float(payment.get("amount") or 0) >= max(emi * 1.2, emi + 750))


def _looks_like_transfer(expense) -> bool:
    text = _expense_text(expense)
    return any(keyword in text for keyword in TRANSFER_KEYWORDS)


def _looks_like_disbursement(expense) -> bool:
    text = _expense_text(expense)
    return any(keyword in text for keyword in DISBURSEMENT_KEYWORDS)


def _expense_mentions_loan(expense, loan) -> bool:
    text = _expense_text(expense)
    lender = _normalize_text(loan.lender)
    account_last4 = _digits_last4(loan.loan_account_number)
    return bool((lender and lender in text) or (account_last4 and account_last4 in text))


def _expense_text(expense) -> str:
    return _normalize_text(
        " ".join(
            str(value)
            for value in [
                expense.merchant,
                expense.description,
                expense.raw_description,
                expense.counterparty,
                expense.company_name,
                expense.external_reference,
            ]
            if value
        )
    )


def _normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9 ]", " ", str(value or "").upper())).strip()


def _normalize_reference(value: str) -> str:
    return "".join(char for char in str(value or "").upper() if char.isalnum())


def _digits_last4(value: str) -> str:
    digits = "".join(char for char in str(value or "") if char.isdigit())
    return digits[-4:] if digits else ""
