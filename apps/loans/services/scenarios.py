"""FIN2-006: side-by-side financial scenarios. Read only: nothing here writes a record.

Each scenario shows two options with the same fields, worked out on the same assumptions and the same horizon: monthly
cash flow, total interest, total repaid, months to finish, fees, cash left in the bank, emergency months and debt
to income. Interest follows prepayment.schedule (monthly, on the opening balance, half up to the paisa).
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from apps.loans.services.foreclosure_planner import _fee
from apps.loans.services.prepayment import CENT, MAX_MONTHS, SAFE_RUNWAY_MONTHS, _monthly_rate, level_emi, schedule, simulate

KINDS = {
    "new_loan_or_pay": "Take a new loan or pay from savings",
    "consolidate_or_keep": "Consolidate your loans or keep them",
    "foreclose_or_invest": "Prepay a loan or invest the money",
    "higher_emi_or_save": "Pay a higher EMI or save the difference",
    "prepay_home_or_keep_cash": "Prepay the home loan or keep the cash",
    "buy_now_or_later": "Buy now with a loan or save and buy later",
}
ZERO = Decimal("0")


def _d(params, key, default=None, *, low=ZERO, high=Decimal("999999999999.99")):
    raw = params.get(key, default)
    if raw in (None, ""):
        raise ValueError(f"Enter {key.replace('_', ' ')}.")
    value = Decimal(str(raw))
    if not (value.is_finite() and low <= value <= high):
        raise ValueError(f"Enter {key.replace('_', ' ')} between {low} and {high}.")
    return value


def _money(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def _grow(amount, monthly, annual_percent, months):
    """A lump sum plus a monthly saving, compounded monthly; half up to the paisa each month."""
    rate, value = _monthly_rate(annual_percent), _money(amount)
    for _ in range(months):
        value = (value * (1 + rate)).quantize(CENT, rounding=ROUND_HALF_UP) + monthly
    return value


def _loan(principal, annual_rate, months):
    principal = _money(principal)
    if principal <= 0:
        return {"emi": ZERO, "interest": ZERO, "months": 0}
    rate = _monthly_rate(annual_rate)
    emi = level_emi(principal, int(months), rate)
    rows = schedule(principal, emi, rate)
    return {"emi": emi, "interest": sum((i for _, i in rows), ZERO), "months": len(rows)}


class _Frame:
    """The person's canonical figures; every option is measured against the same ones."""

    def __init__(self, baseline):
        baseline = baseline or {}
        # Missing information is unknown, not zero: no figure, or the baseline says no bank account is recorded.
        self.known_cash = (baseline.get("liquid_cash") not in (None, "")
                           and (baseline.get("metric_states") or {}).get("liquid_cash", {}).get("status") != "unavailable")
        self.cash = _money(baseline.get("liquid_cash") or 0)
        self.essential = _money(baseline.get("essential_monthly_outflow") or 0)
        self.income = _money(baseline.get("monthly_income") or 0)
        self.emis = _money(baseline.get("recurring_emi_burden") or 0)

    def option(self, title, *, monthly, interest, repaid, months, fees=ZERO, upfront=ZERO, emi_change=ZERO, wealth=None, notes=()):
        cash_after = self.cash - upfront if self.known_cash else None
        outflow = self.essential + emi_change
        emergency = ((max(cash_after, ZERO) / outflow).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
                     if cash_after is not None and self.essential > 0 and outflow > 0 else None)
        dti = ((self.emis + emi_change) * 100 / self.income).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP) if self.income > 0 else None
        risks = [text for text, flag in (
            ("Your free money does not cover this.", cash_after is not None and cash_after < 0),
            (f"Leaves under {SAFE_RUNWAY_MONTHS} months of essential spending.", emergency is not None and emergency < SAFE_RUNWAY_MONTHS),
            ("Loan payments would take over 40% of income.", dti is not None and dti > 40),
        ) if flag]
        return {"title": title, "monthly_cash_flow": -_money(monthly), "total_interest": _money(interest), "total_repaid": _money(repaid),
                "months": months, "fees": _money(fees), "cash_after": cash_after, "emergency_months": emergency, "debt_to_income": dti,
                "wealth_at_horizon": wealth, "risk": risks or ["No flag from your recorded figures."], "notes": list(notes)}


