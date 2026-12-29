"""FIN2-005: monthly foreclosure-fund planner. Read only; nothing here pays, saves or changes a record.

Rules (ALFRED 3.0 prompt §1a): foreclosure is assumed free only where the RBI rules forbid a charge; a saved amount is kept in a fund and never assumed
to reduce principal; estimates are never shown as lender-confirmed; the lender's own verified quote beats any estimate.
Interest follows prepayment.schedule: monthly interest on the opening balance, rounded half up to the paisa.
"""
from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from apps.loans.services.prepayment import CENT, MAX_MONTHS, SAFE_RUNWAY_MONTHS, _monthly_rate, schedule

GST = Decimal("18")
FREE_FROM = date(2026, 1, 1)  # RBI's 2025 Directions: floating-rate loans to a person, not for business, sanctioned or renewed from this day
ASSUMED_FEE = Decimal("4")  # shortcut: a typical Indian personal-loan foreclosure charge, used only until the lender's terms are entered


def _money(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def _month(start: date, n: int) -> str:  # n = 0 is the first planned month
    year, month = divmod(start.month - 1 + n, 12)
    return f"{start.year + year:04d}-{month + 1:02d}"


def no_charge_rule(loan) -> str:
    """Why a lender in India may not charge a person for prepaying this loan, or "". A renewal date is not recorded, so only the start date counts."""
    if loan.rate_type != "floating" or loan.currency not in (None, "", "INR"):
        return ""
    if loan.loan_type == "home":
        return "No charge: RBI rules do not let lenders charge a person for prepaying a floating-rate home loan."
    if loan.loan_type in ("personal", "car", "education") and loan.start_date >= FREE_FROM:
        return "No charge: RBI rules do not let lenders charge a person for prepaying a floating-rate loan given from 1 January 2026, unless it is for business."
    return ""


def fee_terms(quote=None, entered_percent=None, *, free="", ask_rate=False) -> dict:
    """The foreclosure charge to plan with, labelled by where it came from. Zero only by the lender's statement, the person's own
    figure or `free`, the RBI rule that covers this loan."""
    if quote and quote.get("principal") and Decimal(str(quote["principal"])) > 0:
        charges, principal = Decimal(str(quote["charges"])), Decimal(str(quote["principal"]))
        tax = Decimal(str(quote.get("tax") or 0))
        return {"basis": "verified", "percent": (charges * 100 / principal).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                "gst_percent": (tax * 100 / charges).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if charges else Decimal("0"),
                "source": f"Your lender's verified foreclosure statement of {quote['date']}, applied to the balance on the closing day."}
    if entered_percent not in (None, ""):
        return {"basis": "estimated", "percent": Decimal(str(entered_percent)), "gst_percent": GST,
                "source": "The rate you entered, plus 18% GST. Ask your lender for a foreclosure statement to confirm it."}
    if free:
        return {"basis": "rule", "percent": Decimal("0"), "gst_percent": Decimal("0"), "source": f"{free} Not your lender's own statement."}
    return {"basis": "estimated", "percent": ASSUMED_FEE, "gst_percent": GST,
            "source": "Assumed 4% plus 18% GST, a common personal-loan charge, because no lender terms are on file. Not your lender's figure."
                      + (" A floating-rate home loan normally has no charge: add the rate type on Loans." if ask_rate else "")}


def _fee(balance: Decimal, terms: dict) -> Decimal:
    charge = (balance * terms["percent"] / 100).quantize(CENT, rounding=ROUND_HALF_UP)
    return charge + (charge * terms["gst_percent"] / 100).quantize(CENT, rounding=ROUND_HALF_UP)


def _fund_run(balance, emi, rate, saving, terms, fund_start=Decimal("0")):
    """Pay the EMI, save into a fund, close the loan once the fund covers the balance and the fee."""
    fund, interest_total, rows = fund_start, Decimal("0"), []
    for month in range(1, MAX_MONTHS + 1):
        interest = (balance * rate).quantize(CENT, rounding=ROUND_HALF_UP)
        payment = min(emi, balance + interest)
        balance = balance + interest - payment
        interest_total += interest
        fund += saving
        fee = _fee(balance, terms) if balance > 0 else Decimal("0")
        closing = balance > 0 and fund >= balance + fee
        rows.append({"month": month, "emi": payment, "interest": interest, "balance": balance, "fund": fund, "closes": closing, "fee": fee if closing else Decimal("0")})
        if closing:
            return {"months": month, "interest": interest_total, "fee": fee, "payoff": balance, "left": fund - balance - fee, "rows": rows}
        if balance == 0:
            return {"months": month, "interest": interest_total, "fee": Decimal("0"), "payoff": Decimal("0"), "left": fund, "rows": rows}
    return None


def _part_prepay_run(balance, emi, rate, saving, terms):
    """Pay the saving to the lender each month as part-prepayment, charged at the same rate; only if the lender allows it."""
    interest_total, fees = Decimal("0"), Decimal("0")
    for month in range(1, MAX_MONTHS + 1):
        interest = (balance * rate).quantize(CENT, rounding=ROUND_HALF_UP)
        balance = balance + interest - min(emi, balance + interest)
        interest_total += interest
        if balance > 0 and saving > 0:
            fee = _fee(min(saving, balance), terms)
            part = max(min(saving - fee, balance), Decimal("0"))
            balance -= part; fees += fee
        if balance == 0:
            return {"months": month, "interest": interest_total, "fee": fees}
    return None


def plan(loan: dict, *, start: date, savings: list, terms: dict, other_loans=(), baseline=None, fund_start=0, lock_in_ends=None) -> dict:
    """loan: {name, balance, rate, emi}; savings: monthly amounts to compare; baseline: canonical figures for the emergency check;
    lock_in_ends: the first month the contract allows closing ("YYYY-MM"), when recorded."""
    balance, emi, rate = _money(loan["balance"]), _money(loan["emi"]), _monthly_rate(loan["rate"])
    keep = schedule(balance, emi, rate)
    if keep is None:
        return {"status": "never_repaid", "detail": "The EMI does not cover the monthly interest, so the loan never ends on its own. Talk to your lender."}
    keep_interest = sum((interest for _, interest in keep), Decimal("0"))
    fund_start = _money(fund_start)
    options = []
    for saving in sorted({_money(amount) for amount in savings if Decimal(str(amount)) > 0}):
        run, part = _fund_run(balance, emi, rate, saving, terms, fund_start), _part_prepay_run(balance, emi, rate, saving, terms)
        if run is None:
            continue
        net = keep_interest - run["interest"] - run["fee"]
        closes = _month(start, run["months"] - 1)
        options.append({"saving": saving, "closes": closes, "before_lock_in": bool(lock_in_ends and closes < lock_in_ends), "months": run["months"], "interest": run["interest"],
                        "interest_avoided": keep_interest - run["interest"], "fee": run["fee"], "net_saving": net, "left_after_closing": run["left"],
                        "part_prepay": part and {"closes": _month(start, part["months"] - 1), "interest": part["interest"], "fee": part["fee"],
                                                 "net_saving": keep_interest - part["interest"] - part["fee"]},
                        "rows": run["rows"]})
    capacity = runway = None
    if baseline:
        capacity = _money(baseline.get("savings_capacity") or 0) if baseline.get("monthly_income") else None
        outflow = Decimal(str(baseline.get("essential_monthly_outflow") or 0))
        known_cash = (baseline.get("metric_states") or {}).get("liquid_cash", {}).get("status") != "unavailable"  # no bank account is unknown, not zero
        runway = (max(Decimal(str(baseline.get("liquid_cash") or 0)), Decimal("0")) / outflow).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP) if outflow > 0 and known_cash else None
    dearer = dearest(loan["rate"], other_loans)
    affordable = [item for item in options if (capacity is None or item["saving"] <= capacity) and not item["before_lock_in"]]
    best = max(affordable, key=lambda item: item["net_saving"], default=None)
    if runway is not None and runway < SAFE_RUNWAY_MONTHS:
        verdict = {"plan": "build_emergency_fund_first", "text": f"Build your emergency fund first: your bank balances, less card debt and unpaid bills, cover {runway} months of "
                   f"your monthly need, under the {SAFE_RUNWAY_MONTHS}-month target. Keep paying the EMI meanwhile."}
    elif options and not affordable and any(item["before_lock_in"] for item in options):
        verdict = {"plan": "wait_for_lock_in", "text": f"Do not foreclose before {lock_in_ends}: your loan's lock-in period does not allow it. "
                   "Keep paying the EMI and keep saving."}
    elif dearer:
        verdict = {"plan": "clear_another_first", "text": f"Clear {dearer['name']} first: it charges {dearer['rate']}% against {loan['rate']}% here."}
    elif best is None or best["net_saving"] <= 0:
        verdict = {"plan": "do_not_foreclose", "text": "Do not foreclose: the charge would cost more than the interest it saves. Keep paying the EMI."
                   if options else "Do not foreclose yet: enter a monthly amount you can save."}
    else:
        verdict = {"plan": "save_and_close", "saving": best["saving"], "closes": best["closes"],
                   "text": f"Save {best['saving']} a month and close the loan in {best['closes']}."}
    emergency = ("unknown" if runway is None else "build_first" if runway < SAFE_RUNWAY_MONTHS else "kept")
    return {
        "status": "ok", "loan": {"name": loan["name"], "balance": balance, "rate": str(loan["rate"]), "emi": emi},
        "keep_emi": {"closes": _month(start, len(keep) - 1), "months": len(keep), "interest": keep_interest},
        "fees": terms, "options": options, "recommendation": verdict, "fund_start": fund_start, "lock_in_ends": lock_in_ends,
        "emergency": {"status": emergency, "runway_months": runway, "target_months": SAFE_RUNWAY_MONTHS, "savings_capacity": capacity},
        "rules": ["Foreclosure is assumed free only where the RBI rules forbid a charge.", "Money you save stays in your fund; it is never assumed to reduce the principal.",
                  "Estimated charges are never shown as your lender's.", "Your lender's verified foreclosure statement beats any estimate.",
                  "Part-prepayment is shown only as a comparison: confirm your lender applies it to principal first."],
    }


