"""FIN2-004: debt strategies compared on one set of assumptions. Read only; nothing here writes a record.

Every strategy uses the same loans, the same first month and the same interest convention as prepayment.schedule
(monthly interest on the opening balance, rounded half up to the paisa). Avalanche, snowball, higher EMI,
consolidation and the foreclosure fund spend the same monthly budget (the EMIs plus the extra); "as scheduled"
and "lump sum" spend the EMIs alone, the lump sum adding its one payment in the first month.
"""
from __future__ import annotations

from datetime import date
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from apps.loans.services.prepayment import CENT, MAX_MONTHS, _monthly_rate

TITLES = {
    "as_scheduled": "Each loan on its own EMI",
    "avalanche": "Avalanche: highest interest first",
    "snowball": "Snowball: smallest balance first",
    "higher_emi": "Higher EMI on every loan",
    "lump_sum": "Lump-sum prepayment",
    "consolidation": "Consolidate into one loan",
    "foreclosure_fund": "Monthly foreclosure fund",
}


def _money(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def _month(start: date, n: int) -> str:  # n = 0 is the first payment month
    year, month = divmod(start.month - 1 + n, 12)
    return f"{start.year + year:04d}-{month + 1:02d}"


def _avalanche(loan):
    return (-loan["rate"], loan["balance"], loan["name"])


def _snowball(loan):
    return (loan["balance"], -loan["rate"], loan["name"])


def _simulate(loans, start, *, budget=None, order=None, split=None, lump=Decimal("0"), fund=False,
              fund_rate=Decimal("0"), fee_percent=Decimal("0")):
    """Month-by-month run. budget=None spends each open loan's EMI only; otherwise the whole budget every month.
    A loan may carry "charge", the share its lender adds to every extra payment, and "opens", the first month it takes one."""
    loans = [dict(item) for item in loans]
    interest_total = paid_total = fees = Decimal("0")
    savings, payoff, opening = Decimal("0"), [], sum(loan["balance"] for loan in loans)
    if lump:
        for loan in sorted(loans, key=_avalanche):
            pay = min(lump, loan["balance"]); loan["balance"] -= pay; lump -= pay; paid_total += pay
            if loan["balance"] == 0:
                payoff.append({"name": loan["name"], "month": _month(start, 0)})
    for month in range(1, MAX_MONTHS + 1):
        open_loans = [loan for loan in loans if loan["balance"] > 0]
        if not open_loans:
            done = {"status": "ok", "months": month - 1, "debt_free": _month(start, max(month - 2, 0)), "total_interest": interest_total,
                    "total_paid": paid_total + fees, "fees": fees, "order": payoff}
            return {**done, "fund_left": savings} if fund else done
        if sum(loan["balance"] for loan in open_loans) > opening * 100:
            break  # the debt outgrows the budget
        spent = Decimal("0")
        for loan in open_loans:
            interest = (loan["balance"] * _monthly_rate(loan["rate"])).quantize(CENT, rounding=ROUND_HALF_UP)
            if budget is None and split is None and loan["emi"] <= interest:
                return {"status": "never_repaid", "loan": loan["name"]}
            loan["balance"] += interest; interest_total += interest
            pay = min(loan["emi"], loan["balance"]); loan["balance"] -= pay; spent += pay
        if split is not None:  # higher EMI: each open loan gets its share of the extra, freed EMIs are not re-spent
            shares = sum(loan["emi"] for loan in open_loans)
            for loan in open_loans:
                pay = min((split * loan["emi"] / shares).quantize(CENT, rounding=ROUND_DOWN), loan["balance"])
                loan["balance"] -= pay; spent += pay
        elif budget is not None:
            extra = budget - spent
            if fund:  # the extra is saved, not paid; a loan is closed in full once the fund covers it and its fee
                savings = (savings * (1 + _monthly_rate(fund_rate))).quantize(CENT, rounding=ROUND_HALF_UP) + extra
                for loan in sorted((item for item in loans if item["balance"] > 0), key=_avalanche):
                    fee = (loan["balance"] * fee_percent / 100).quantize(CENT, rounding=ROUND_HALF_UP)
                    if savings < loan["balance"] + fee:
                        break
                    savings -= loan["balance"] + fee; fees += fee; paid_total += loan["balance"]; loan["balance"] = Decimal("0")
            else:
                for loan in sorted((item for item in loans if item["balance"] > 0 and month >= item.get("opens", 1)), key=order):
                    charge = loan.get("charge", 0)
                    pay = min((extra / (1 + charge)).quantize(CENT, rounding=ROUND_DOWN), loan["balance"])
                    fee = min((pay * charge).quantize(CENT, rounding=ROUND_HALF_UP), extra - pay)
                    loan["balance"] -= pay; spent += pay; fees += fee; extra -= pay + fee
        paid_total += spent
        for loan in open_loans:
            if loan["balance"] == 0:
                payoff.append({"name": loan["name"], "month": _month(start, month - 1)})
    return {"status": "never_repaid", "loan": "the budget"}


def compare(loans, *, start: date, monthly_extra=0, lump_sum=0, consolidation_rate=None, consolidation_fee_percent=0,
            foreclosure_fee_percent=0, fund_rate=0) -> dict:
    """loans: [{name, balance, rate (annual %), emi}] in one currency. Missing figures leave a loan out, never zero."""
    usable, left_out = [], []
    for item in loans:
        missing = [field for field in ("balance", "rate", "emi") if item.get(field) in (None, "")]
        if missing:
            left_out.append({"name": item.get("name") or "Loan", "reason": f"{', '.join(missing)} not recorded"})
            continue
        balance, emi = _money(item["balance"]), _money(item["emi"])
        if balance > 0:
            usable.append({"name": item.get("name") or "Loan", "balance": balance, "rate": Decimal(str(item["rate"])), "emi": emi})
    extra, lump = _money(monthly_extra), _money(lump_sum)
    if extra < 0 or lump < 0:
        raise ValueError("The extra amount and the lump sum cannot be negative.")
    emis = sum((loan["emi"] for loan in usable), Decimal("0"))
    budget = emis + extra
    runs = {
        "as_scheduled": _simulate(usable, start),
        "avalanche": _simulate(usable, start, budget=budget, order=_avalanche),
        "snowball": _simulate(usable, start, budget=budget, order=_snowball),
        "higher_emi": _simulate(usable, start, split=extra) if extra else {"status": "unavailable", "reason": "Add a monthly extra amount."},
        "lump_sum": _simulate(usable, start, lump=lump) if lump else {"status": "unavailable", "reason": "Add a lump sum."},
        "foreclosure_fund": _simulate(usable, start, budget=budget, fund=True, fund_rate=Decimal(str(fund_rate)),
                                      fee_percent=Decimal(str(foreclosure_fee_percent))),
    }
    if consolidation_rate in (None, ""):
        runs["consolidation"] = {"status": "unavailable", "reason": "Needs the new lender's interest rate."}
    else:
        total = sum((loan["balance"] for loan in usable), Decimal("0"))
        fee = (total * Decimal(str(consolidation_fee_percent)) / 100).quantize(CENT, rounding=ROUND_HALF_UP)
        runs["consolidation"] = _simulate([{"name": "Consolidated loan", "balance": total + fee, "rate": Decimal(str(consolidation_rate)),
                                            "emi": budget}], start)
        if runs["consolidation"]["status"] == "ok":
            runs["consolidation"]["fees"] = fee
    strategies = []
    for key in TITLES:
        result = {"key": key, "title": TITLES[key], **runs[key]}
        for field in ("total_interest", "total_paid", "fees", "fund_left"):
            if field in result:
                result[field] = str(result[field])
        strategies.append(result)
    return {
        "assumptions": {"start": _month(start, 0), "monthly_budget": str(budget), "monthly_emis": str(emis), "monthly_extra": str(extra),
                        "lump_sum": str(lump), "interest": "Monthly interest on the opening balance, rounded half up to the paisa.",
                        "foreclosure_fee_percent": str(foreclosure_fee_percent), "fund_rate_percent": str(fund_rate)},
        "loans": [{"name": loan["name"], "balance": str(loan["balance"]), "rate": str(loan["rate"]), "emi": str(loan["emi"])} for loan in usable],
        "left_out": left_out,
        "strategies": strategies,
    }
