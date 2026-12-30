"""A loan moved to another lender, with or without a top-up (owner 2026-12-23: a home loan foreclosed by the new bank).

The new lender pays the old one directly, so no payment ever shows in the owner's bank statement: the owner's confirmation closes the loan.
"""
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from alfred_ai.services.currency import RUPEE
from apps.expenses.models import Expense
from apps.loans.models import Loan
from apps.loans.money import loan_money


@transaction.atomic
def move_loan(user, old_id, *, new_id, paid_to_old, moved_on, other_costs=0, home_purchase_price=None):
    """Close one loan into another the owner already recorded. ValueError carries a message for the owner."""
    loans = {loan.pk: loan for loan in Loan.objects.select_for_update().filter(user=user, pk__in=[old_id, new_id]).order_by("pk")}
    old, new = loans.get(old_id), loans.get(new_id)
    if old is None or new is None or old.pk == new.pk:
        raise ValueError("Choose the old loan and a different new loan from your own register.")
    if not old.is_active or old.current_status not in {"active", "foreclosure_pending"}:
        raise ValueError("The old loan is already closed.")
    if not new.is_confirmed or new.current_status != "active" or new.remaining_balance is None:
        raise ValueError("Record the new loan with its current balance first, then move the old one into it.")
    if new.transferred_balance is not None:
        raise ValueError("Another loan was already moved into this one.")
    if (old.currency or RUPEE) != (new.currency or RUPEE):
        raise ValueError("Both loans must be in the same currency.")
    if not old.start_date <= moved_on <= timezone.localdate():
        raise ValueError("The closing date must be after the old loan started and not in the future.")
    paid, costs = loan_money(paid_to_old), loan_money(other_costs)
    top_up = loan_money(new.principal) - paid - costs
    if paid <= 0 or costs < 0 or top_up < 0:
        raise ValueError("The amount paid to the old lender plus other costs must be more than zero and no more than the new loan.")

    new.transferred_balance, new.top_up_amount = paid, top_up
    if new.loan_type == "home":
        price = loan_money(home_purchase_price)
        if price < 0:
            raise ValueError("The purchase price cannot be negative.")
        # An estimated loan's principal is a guess, so it never becomes the price of the home.
        price = price or loan_money(new.home_purchase_price) or loan_money(old.home_purchase_price) or (
            loan_money(old.resolved_home_purchase_price) if old.is_confirmed else loan_money(0))
        new.home_purchase_price = price
        new.home_down_payment = loan_money(old.resolved_home_down_payment) if price and old.is_confirmed else loan_money(0)
        new.home_other_upfront_payments = loan_money(new.home_other_upfront_payments) or loan_money(old.home_other_upfront_payments)
    new.save(update_fields=["transferred_balance", "top_up_amount", "home_purchase_price", "home_down_payment",
                            "home_other_upfront_payments", "updated_at"])

    before = "not recorded" if old.remaining_balance is None else str(old.remaining_balance)
    old.notes = "\n".join(filter(None, [old.notes, f"Moved to {new.lender or 'another lender'} on {moved_on.isoformat()}: the new lender paid "
                                        f"{paid}. Balance ALFRED had before: {before}."]))
    old.status, old.closure_reason, old.closed_on, old.is_active = "foreclosed", "balance_transfer", moved_on, False
    old.remaining_balance, old.consolidated_into = loan_money(0), new
    old.save(update_fields=["notes", "status", "closure_reason", "closed_on", "is_active", "remaining_balance", "consolidated_into", "updated_at"])
    return new


def top_up_marked_as_income(loan):
    """Credits near the move that look like the top-up but are filed as income. Reported to the owner, never changed here."""
    if not loan.top_up_amount:
        return []
    old = loan.consolidated_loans.filter(closure_reason__in=("balance_transfer", "home_sold")).first()
    days = [day for day in (loan.start_date, old.closed_on if old else None) if day]
    return list(Expense.objects.in_rupee_totals().filter(
        user=loan.user, direction="credit", category="income",
        amount__gte=loan.top_up_amount * 9 / 10, amount__lte=loan.top_up_amount,
        transaction_date__gte=min(days) - timedelta(days=15), transaction_date__lte=max(days) + timedelta(days=15),
    ).order_by("transaction_date", "id")[:5])