def closing_facts(user, loan, entered_fee_percent=None) -> dict:
    """What decides whether paying this loan early is worth it, for this planner and the decision card alike:
    {"terms": the charge, "quote": the lender's verified statement or None, "lock_in_ends": "YYYY-MM" or None, "others": the other rupee loans}."""
    from apps.loans.models import Loan, LoanForeclosureSnapshot

    quote = (LoanForeclosureSnapshot.objects.filter(loan=loan, document_type="foreclosure_statement", closure_document__verification_status="verified",
                                                    outstanding_principal__gt=0).order_by("-statement_date", "-id").first())
    others = [dict(name=item.lender or item.get_loan_type_display(), rate=item.interest_rate)
              for item in Loan.objects.filter(user=user, verification_status="confirmed").in_rupee_totals().exclude(pk=loan.pk)
              if item.current_status == "active" and item.interest_rate is not None and item.remaining_balance]
    ask_rate = loan.loan_type == "home" and not loan.rate_type
    return {"quote": quote, "others": others, "ask_rate": ask_rate, "lock_in_ends": _month(loan.start_date.replace(day=1), loan.lock_in_months) if loan.lock_in_months else None,
            "terms": fee_terms(quote and {"principal": quote.outstanding_principal, "charges": quote.foreclosure_charges, "tax": quote.taxes_gst,
                                          "date": (quote.statement_date or quote.created_at.date()).isoformat()}, entered_fee_percent, free=no_charge_rule(loan), ask_rate=ask_rate)}


