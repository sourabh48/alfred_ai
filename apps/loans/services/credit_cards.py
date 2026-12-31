"""FIN2-003: credit card dues, costs and a balance-transfer comparison. Read only.

The minimum due is never treated as full payment. Missed payments and revolving balances are flagged first.
Interest and charges are estimates: Indian cards charge interest from each purchase date on the whole statement once
it is not paid in full, so one cycle on the statement balance is used, plus 18% GST on interest and fees.
"""
from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from apps.loans.services.prepayment import CENT, MAX_MONTHS

GST = Decimal("18")
DUE_SOON_DAYS = 7
FRESH_DAYS = 45  # a card is billed every month, so an older statement has a newer one
ZERO = Decimal("0")
ORDER = {"missed": 0, "revolving": 1, "paid_late": 2, "minimum_paid": 2, "due_soon": 2, "upcoming": 3, "paid_in_full": 4}


def _money(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(CENT, rounding=ROUND_HALF_UP)


def _gst(amount: Decimal) -> Decimal:
    return (amount * GST / 100).quantize(CENT, rounding=ROUND_HALF_UP)


def age_note(statement, *, today: date) -> str:
    """What to say when the latest statement on record is not the card's latest one."""
    age = (today - statement.statement_date).days
    return f"Its last statement here is from {statement.statement_date:%d %b %Y}, {age} days ago, so this may have changed. Record the newer one on Loans." if age > FRESH_DAYS else ""


def assess(statement, *, today: date) -> dict:
    """statement: anything with the CreditCardStatement fields."""
    total, minimum, paid = _money(statement.statement_balance), _money(statement.minimum_due), _money(statement.amount_paid)
    left = max(total - paid, ZERO)
    past_due = today > statement.due_date
    late_payment = statement.paid_on is not None and statement.paid_on > statement.due_date and paid > 0
    # One payment day is kept: with more than the minimum paid, the minimum may have been paid on time and the rest late.
    fee_unknown = late_payment and past_due and total > 0 and paid > minimum
    day_unknown = left == 0 and total > 0 and past_due and statement.paid_on is None  # paid, but on time or late is not recorded
    if left == 0:
        status = "paid_late" if late_payment and total > 0 else "paid_in_full"
    elif past_due:
        status = "revolving" if paid >= minimum else "missed"
    elif paid >= minimum and paid > 0:
        status = "minimum_paid"
    else:
        status = "due_soon" if (statement.due_date - today).days <= DUE_SOON_DAYS else "upcoming"
    interest = gst_interest = late = gst_late = None
    if (left > 0 or status == "paid_late") and statement.apr is not None:
        interest = (total * Decimal(str(statement.apr)) / 1200).quantize(CENT, rounding=ROUND_HALF_UP)
        gst_interest = _gst(interest)
    if (status == "missed" or (late_payment and past_due and total > 0 and not fee_unknown)) and statement.late_fee is not None:
        late, gst_late = _money(statement.late_fee), _gst(_money(statement.late_fee))
    costs = [value for value in (interest, gst_interest, late, gst_late) if value is not None]
    texts = {
        "missed": f"Missed payment: the due date {statement.due_date} has passed and less than the minimum ({minimum}) was paid. "
                  "Pay at least the minimum now; a late fee and interest apply.",
        "revolving": f"Carrying a balance of {left}: only part was paid by {statement.due_date}. Interest runs on the whole statement "
                     "and on new spending until it is cleared.",
        "minimum_paid": f"Minimum paid, not the full amount: pay the remaining {left} by {statement.due_date} to avoid interest.",
        "due_soon": f"Due on {statement.due_date}: pay the full {total} to avoid interest; the minimum ({minimum}) is not full payment.",
        "upcoming": f"Due on {statement.due_date}: pay the full {total} to avoid interest.",
        "paid_late": f"Paid in full on {statement.paid_on}, after the due date {statement.due_date}: interest on this statement still applies, "
                     "and the card adds a late fee if the minimum was paid late as well. Look for both on the next statement.",
        "paid_in_full": f"Paid in full. Add the day you paid: after {statement.due_date} the card still charges interest." if day_unknown
                        else "Paid in full: no interest, and new spending keeps its interest-free period.",
    }
    if fee_unknown and status == "revolving":
        texts[status] += " A late fee is not known: it applies only if the minimum was paid late as well."
    missing = [label for label, absent in (("interest rate (APR)", statement.apr is None), ("late fee", statement.late_fee is None),
                                           ("interest-free days", statement.interest_free_days is None)) if absent]
    return {"status": status, "rank": ORDER[status], "text": texts[status], "total_due": total, "minimum_due": minimum, "paid": paid, "paid_on": statement.paid_on,
            "left": left, "unbilled": _money(statement.unbilled_spend) if statement.unbilled_spend is not None else None,
            "interest_estimate": interest, "gst_on_interest": gst_interest, "late_fee": late, "gst_on_late_fee": gst_late,
            "cost_estimate": sum(costs, ZERO) if costs else (ZERO if status == "paid_in_full" and not day_unknown else None),
            "late_fee_unknown": fee_unknown, "interest_free_days": statement.interest_free_days, "missing": missing}


def _payoff(balance: Decimal, payment: Decimal, rate_for_month):
    """Months and interest-plus-GST to clear a balance with a fixed monthly payment; None if it never clears."""
    cost, month, opening = ZERO, 0, balance
    while balance > 0:
        month += 1
        if month > MAX_MONTHS or balance > opening * 100:  # the debt outgrows the payment; a later, lower rate could still turn it before that
            return None
        interest = (balance * rate_for_month(month)).quantize(CENT, rounding=ROUND_HALF_UP)
        charge = interest + _gst(interest)
        cost += charge
        balance = balance + charge - min(payment, balance + charge)
    return {"months": month, "interest_and_gst": cost}


def balance_transfer(balance, *, card_apr, monthly_payment, fee_percent, promo_rate, promo_months, after_rate=None) -> dict:
    """Clear the balance on the card, or move it: a fee (plus GST) up front, a promotional rate, then after_rate (the card's by default)."""
    balance, payment = _money(balance), _money(monthly_payment)
    if balance <= 0 or payment <= 0:
        raise ValueError("Enter a balance and a monthly payment above zero.")
    card_monthly = Decimal(str(card_apr)) / 1200
    after_monthly = Decimal(str(card_apr if after_rate in (None, "") else after_rate)) / 1200
    promo_monthly = Decimal(str(promo_rate)) / 1200
    fee = (balance * Decimal(str(fee_percent)) / 100).quantize(CENT, rounding=ROUND_HALF_UP)
    fee_total = fee + _gst(fee)
    keep = _payoff(balance, payment, lambda month: card_monthly)
    move = _payoff(balance + fee_total, payment, lambda month: promo_monthly if month <= int(promo_months) else after_monthly)

    def option(title, run, fees):
        if run is None:
            return {"title": title, "status": "never_repaid", "detail": "This monthly payment does not cover the interest; it never clears."}
        return {"title": title, "status": "ok", "months": run["months"], "interest_and_gst": run["interest_and_gst"], "fees": fees,
                "total_cost": run["interest_and_gst"] + fees}

    options = [option("Keep it on this card", keep, ZERO), option("Move it with a balance transfer", move, fee_total)]
    ok = [item for item in options if item["status"] == "ok"]
    better = min(ok, key=lambda item: (item["total_cost"], item["months"]))["title"] if ok else None
    return {"options": options, "better": better, "fee": fee, "gst_on_fee": fee_total - fee,
            "assumptions": ["Interest is monthly on the balance, with 18% GST on interest and on the transfer fee.",
                            "No new spending on either card; the same payment every month.",
                            "The transfer fee is added to the moved balance. Confirm the offer's terms with the issuer."]}