def compare(kind, params, *, baseline=None, loans=()):
    """params: the scenario's inputs as text; loans: [{id, name, balance, rate, emi}] from confirmed rupee records;
    terms: the lender's charge for prepaying, from foreclosure_planner.fee_terms."""
    if kind not in KINDS:
        raise ValueError("Choose one of the listed scenarios.")
    frame, out = _Frame(baseline), []
    by_id = {str(item["id"]): item for item in loans}

    def chosen():
        loan = by_id.get(str(params.get("loan") or ""))
        if not loan:
            raise ValueError("Choose one of your confirmed loans with a recorded balance.")
        return loan

    if kind == "new_loan_or_pay":
        amount, rate, months = _d(params, "amount"), _d(params, "rate", high=Decimal("60")), int(_d(params, "months", low=Decimal("1"), high=Decimal("600")))
        fee = (amount * _d(params, "fee_percent", "0", high=Decimal("10")) / 100).quantize(CENT, rounding=ROUND_HALF_UP)
        loan = _loan(amount, rate, months)
        out = [frame.option("Take the loan", monthly=loan["emi"], interest=loan["interest"], repaid=amount + loan["interest"] + fee, months=loan["months"],
                            fees=fee, upfront=fee, emi_change=loan["emi"], notes=["The processing fee is paid at the start."]),
               frame.option("Pay from savings", monthly=ZERO, interest=ZERO, repaid=amount, months=0, upfront=amount)]
    elif kind == "consolidate_or_keep":
        if not loans:
            raise ValueError("No confirmed loans with a recorded balance, rate and EMI to consolidate.")
        rate, months = _d(params, "rate", high=Decimal("60")), int(_d(params, "months", low=Decimal("1"), high=Decimal("600")))
        total = sum((_money(item["balance"]) for item in loans), ZERO)
        fee = (total * _d(params, "fee_percent", "0", high=Decimal("10")) / 100).quantize(CENT, rounding=ROUND_HALF_UP)
        keep_rows = [schedule(_money(item["balance"]), _money(item["emi"]), _monthly_rate(item["rate"])) for item in loans]
        if any(rows is None for rows in keep_rows):
            raise ValueError("One of your loans' EMI does not cover its interest; fix its terms first.")
        keep_interest = sum((i for rows in keep_rows for _, i in rows), ZERO)
        emis = sum((_money(item["emi"]) for item in loans), ZERO)
        new = _loan(total + fee, rate, months)
        out = [frame.option("Keep the loans", monthly=emis, interest=keep_interest, repaid=total + keep_interest, months=max(len(rows) for rows in keep_rows)),
               frame.option("Consolidate", monthly=new["emi"], interest=new["interest"], repaid=total + fee + new["interest"], months=new["months"],
                            fees=fee, emi_change=new["emi"] - emis, notes=["The fee is added to the new loan."])]
    elif kind in ("foreclose_or_invest", "prepay_home_or_keep_cash"):
        loan, amount = chosen(), _d(params, "amount")
        expected = _d(params, "expected_return", "0" if kind == "prepay_home_or_keep_cash" else None, high=Decimal("30"))
        terms = loan.get("terms")
        fee = _fee(min(_money(amount), _money(loan["balance"])), terms) if terms else ZERO
        result = simulate(balance=loan["balance"], emi=loan["emi"], annual_rate=loan["rate"], amount=amount, expected_return=expected, fee=fee)
        base, after, versus = result["baseline"], result["after"], result["versus_investing"]
        paid = result["prepayment"]
        keep_title = "Keep the cash" if kind == "prepay_home_or_keep_cash" else f"Invest it at {expected}% a year"
        out = [frame.option(f"Prepay {loan['name']}", monthly=after["emi"], interest=after["total_interest"], repaid=_money(loan["balance"]) + after["total_interest"] + fee,
                            months=after["months"], fees=fee, upfront=paid + fee, emi_change=after["emi"] - _money(loan["emi"]), wealth=versus["prepay_path_value"],
                            notes=[f"Charge for prepaying: {terms['source']}" if terms else "Your lender may charge for prepayment.", "Confirm the payment goes to principal."]),
               frame.option(keep_title, monthly=base["emi"], interest=base["total_interest"], repaid=_money(loan["balance"]) + base["total_interest"],
                            months=base["months"], wealth=versus["invest_path_value"],
                            notes=["Returns are assumed steady; real returns vary and can be negative."] if expected else [])]
    elif kind == "higher_emi_or_save":
        loan, extra = chosen(), _d(params, "extra")
        save_rate = _d(params, "savings_rate", "0", high=Decimal("20"))
        balance, emi, rate = _money(loan["balance"]), _money(loan["emi"]), _monthly_rate(loan["rate"])
        keep, faster = schedule(balance, emi, rate), schedule(balance, emi + extra, rate)
        if keep is None:
            raise ValueError("This loan's EMI does not cover its interest; fix its terms first.")
        horizon = len(keep)
        # Same horizon: once the faster loan closes, its whole EMI is saved until the original end.
        out = [frame.option("Pay a higher EMI", monthly=emi + extra, interest=sum((i for _, i in faster), ZERO), repaid=balance + sum((i for _, i in faster), ZERO),
                            months=len(faster), emi_change=extra, wealth=_grow(0, emi + extra, save_rate, horizon - len(faster))),
               frame.option("Keep the EMI and save the extra", monthly=emi + extra, interest=sum((i for _, i in keep), ZERO), repaid=balance + sum((i for _, i in keep), ZERO),
                            months=horizon, wealth=_grow(0, extra, save_rate, horizon), notes=[f"Savings grow at {save_rate}% a year."])]
    elif kind == "buy_now_or_later":
        price, saving = _d(params, "price"), _d(params, "monthly_saving", low=Decimal("0.01"))
        rate, months = _d(params, "rate", high=Decimal("60")), int(_d(params, "months", low=Decimal("1"), high=Decimal("600")))
        growth, save_rate = _d(params, "price_growth", "0", high=Decimal("30")), _d(params, "savings_rate", "0", high=Decimal("20"))
        loan = _loan(price, rate, months)
        fund, cost, wait = ZERO, price, 0
        while fund < cost and wait < MAX_MONTHS:
            wait += 1
            fund = (fund * (1 + _monthly_rate(save_rate))).quantize(CENT, rounding=ROUND_HALF_UP) + saving
            cost = (cost * (1 + _monthly_rate(growth))).quantize(CENT, rounding=ROUND_HALF_UP)
        out = [frame.option("Buy now with a loan", monthly=loan["emi"], interest=loan["interest"], repaid=price + loan["interest"], months=loan["months"],
                            emi_change=loan["emi"]),
               frame.option("Save, then buy", monthly=saving, interest=ZERO, repaid=cost, months=wait,
                            notes=[f"You wait {wait} months; the price is assumed to rise {growth}% a year."])]
        if fund < cost:
            out[1].update(months=None, total_repaid=None,
                          notes=[f"The saving never catches the price at these rates, if it rises {growth}% a year."])
    return {"kind": kind, "title": KINDS[kind], "options": out,
            "assumptions": {"liquid_cash": frame.cash if frame.known_cash else None, "essential_monthly_outflow": frame.essential, "monthly_income": frame.income,
                            "current_emis": frame.emis, "interest": "Monthly interest on the opening balance, rounded half up to the paisa."}}