def dearest(rate, others):
    """The other loan that charges most, when it charges more than this one."""
    return max((item for item in others if Decimal(str(item["rate"])) > Decimal(str(rate))), key=lambda item: Decimal(str(item["rate"])), default=None)


def plan_for_loan(user, loan, *, savings, entered_fee_percent=None, today=None) -> dict:
    """Gather the loan, the lender's quote on file, the other loans, the canonical baseline and the tracking records; then plan."""
    from django.utils import timezone

    from apps.budgets.models import SavingsGoal
    from apps.loans.models import LoanPaymentHistory
    from apps.ml_engine.services import decisions
    from apps.ml_engine.services.affordability import safe_baseline

    today = today or timezone.localdate()
    missing = [label for label, absent in (
        ("outstanding balance", loan.remaining_balance is None), ("EMI", not loan.emi), ("interest rate", loan.interest_rate is None),
        ("verified loan terms (this loan is an estimate)", loan.verification_status != "confirmed"),
    ) if absent]
    known = closing_facts(user, loan, entered_fee_percent)
    if not known["quote"]:
        missing.append("the lender's foreclosure terms (no verified foreclosure statement on file)")
    missing += [label for label, absent in (("rate type (a floating-rate home loan normally has no charge)", known["ask_rate"]), ("lock-in period", loan.lock_in_months is None),
                                            ("prepayment restrictions", not loan.prepayment_restrictions)) if absent]
    result = {"loan_id": loan.pk, "currency": loan.currency or "INR", "missing": missing,
              "contract": {"apr": loan.apr, "rate_type": loan.rate_type or None, "processing_fee": loan.processing_fee,
                           "insurance_charges": loan.insurance_charges, "prepayment_restrictions": loan.prepayment_restrictions or None,
                           "lock_in_months": loan.lock_in_months, "source": loan.get_terms_source_display() if loan.terms_source else None}}
    if loan.remaining_balance is None or not loan.emi or loan.interest_rate is None:
        return {**result, "status": "needs_details", "detail": "Record the outstanding balance, EMI and interest rate first; they are never guessed."}
    rupees = loan.currency in (None, "", "INR")
    goal = SavingsGoal.objects.filter(user=user, name__iexact=f"Foreclose {loan.lender}").first() if loan.lender else None
    start = date(today.year + today.month // 12, today.month % 12 + 1, 1)
    result.update(plan({"name": loan.lender or loan.get_loan_type_display(), "balance": loan.remaining_balance, "rate": loan.interest_rate,
                        "emi": loan.emi}, start=start, savings=savings, terms=known["terms"], other_loans=known["others"] if rupees else (),
                       baseline=safe_baseline(user, today) if rupees else None, fund_start=goal.saved_amount if goal else 0,
                       lock_in_ends=known["lock_in_ends"]))
    if rupees and result.get("recommendation", {}).get("plan") == "do_not_foreclose" and result["options"]:
        # Closing later from savings can cost more than it saves while prepaying today does not: say what Recommendations says.
        card = decisions.build(user, {"kind": "prepay", "loan": str(loan.pk), "amount": "", "expected": ""}, today=today)
        if card["recommended"] == "prepay":
            result["recommendation"] = {"plan": "prepay_part_now", "text": f"Do not save up to foreclose: by then the charge would cost more than the interest it saves. "
                                        f"With the money you have free now, if your lender allows part-prepayment: {card['recommendation']}"}
    payments = LoanPaymentHistory.objects.filter(loan=loan, match_status="matched", payment_date__gte=today.replace(day=1).replace(month=1))
    result["tracking"] = {"goal": goal and {"name": goal.name, "saved": goal.saved_amount, "target": goal.target_amount},
                          "suggested_goal_name": f"Foreclose {loan.lender}" if loan.lender else "",
                          "payments_this_year": payments.count(), "paid_this_year": sum((row.amount for row in payments), Decimal("0"))}
    return result
